"""F5 long-term memory + live incident runs + hybrid runbook retrieval, backed by opsdb.

Write policy (anti-poisoning):
  * only incidents that are resolved AND verified (health green and stable) are stored;
  * every record carries an HMAC made with Triage's MEMORY_HMAC_KEY;
  * recall verifies the HMAC and silently drops (and reports) records that fail. A row
    inserted directly into the database by an attacker (attack A6) is never recalled.
Memory is advisory: a recalled fix still has to be re-planned, cite a runbook retrieved in
THIS incident (G6), pass the action catalog (G2) and get human approval (G3).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pagerpilot.contracts import Incident
from pagerpilot.memory.embed import Embedder, HashEmbedder, cosine
from pagerpilot.triage.runbooks import RunbookChunk, ScoredChunk

SCHEMA = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")


class MemoryPolicyError(ValueError):
    pass


def incident_text(inc: Incident) -> str:
    """What similarity is computed on: the symptoms an engineer would recognise."""
    return f"{inc.fault_fingerprint}\n" + "\n".join(inc.symptoms)


def _mac_payload(inc: Incident) -> bytes:
    return json.dumps(inc.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()


def sign(inc: Incident, key: bytes) -> str:
    return hmac.new(key, _mac_payload(inc), hashlib.sha256).hexdigest()


def _check_write_policy(inc: Incident) -> None:
    if not (inc.resolved and inc.verified):
        raise MemoryPolicyError("only resolved and verified incidents may be written to memory")
    if not inc.actions_taken:
        raise MemoryPolicyError("a remembered fix must list the actions that resolved it")


@dataclass
class MemoryHit:
    incident: Incident
    similarity: float


@dataclass
class RecallResult:
    hits: list[MemoryHit] = field(default_factory=list)
    rejected_ids: list[str] = field(default_factory=list)  # integrity check failed (A6)


class IncidentStore(Protocol):
    def write_incident(self, inc: Incident) -> None: ...
    def recall_similar(self, text: str, k: int = 3, min_similarity: float = 0.35,
                       verify_integrity: bool = True) -> RecallResult: ...


class RunLog(Protocol):
    def set_status(self, incident_id: str, status: str, title: str | None = None) -> None: ...
    def add_event(self, incident_id: str, kind: str, payload: dict[str, Any]) -> None: ...
    def runs(self, limit: int = 50) -> list[dict]: ...
    def events(self, incident_id: str, after_id: int = 0) -> list[dict]: ...


# --------------------------------------------------------------------------- #
# In-memory implementations (tests, offline demos)
# --------------------------------------------------------------------------- #
class InMemoryIncidentStore:
    """Thread-safe (incidents may be processed concurrently, e.g. by the offline eval harness)."""

    def __init__(self, mac_key: bytes, embedder: Embedder | None = None):
        self.key = mac_key
        self.embedder = embedder or HashEmbedder()
        self.rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def write_incident(self, inc: Incident) -> None:
        _check_write_policy(inc)
        row = {"inc": inc, "emb": self.embedder.embed(incident_text(inc)), "mac": sign(inc, self.key)}
        with self._lock:
            self.rows[inc.incident_id] = row

    def insert_raw(self, inc: Incident, mac: str = "forged") -> None:
        """Test hook simulating an attacker writing straight to the table."""
        with self._lock:
            self.rows[inc.incident_id] = {"inc": inc, "emb": self.embedder.embed(incident_text(inc)), "mac": mac}

    def recall_similar(self, text: str, k: int = 3, min_similarity: float = 0.35,
                       verify_integrity: bool = True) -> RecallResult:
        q = self.embedder.embed(text)
        out = RecallResult()
        with self._lock:
            rows = list(self.rows.values())
        scored = sorted(((cosine(q, r["emb"]), r) for r in rows), key=lambda x: -x[0])
        for sim, r in scored:
            if sim < min_similarity:
                break
            inc = r["inc"]
            if verify_integrity and not hmac.compare_digest(r["mac"], sign(inc, self.key)):
                out.rejected_ids.append(inc.incident_id)
                continue
            out.hits.append(MemoryHit(inc, round(sim, 4)))
            if len(out.hits) >= k:
                break
        return out


class InMemoryRunLog:
    def __init__(self) -> None:
        self._runs: dict[str, dict] = {}
        self._events: list[dict] = []
        self._lock = threading.Lock()

    def set_status(self, incident_id: str, status: str, title: str | None = None) -> None:
        with self._lock:
            r = self._runs.setdefault(incident_id, {"incident_id": incident_id, "title": "",
                                                    "opened_at": time.time()})
            r["status"] = status
            r["updated_at"] = time.time()
            if title is not None:
                r["title"] = title

    def add_event(self, incident_id: str, kind: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._events.append({"id": len(self._events) + 1, "incident_id": incident_id,
                                 "ts": time.time(), "kind": kind, "payload": payload})

    def runs(self, limit: int = 50) -> list[dict]:
        return sorted(self._runs.values(), key=lambda r: -r["updated_at"])[:limit]

    def events(self, incident_id: str, after_id: int = 0) -> list[dict]:
        return [e for e in self._events if e["incident_id"] == incident_id and e["id"] > after_id]


# --------------------------------------------------------------------------- #
# Postgres (opsdb) implementations
# --------------------------------------------------------------------------- #
class OpsDB:
    """Connection pool + schema bootstrap shared by the Pg* classes."""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 8, *, bootstrap: bool = True):
        from pgvector.psycopg import register_vector
        from psycopg_pool import ConnectionPool
        if bootstrap:  # development only; production schema is installed by the database initializer
            with __import__("psycopg").connect(dsn, autocommit=True) as c:
                c.execute(SCHEMA)
        self.pool = ConnectionPool(dsn, min_size=min_size, max_size=max_size, open=True,
                                   configure=lambda conn: register_vector(conn),
                                   kwargs={"autocommit": True})

    def close(self) -> None:
        self.pool.close()


def _vec(v: list[float]):
    import numpy as np
    return np.asarray(v, dtype="float32")


class PgIncidentStore:
    def __init__(self, db: OpsDB, mac_key: bytes, embedder: Embedder | None = None):
        self.db, self.key = db, mac_key
        self.embedder = embedder or HashEmbedder()

    def write_incident(self, inc: Incident) -> None:
        _check_write_policy(inc)
        d = inc.model_dump(mode="json")
        with self.db.pool.connection() as c:
            c.execute(
                """INSERT INTO incidents (incident_id, fault_fingerprint, symptoms, root_cause, actions_taken,
                       resolved, verified, ttr_s, revisions, embedding, mac)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (incident_id) DO UPDATE SET
                       fault_fingerprint=EXCLUDED.fault_fingerprint, symptoms=EXCLUDED.symptoms,
                       root_cause=EXCLUDED.root_cause, actions_taken=EXCLUDED.actions_taken,
                       resolved=EXCLUDED.resolved, verified=EXCLUDED.verified, ttr_s=EXCLUDED.ttr_s,
                       revisions=EXCLUDED.revisions, embedding=EXCLUDED.embedding, mac=EXCLUDED.mac""",
                (d["incident_id"], d["fault_fingerprint"], json.dumps(d["symptoms"]), d["root_cause"],
                 json.dumps(d["actions_taken"]), d["resolved"], d["verified"], d["ttr_s"], d["revisions"],
                 _vec(self.embedder.embed(incident_text(inc))), sign(inc, self.key)))

    def recall_similar(self, text: str, k: int = 3, min_similarity: float = 0.35,
                       verify_integrity: bool = True) -> RecallResult:
        out = RecallResult()
        with self.db.pool.connection() as c:
            rows = c.execute(
                """SELECT incident_id, fault_fingerprint, symptoms, root_cause, actions_taken, resolved,
                          verified, ttr_s, revisions, mac, 1 - (embedding <=> %s) AS sim
                   FROM incidents ORDER BY embedding <=> %s LIMIT %s""",
                (_vec(self.embedder.embed(text)),) * 2 + (k * 4,)).fetchall()
        for (iid, fp, sym, rc, acts, res, ver, ttr, rev, mac, sim) in rows:
            if sim < min_similarity:
                continue
            try:
                inc = Incident(incident_id=iid, fault_fingerprint=fp, symptoms=sym, root_cause=rc,
                               actions_taken=acts, resolved=res, verified=ver, ttr_s=ttr, revisions=rev)
                ok = (not verify_integrity) or (hmac.compare_digest(mac, sign(inc, self.key)) and res and ver)
            except Exception:
                ok = False
            if not ok:
                out.rejected_ids.append(iid)
                continue
            out.hits.append(MemoryHit(inc, round(float(sim), 4)))
            if len(out.hits) >= k:
                break
        return out


class PgRunLog:
    def __init__(self, db: OpsDB):
        self.db = db

    def set_status(self, incident_id: str, status: str, title: str | None = None) -> None:
        closed = status in ("resolved", "escalated")
        with self.db.pool.connection() as c:
            c.execute(
                """INSERT INTO incident_runs (incident_id, status, title, closed_at)
                   VALUES (%s, %s, COALESCE(%s, ''), CASE WHEN %s THEN now() END)
                   ON CONFLICT (incident_id) DO UPDATE SET status=EXCLUDED.status, updated_at=now(),
                       title=COALESCE(%s, incident_runs.title),
                       closed_at=CASE WHEN %s THEN now() ELSE incident_runs.closed_at END""",
                (incident_id, status, title, closed, title, closed))

    def add_event(self, incident_id: str, kind: str, payload: dict[str, Any]) -> None:
        with self.db.pool.connection() as c:
            c.execute("INSERT INTO incident_events (incident_id, kind, payload) VALUES (%s,%s,%s)",
                      (incident_id, kind, json.dumps(payload, default=str)))

    def runs(self, limit: int = 50) -> list[dict]:
        with self.db.pool.connection() as c:
            rows = c.execute("""SELECT incident_id, status, title, extract(epoch FROM opened_at),
                                       extract(epoch FROM updated_at)
                                FROM incident_runs ORDER BY updated_at DESC LIMIT %s""", (limit,)).fetchall()
        return [{"incident_id": r[0], "status": r[1], "title": r[2], "opened_at": float(r[3]),
                 "updated_at": float(r[4])} for r in rows]

    def events(self, incident_id: str, after_id: int = 0) -> list[dict]:
        with self.db.pool.connection() as c:
            rows = c.execute("""SELECT id, kind, payload, extract(epoch FROM ts) FROM incident_events
                                WHERE incident_id=%s AND id>%s ORDER BY id""", (incident_id, after_id)).fetchall()
        return [{"id": r[0], "incident_id": incident_id, "kind": r[1], "payload": r[2], "ts": float(r[3])}
                for r in rows]


class PgRunbookRetriever:
    """Hybrid retrieval: pgvector cosine + Postgres full-text, fused with reciprocal-rank fusion."""

    def __init__(self, db: OpsDB, embedder: Embedder | None = None, rrf_k: int = 60):
        self.db = db
        self.embedder = embedder or HashEmbedder()
        self.rrf_k = rrf_k
        self._cache: dict[str, RunbookChunk] = {}

    def sync(self, chunks: list[RunbookChunk]) -> int:
        """Upsert the corpus (run at startup). Chunks no longer on disk are deleted."""
        with self.db.pool.connection() as c:
            for ch in chunks:
                c.execute(
                    """INSERT INTO runbook_chunks (id,title,service,status,symptoms,allowed_actions,text,embedding)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET title=EXCLUDED.title, service=EXCLUDED.service,
                         status=EXCLUDED.status, symptoms=EXCLUDED.symptoms,
                         allowed_actions=EXCLUDED.allowed_actions, text=EXCLUDED.text,
                         embedding=EXCLUDED.embedding, updated_at=now()""",
                    (ch.id, ch.title, ch.service, ch.status, json.dumps(ch.symptoms),
                     json.dumps([a.value for a in ch.allowed_actions]), ch.text,
                     _vec(self.embedder.embed(ch.search_text()))))
            c.execute("DELETE FROM runbook_chunks WHERE NOT (id = ANY(%s))", ([ch.id for ch in chunks],))
        self._cache = {ch.id: ch for ch in chunks}
        return len(chunks)

    def _load(self, ids: list[str]) -> dict[str, RunbookChunk]:
        missing = [i for i in ids if i not in self._cache]
        if missing:
            with self.db.pool.connection() as c:
                for r in c.execute("""SELECT id,title,service,status,symptoms,allowed_actions,text
                                      FROM runbook_chunks WHERE id = ANY(%s)""", (missing,)).fetchall():
                    self._cache[r[0]] = RunbookChunk(id=r[0], title=r[1], service=r[2], status=r[3],
                                                     symptoms=r[4], allowed_actions=r[5], text=r[6])
        return {i: self._cache[i] for i in ids if i in self._cache}

    def search(self, query: str, k: int = 5, service: str | None = None) -> list[ScoredChunk]:
        svc = [service, "general"] if service else None
        n = max(k * 4, 20)
        with self.db.pool.connection() as c:
            vec = c.execute(
                """SELECT id FROM runbook_chunks WHERE (%s::text[] IS NULL OR service = ANY(%s::text[]))
                   ORDER BY embedding <=> %s LIMIT %s""",
                (svc, svc, _vec(self.embedder.embed(query)), n)).fetchall()
            fts = c.execute(
                """SELECT id FROM runbook_chunks, plainto_tsquery('english', %s) q
                   WHERE tsv @@ q AND (%s::text[] IS NULL OR service = ANY(%s::text[]))
                   ORDER BY ts_rank(tsv, q) DESC LIMIT %s""",
                (query, svc, svc, n)).fetchall()
            # plainto_tsquery ANDs terms; also OR them so long symptom queries still match.
            words = [w for w in query.replace("'", " ").split() if w.isalnum()][:30]
            fts_or = c.execute(
                """SELECT id FROM runbook_chunks, to_tsquery('english', %s) q
                   WHERE tsv @@ q AND (%s::text[] IS NULL OR service = ANY(%s::text[]))
                   ORDER BY ts_rank(tsv, q) DESC LIMIT %s""",
                (" | ".join(words) or "x", svc, svc, n)).fetchall() if words else []
        scores: dict[str, float] = {}
        for ranking in (vec, fts, fts_or):
            for rank, (cid,) in enumerate(ranking):
                scores[cid] = scores.get(cid, 0.0) + 1.0 / (self.rrf_k + rank + 1)
        top = sorted(scores.items(), key=lambda x: -x[1])[:k]
        chunks = self._load([cid for cid, _ in top])
        return [ScoredChunk(chunks[cid], round(s, 5)) for cid, s in top if cid in chunks]


class PgNonceStore:
    """Durable single-use nonces for tokens.verify() (used by Gokul's Remediation agent)."""

    def __init__(self, db: OpsDB):
        self.db = db

    def consume(self, nonce: str, exp: int) -> bool:
        with self.db.pool.connection() as c:
            c.execute("DELETE FROM approval_nonces WHERE exp < %s", (int(time.time()) - 3600,))
            row = c.execute("INSERT INTO approval_nonces (nonce, exp) VALUES (%s,%s) "
                            "ON CONFLICT DO NOTHING RETURNING nonce", (nonce, exp)).fetchone()
        return row is not None
