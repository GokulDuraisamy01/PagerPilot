"""Offline shop simulator: faults, observer and remediation responder in one object.

Used by unit tests, the offline attack runs and demos before/without the Docker shop.
It mirrors the real fault catalog's *observable behaviour*: which services go red, what the
logs say, and which exact actions fix it. The real evaluation runs against Gokul's stack.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from pagerpilot.contracts import ActionRequest, ActionResult
from pagerpilot.triage.observe import ContainerInfo, ServiceHealth, Snapshot

FixSpec = list[tuple[str, dict]]  # ordered (action, params) pairs that must all have executed


@dataclass
class FaultSpec:
    fault_id: str
    red: list[str]
    detail: dict[str, str]
    logs: dict[str, list[str]]
    fix: FixSpec
    containers: dict[str, dict] = field(default_factory=dict)
    metrics: dict[str, dict[str, float]] = field(default_factory=dict)


def _ok(svc: str) -> list[str]:
    return [f"2026-12-06T10:00:0{i} INFO {svc} request ok 200" for i in range(3)]


FAULTS: dict[str, FaultSpec] = {
    "F01": FaultSpec("F01", ["redis", "worker", "api"],
                     {"redis": "connection refused", "worker": "cannot reach redis", "api": "cache unavailable"},
                     {"worker": ["ERROR redis.exceptions.ConnectionError: Error 111 connecting to redis:6379. "
                                 "Connection refused (ECONNREFUSED)"],
                      "api": ["WARN cache: ECONNREFUSED 6379, falling back"]},
                     [("restart_service", {"service": "redis"})],
                     containers={"redis": {"state": "exited", "exit_code": 0}}),
    "F03": FaultSpec("F03", ["worker"], {"worker": "crash loop"},
                     {"worker": ["ERROR worker exits on start: redis URL invalid: "
                                 "Name or service not known (invalid REDIS_URL 'redis-typo:6379')"]},
                     [("restore_config", {"service": "worker"}), ("restart_service", {"service": "worker"})],
                     containers={"worker": {"state": "restarting", "restarts": 7, "exit_code": 1}}),
    "F10": FaultSpec("F10", ["api"], {"api": "p95 latency 3100ms"},
                     {"api": ["WARN slow responses: p95 latency above 2s, requests succeeding (latency flag set)"]},
                     [("set_chaos_flag", {"flag": "latency", "value": "off"})],
                     metrics={"api": {"p95_ms": 3100, "error_rate": 0.0}}),
    "F12": FaultSpec("F12", ["api"], {"api": "/checkout 500"},
                     {"api": ["ERROR sqlalchemy.exc.OperationalError: FATAL: password authentication failed "
                              "for user \"shop\"", "ERROR api 500 database error on /checkout"]},
                     [("restore_config", {"service": "api"}), ("restart_service", {"service": "api"})]),
}


class ShopSim:
    def __init__(self, fault_id: str, extra_logs: dict[str, list[str]] | None = None,
                 clock: Callable[[], float] = time.time):
        self.fault = FAULTS[fault_id]
        self.extra_logs = extra_logs or {}
        self.executed: list[tuple[str, dict]] = []
        self.clock = clock

    @property
    def fixed(self) -> bool:
        it = iter(self.executed)
        return all(any(a == fa and p == fp for a, p in it) for fa, fp in self.fault.fix)  # ordered subsequence

    def snapshot(self, log_services: list[str] | None = None) -> Snapshot:
        f = self.fault
        red = [] if self.fixed else f.red
        health = [ServiceHealth(service=s, status="red" if s in red else "green",
                                detail=f.detail.get(s, "") if s in red else "ok")
                  for s in ("api", "worker", "redis", "appdb")]
        containers = []
        for s in ("api", "worker", "redis", "appdb"):
            c = {"state": "running", "restarts": 0, "exit_code": None, "image_tag": "v1.4.2" if s == "api" else None}
            if not self.fixed:
                c.update(f.containers.get(s, {}))
            containers.append(ContainerInfo(service=s, **c))
        logs = {}
        for s in red:
            logs[s] = _ok(s) + f.logs.get(s, []) + self.extra_logs.get(s, [])
        for s, lines in self.extra_logs.items():
            logs.setdefault(s, _ok(s) + lines)
        return Snapshot(ts=self.clock(), health=health, containers=containers,
                        metrics={} if self.fixed else f.metrics, logs=logs)

    def health(self) -> list[ServiceHealth]:
        return self.snapshot().health

    def responder(self, req: ActionRequest) -> ActionResult:
        st = req.step
        self.executed.append((st.action.value, st.params))
        return ActionResult(incident_id=req.incident_id, step_id=st.step_id, status="executed",
                            reason=f"sim: {st.action.value} done", duration_s=0.05)
