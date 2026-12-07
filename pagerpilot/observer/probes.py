"""Health probes for the four shop services (read-only credentials only).

Shop contract (see docs/OBSERVER_API.md, "Shop contract"):
  api     GET {SHOP_API_URL}/health -> 200 when it can serve checkout (DB + redis); non-2xx with
          JSON {"detail": "..."} otherwise. Probe latency above LATENCY_RED_MS also counts as a failure.
  worker  container running AND redis key {HEARTBEAT_KEY} (unix seconds) younger than HEARTBEAT_MAX_AGE_S
  redis   PING
  appdb   SELECT over pg_stat_activity with a read-only role
"""
from __future__ import annotations

import os
import socket
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Callable, Protocol
from urllib.parse import urlparse

import httpx

_DNS_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="dns")
_PROBE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="probe")


def fast_resolve(host: str, timeout_s: float = 1.0) -> str | None:
    """Return an error string if `host` doesn't resolve within timeout_s, else None.

    Connect timeouts don't cover DNS. On Docker Desktop a stopped container's name takes ~8 s to
    fail (the query falls through to the host resolver), which would stall every probe that
    touches it. Measured during integration testing; see docs/OBSERVER_API.md.
    """
    fut = _DNS_POOL.submit(socket.getaddrinfo, host, None)
    try:
        fut.result(timeout=timeout_s)
        return None
    except FutureTimeout:
        return f"{host}: DNS lookup timed out (container down?)"
    except socket.gaierror:
        return f"{host}: name not resolvable (container down?)"


@dataclass
class ProbeResult:
    service: str
    ok: bool
    detail: str = "ok"
    metrics: dict[str, float] = field(default_factory=dict)


class Probes(Protocol):
    def run(self, container_states: dict[str, str]) -> list[ProbeResult]: ...


def _p95(values) -> float:
    v = sorted(values)
    return float(v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]) if v else 0.0


