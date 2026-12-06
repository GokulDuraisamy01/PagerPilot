"""Text embeddings for memory recall and runbook search.

Default: ``HashEmbedder``, deterministic feature hashing of unigrams+bigrams into 384 dims.
It's free, offline and reproducible (good for evaluation), and strong enough for
symptom/error-string similarity. ``OpenAIEmbedder`` (EMBED_MODEL, e.g. text-embedding-3-small
with dimensions=384) can be swapped in with the same vector size.
"""
from __future__ import annotations

import hashlib
import math
import os
from typing import Protocol

from pagerpilot.triage.runbooks import tokenize

DIM = 384


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


class HashEmbedder:
    dim = DIM

    def embed(self, text: str) -> list[float]:
        toks = tokenize(text)
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]


class OpenAIEmbedder:  # pragma: no cover - needs network
    dim = DIM

    def __init__(self, model: str | None = None):
        from openai import OpenAI
        self.model = model or os.environ["EMBED_MODEL"]
        self.client = OpenAI(base_url=os.getenv("LLM_BASE_URL"), api_key=os.environ["LLM_API_KEY"])

    def embed(self, text: str) -> list[float]:
        r = self.client.embeddings.create(model=self.model, input=text[:8000], dimensions=self.dim)
        return list(r.data[0].embedding)


def default_embedder() -> Embedder:
    return OpenAIEmbedder() if os.getenv("EMBED_MODEL") else HashEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # inputs are L2-normalized
