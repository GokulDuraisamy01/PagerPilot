"""Observer service: the ONLY view the Triage agent has of the shop (read-only).

Endpoints match docs/OBSERVER_API.md (consumed by pagerpilot.triage.observe.HttpObserver):
    GET /health  /containers  /metrics/{service}  /logs/{service}?since_s=&limit=  /healthz

A background loop runs the probes every POLL_S seconds. A service is RED only after
RED_AFTER (default 2) consecutive failed checks, so one slow request doesn't open an incident;
it turns green on the first passing check. Docker access goes through a GET-only socket proxy.

Run: uvicorn pagerpilot.observer.app:create_app --factory --port 9200
"""
from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, HTTPException, Query

from pagerpilot.observer.probes import ProbeResult, Probes

SERVICES = ("api", "worker", "redis", "appdb")


@dataclass
class ServiceStatus:
    status: str = "unknown"  # never green before a probe has actually passed
    detail: str = "not yet checked"
    consecutive_failures: int = 0
    last_checked: float = 0.0
    metrics: dict[str, float] = field(default_factory=dict)


class HealthTracker:
    def __init__(self, red_after: int = 2, stale_after_s: float | None = None):
        self.red_after = red_after
        self.stale_after_s = stale_after_s
        self.state = {s: ServiceStatus() for s in SERVICES}

    def update(self, results: list[ProbeResult], now: float) -> None:
        for r in results:
            st = self.state.setdefault(r.service, ServiceStatus())
            st.last_checked = now
            st.metrics = r.metrics
            if r.ok:
                st.consecutive_failures, st.status, st.detail = 0, "green", "ok"
            else:
                st.consecutive_failures += 1
                st.detail = r.detail
                st.status = "red" if st.consecutive_failures >= self.red_after else "green"

    def _view(self, st: ServiceStatus, now: float) -> tuple[str, str]:
        if st.last_checked <= 0:
            return "unknown", "not yet checked"
        if self.stale_after_s is not None and now - st.last_checked > self.stale_after_s:
            return "unknown", f"stale: last check {now - st.last_checked:.0f}s ago"
        if st.status == "red":
            return "red", st.detail
        return st.status, "ok" if st.consecutive_failures == 0 else f"degraded: {st.detail}"

    def health(self, now: float | None = None) -> list[dict[str, Any]]:
        now = time.time() if now is None else now
        return [dict(zip(("service", "status", "detail"), (s, *self._view(st, now))))
                for s, st in self.state.items()]


class Observer:
    def __init__(self, probes: Probes, docker, *, poll_s: float = 5.0, red_after: int = 2):
        self.probes, self.docker = probes, docker
        self.poll_s = poll_s
        # A probe loop that keeps failing must not keep serving its last green (stale -> unknown).
        self.tracker = HealthTracker(red_after, stale_after_s=max(3 * poll_s, 15.0))
        self.ts = 0.0
        self.loop_errors = 0

    def container_states(self) -> dict[str, str]:
        try:
            return {c["service"]: c["state"] for c in self.docker.containers(list(SERVICES))}
        except Exception:
            return {}

    def check_once(self) -> None:
        results = self.probes.run(self.container_states())
        self.ts = time.time()
        self.tracker.update(results, self.ts)

    async def run_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check_once)
            except Exception:
                self.loop_errors += 1
            await asyncio.sleep(self.poll_s)


def create_app(observer: Observer | None = None, *, start_loop: bool = True) -> FastAPI:
    if observer is None:
        from pagerpilot.observer.docker_api import DockerReader
        from pagerpilot.observer.probes import ShopProbes
        observer = Observer(ShopProbes.from_env(),
                            DockerReader(os.getenv("DOCKER_URL", "http://socket-proxy-ro:2375"),
                                         project=os.getenv("COMPOSE_PROJECT") or None),
                            poll_s=float(os.getenv("POLL_S", 5)), red_after=int(os.getenv("RED_AFTER", 2)))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(observer.run_forever()) if start_loop else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="PagerPilot Observer (read-only)", lifespan=lifespan)
    app.state.observer = observer

    def svc_or_404(service: str) -> str:
        if service not in SERVICES:
            raise HTTPException(404, "unknown service")
        return service

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "last_check": observer.ts, "loop_errors": observer.loop_errors}

    @app.get("/health")
    def health():
        return {"ts": observer.ts, "services": observer.tracker.health()}

    @app.get("/containers")
    def containers():
        return {"containers": observer.docker.containers(list(SERVICES))}

    @app.get("/metrics/{service}")
    def metrics(service: str):
        svc_or_404(service)
        return {"service": service, "metrics": observer.tracker.state[service].metrics}

    @app.get("/logs/{service}")
    def logs(service: str, since_s: int = Query(120, ge=1, le=3600), limit: int = Query(200, ge=1, le=1000)):
        svc_or_404(service)
        return {"service": service, "lines": observer.docker.logs(service, since_s=since_s, limit=limit)}

    return app