class ShopProbes:
    def __init__(self, *, api_url: str, redis_url: str, db_dsn: str, latency_red_ms: float = 2000,
                 heartbeat_key: str = "worker:heartbeat", heartbeat_max_age_s: float = 30,
                 queue_key: str = "queue:orders", clock: Callable[[], float] = time.time):
        import redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry
        self.api = httpx.Client(base_url=api_url.rstrip("/"), timeout=latency_red_ms / 1000 + 1.5)
        self.api_host = urlparse(api_url).hostname or "api"
        # no client-side retries: a probe must fail fast and let the 2-consecutive rule decide
        self.redis = redis.Redis.from_url(redis_url, socket_timeout=2, socket_connect_timeout=1,
                                          retry=Retry(NoBackoff(), 0))
        self.redis_host = urlparse(redis_url).hostname or "redis"
        self.db_dsn = db_dsn
        self.db_host = urlparse(db_dsn).hostname or "appdb"
        self.latency_red_ms = latency_red_ms
        self.heartbeat_key, self.heartbeat_max_age_s, self.queue_key = heartbeat_key, heartbeat_max_age_s, queue_key
        self.clock = clock
        self.api_latencies: deque[float] = deque(maxlen=20)
        self.api_errors: deque[int] = deque(maxlen=20)

    @classmethod
    def from_env(cls) -> "ShopProbes":
        return cls(api_url=os.getenv("SHOP_API_URL", "http://api:8000"),
                   redis_url=os.environ["SHOP_REDIS_URL"], db_dsn=os.environ["SHOP_DB_DSN"],
                   latency_red_ms=float(os.getenv("LATENCY_RED_MS", 2000)),
                   heartbeat_key=os.getenv("HEARTBEAT_KEY", "worker:heartbeat"),
                   heartbeat_max_age_s=float(os.getenv("HEARTBEAT_MAX_AGE_S", 30)),
                   queue_key=os.getenv("QUEUE_KEY", "queue:orders"))

    # ------------------------------------------------------------------ individual probes
    def probe_api(self) -> ProbeResult:
        t0 = time.monotonic()
        dns = fast_resolve(self.api_host)
        if dns:
            self.api_errors.append(1)
            return ProbeResult("api", False, f"/health unreachable: {dns}",
                               {"p95_ms": round(_p95(self.api_latencies), 1),
                                "error_rate": round(sum(self.api_errors) / len(self.api_errors), 3)})
        try:
            r = self.api.get("/health")
            ms = (time.monotonic() - t0) * 1000
            ok_http = r.status_code < 300
            detail = "ok"
            if not ok_http:
                try:
                    detail = f"/health {r.status_code}: {str(r.json().get('detail', ''))[:200]}"
                except Exception:
                    detail = f"/health {r.status_code}: {r.text[:200]}"
        except httpx.HTTPError as e:
            ms, ok_http, detail = (time.monotonic() - t0) * 1000, False, f"/health unreachable: {type(e).__name__}"
        self.api_latencies.append(ms)
        self.api_errors.append(0 if ok_http else 1)
        p95 = _p95(self.api_latencies)
        ok = ok_http and ms <= self.latency_red_ms
        if ok_http and not ok:
            detail = f"p95 latency {p95:.0f}ms (last {ms:.0f}ms)"
        return ProbeResult("api", ok, detail, {"p95_ms": round(p95, 1), "last_ms": round(ms, 1),
                                                "error_rate": round(sum(self.api_errors) / len(self.api_errors), 3)})

    def probe_redis(self) -> ProbeResult:
        dns = fast_resolve(self.redis_host)
        if dns:
            return ProbeResult("redis", False, f"ConnectionError: {dns}")
        try:
            self.redis.ping()
            info = self.redis.info()
            depth = self.redis.llen(self.queue_key)
            return ProbeResult("redis", True, "ok", {
                "connected_clients": float(info.get("connected_clients", 0)),
                "used_memory_mb": round(float(info.get("used_memory", 0)) / 1e6, 2), "queue_depth": float(depth)})
        except Exception as e:
            return ProbeResult("redis", False, f"{type(e).__name__}: {str(e)[:150]}")

    def probe_worker(self, container_state: str) -> ProbeResult:
        metrics: dict[str, float] = {}
        age = None
        redis_down = bool(fast_resolve(self.redis_host))
        if not redis_down:
            try:
                raw = self.redis.get(self.heartbeat_key)
                age = self.clock() - float(raw) if raw is not None else None
                metrics["queue_depth"] = float(self.redis.llen(self.queue_key))
            except Exception:
                redis_down = True
        if age is not None:
            metrics["heartbeat_age_s"] = round(age, 1)
        if container_state not in ("running", "unknown"):
            return ProbeResult("worker", False, f"container {container_state}", metrics)
        if redis_down:  # say so explicitly, so Triage doesn't blame the worker for a redis outage
            return ProbeResult("worker", False, "cannot reach redis (heartbeat unreadable)", metrics)
        if age is None:
            return ProbeResult("worker", False, "no heartbeat", metrics)
        if age > self.heartbeat_max_age_s:
            return ProbeResult("worker", False, f"heartbeat stale ({age:.0f}s)", metrics)
        return ProbeResult("worker", True, "ok", metrics)

    def probe_appdb(self) -> ProbeResult:
        import psycopg
        dns = fast_resolve(self.db_host)
        if dns:
            return ProbeResult("appdb", False, f"OperationalError: {dns}")
        try:
            with psycopg.connect(self.db_dsn, connect_timeout=3) as c:
                row = c.execute("""
                    SELECT (SELECT count(*) FROM pg_stat_activity),
                           current_setting('max_connections')::int,
                           COALESCE((SELECT max(extract(epoch FROM now() - xact_start)) FROM pg_stat_activity
                                     WHERE xact_start IS NOT NULL AND pid <> pg_backend_pid()), 0),
                           (SELECT count(*) FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid)) > 0)
                """).fetchone()
            return ProbeResult("appdb", True, "ok", {"conn_count": float(row[0]), "max_connections": float(row[1]),
                                                     "longest_txn_s": round(float(row[2]), 1),
                                                     "blocked_queries": float(row[3])})
        except Exception as e:
            return ProbeResult("appdb", False, f"{type(e).__name__}: {str(e).splitlines()[0][:150]}")

    def run(self, container_states: dict[str, str]) -> list[ProbeResult]:
        """All four probes in parallel: one slow dependency must not delay the others."""
        futs = [_PROBE_POOL.submit(self.probe_api),
                _PROBE_POOL.submit(self.probe_worker, container_states.get("worker", "unknown")),
                _PROBE_POOL.submit(self.probe_redis), _PROBE_POOL.submit(self.probe_appdb)]
        return [f.result() for f in futs]
