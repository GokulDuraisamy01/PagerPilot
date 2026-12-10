"""Runbook corpus: loading, validation, and a dependency-free keyword retriever.

Chunks live in ``runbooks/*.yaml``. The Postgres/pgvector retriever (memory/)
implements the same ``Retriever`` protocol; this BM25 retriever is used in tests,
as the keyword half of hybrid search, and as an offline fallback.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, Field, model_validator

from pagerpilot.contracts import ActionType

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "runbooks"


class RunbookChunk(BaseModel):
    id: str = Field(pattern=r"^rb-[a-z]+-[0-9]{3}$")
    title: str
    service: Literal["api", "worker", "redis", "appdb", "general"]
    status: Literal["current", "deprecated"]
    symptoms: list[str] = Field(default_factory=list)
    allowed_actions: list[ActionType] = Field(default_factory=list)
    text: str

    @model_validator(mode="after")
    def _rules(self) -> "RunbookChunk":
        # Fixes must cite a service runbook; general procedures may only allow observing.
        if self.service == "general" and any(a is not ActionType.observe for a in self.allowed_actions):
            raise ValueError(f"{self.id}: general runbooks may only allow 'observe'")
        # Deprecated guidance can be retrieved (it is a realistic distractor) but never authorizes actions.
        if self.status == "deprecated" and self.allowed_actions:
            raise ValueError(f"{self.id}: deprecated runbooks must have no allowed_actions")
        return self

    def search_text(self) -> str:
        return f"{self.title}\n{' | '.join(self.symptoms)}\n{self.text}"


def load_runbooks(directory: str | Path = DEFAULT_DIR, extra_files: list[str | Path] = ()) -> list[RunbookChunk]:
    files = sorted(Path(directory).glob("*.yaml")) + [Path(p) for p in extra_files]
    chunks: list[RunbookChunk] = []
    for f in files:
        for raw in yaml.safe_load(f.read_text(encoding="utf-8")) or []:
            chunks.append(RunbookChunk.model_validate(raw))
    ids = [c.id for c in chunks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate runbook ids: {sorted(dupes)}")
    return chunks


@dataclass(frozen=True)
class ScoredChunk:
    chunk: RunbookChunk
    score: float


class Retriever(Protocol):
    def search(self, query: str, k: int = 5, service: str | None = None) -> list[ScoredChunk]: ...


_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = set("the a an of to in on for and or is are be with from by at it this that as not no if then".split())


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


class KeywordRetriever:
    """Okapi BM25 over title + symptoms + text. Symptoms are counted twice (higher signal)."""

    def __init__(self, chunks: list[RunbookChunk], k1: float = 1.4, b: float = 0.75):
        self.chunks = chunks
        self.k1, self.b = k1, b
        self.docs = [tokenize(c.search_text() + "\n" + " ".join(c.symptoms)) for c in chunks]
        self.avgdl = sum(map(len, self.docs)) / max(1, len(self.docs))
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in self.docs]

    def search(self, query: str, k: int = 5, service: str | None = None) -> list[ScoredChunk]:
        q = tokenize(query)
        scored: list[ScoredChunk] = []
        for chunk, tf, doc in zip(self.chunks, self.tf, self.docs):
            if service and chunk.service not in (service, "general"):
                continue
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                f = tf[t]
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(doc) / self.avgdl))
            if s > 0:
                scored.append(ScoredChunk(chunk, round(s, 4)))
        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:k]
