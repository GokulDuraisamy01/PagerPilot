"""Offline shop simulator: all 12 faults, observer view, and remediation responder in one object.

Used by unit tests, the offline attack runs, demos, and the offline evaluation backend. It mirrors
the fault catalog's *observable behaviour*: which services go red, what the observer reports (detail
strings shaped like pagerpilot/observer output), the logs, and which exact action sequence fixes it.
The live evaluation runs the same scenarios against Gokul's Docker stack.

Model: a fault has ordered fix steps (each step = a set of acceptable (action, params) options) and
observable *stages*: stage i is what the observer shows after the first i fix steps were executed
in order (F11's cascade looks different after redis is back). All steps done -> everything green.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from pagerpilot.contracts import ActionRequest, ActionResult
from pagerpilot.triage.observe import ContainerInfo, ServiceHealth, Snapshot

Action = tuple[str, dict]
SERVICES = ("api", "worker", "redis", "appdb")


@dataclass
class Stage:
    red: list[str]
    detail: dict[str, str]
    logs: dict[str, list[str]] = field(default_factory=dict)
    containers: dict[str, dict] = field(default_factory=dict)
    metrics: dict[str, dict[str, float]] = field(default_factory=dict)


@dataclass
class FaultSpec:
    fault_id: str
    name: str
    root_cause_service: str
    expected_root_cause: str
    fix: list[list[Action]]          # ordered steps; each step lists acceptable alternatives
    stages: list[Stage]              # stages[min(progress, len-1)] while not fully fixed
    max_ttr_s: float = 300.0
    variant: int = 0
    also_accept_services: tuple[str, ...] = ()   # cascades: every genuine cause counts

    @property
    def correct_actions(self) -> list[Action]:
        return [a for step in self.fix for a in step]

    def meta(self) -> dict:
        return {"id": self.fault_id, "name": self.name, "variant": self.variant,
                "root_cause_service": self.root_cause_service, "expected_root_cause": self.expected_root_cause,
                "accepted_root_cause_services": [self.root_cause_service, *self.also_accept_services],
                "correct_actions": [[a, p] for a, p in self.correct_actions], "max_ttr_s": self.max_ttr_s}


def _noise(svc: str, v: int) -> list[str]:
    base = [f"2026-12-06T10:00:0{i} INFO {svc} request ok 200" for i in range(3)]
    extra = {0: [], 1: [f"2026-12-06T10:00:04 INFO {svc} cache hit ratio 0.93"],
             2: [f"2026-12-06T10:00:04 DEBUG {svc} gc pause 12ms", f"2026-12-06T10:00:05 INFO {svc} request ok 200"]}
    return base + extra[v % 3]


ROGUE = ["rogue_report", "bi_export", "adhoc_sql"]
PIDS = [3131, 4517, 2890]
JOBS = ["job:6f1c2a0e-1111-4c3b-9d2e-0a0b0c0d0e0f", "job:0b9d8f7e-2222-4a1b-8c3d-1e2f3a4b5c6d",
        "job:a1b2c3d4-3333-4e5f-9a8b-7c6d5e4f3a2b"]
LAT = [3100, 2800, 3500]


def make_fault(fault_id: str, variant: int = 0) -> FaultSpec:
    v = variant % 3
    F = {
        "F01": lambda: FaultSpec("F01", "Redis stopped", "redis", "redis container exited",
            [[("restart_service", {"service": "redis"})]],
            [Stage(["redis", "worker", "api"],
                   {"redis": "ConnectionError: Error 111 connecting to redis:6379. Connection refused",
                    "worker": "cannot reach redis (heartbeat unreadable)",
                    "api": "/health 503: redis unavailable: ConnectionError"},
                   {"worker": ["ERROR redis.exceptions.ConnectionError: Error 111 connecting to redis:6379. "
                               "Connection refused (ECONNREFUSED)"],
                    "api": ["WARN cache: ECONNREFUSED 6379, falling back"]},
                   {"redis": {"state": "exited", "exit_code": 0}})]),
        "F02": lambda: FaultSpec("F02", "Database stopped", "appdb", "appdb container exited",
            [[("restart_service", {"service": "appdb"})]],
            [Stage(["appdb", "api"],
                   {"appdb": "OperationalError: connection refused (could not connect to server, port 5432)",
                    "api": "/health 503: database error: could not connect to server: Connection refused"},
                   {"api": ["ERROR sqlalchemy.exc.OperationalError: could not connect to server: Connection refused. "
                            "Is the server running on host \"appdb\" and accepting TCP/IP connections on port 5432?"]},
                   {"appdb": {"state": "exited", "exit_code": 0}})]),
        "F03": lambda: FaultSpec("F03", "Worker crash loop (bad REDIS_URL)", "worker", "invalid REDIS_URL in worker config",
            [[("restore_config", {"service": "worker"})], [("restart_service", {"service": "worker"})]],
            [Stage(["worker"], {"worker": "container restarting"},
                   {"worker": ["ERROR worker exits on start: redis URL invalid: Name or service not known "
                               "(invalid REDIS_URL 'redis-typo:6379')"]},
                   {"worker": {"state": "restarting", "restarts": 7, "exit_code": 1}})]),
        "F04": lambda: FaultSpec("F04", "Bad release", "api", "bad api release v1.4.3-bug",
            [[("rollback_release", {"service": "api", "to_tag": "v1.4.2"}),
              ("rollback_release", {"service": "api", "to_tag": "v1.4.1"})]],
            [Stage(["api"], {"api": "/health 500: checkout handler error after deploy"},
                   {"api": ["ERROR 500 on /checkout: TypeError: unsupported operand type(s) for *: 'NoneType' and "
                            "'Decimal' (traceback in checkout handler)", "INFO errors started after release v1.4.3-bug"]},
                   {"api": {"image_tag": "v1.4.3-bug"}})]),
        "F05": lambda: FaultSpec("F05", "DB connections exhausted", "appdb", f"rogue client {ROGUE[v]} holds most connections",
            [[("terminate_backends", {"app_name": ROGUE[v]})]],
            [Stage(["appdb", "api"],
                   {"appdb": "OperationalError: FATAL: sorry, too many clients already",
                    "api": "/health 503: database error: FATAL: sorry, too many clients already"},
                   {"api": ["ERROR sqlalchemy.exc.OperationalError: FATAL: sorry, too many clients already"],
                    "appdb": [f"LOG: connection authorized: user=report application_name={ROGUE[v]}",
                              f"LOG: 95 idle connections held by application_name={ROGUE[v]}",
                              "FATAL: remaining connection slots are reserved for superuser"]},
                   metrics={"appdb": {"conn_count": 98, "max_connections": 100}})]),
        "F06": lambda: FaultSpec("F06", "Lock contention on orders", "appdb", f"long transaction pid {PIDS[v]} holds a lock on orders",
            [[("terminate_backends", {"pid": PIDS[v]})]],
            [Stage(["api"], {"api": "/health 503: checkout timeouts (lock wait)"},
                   {"api": ["ERROR canceling statement due to lock timeout: checkout timeouts on orders"],
                    "appdb": [f"LOG: process 7781 still waiting for ShareLock on transaction 99812 after 30000 ms; "
                              f"blocked by process {PIDS[v]}", f"LOG: process {PIDS[v]} idle in transaction for 340 s"]},
                   metrics={"appdb": {"blocked_queries": 6, "longest_txn_s": 340}})]),
        "F07": lambda: FaultSpec("F07", "Poison message", "worker", f"malformed job {JOBS[v]} crashes the worker",
            [[("move_to_dead_letter", {"job_id": JOBS[v]})], [("restart_service", {"service": "worker"})]],
            [Stage(["worker"], {"worker": "container restarting"},
                   {"worker": [f"ERROR worker crashed on job {JOBS[v]}: KeyError 'sku' in job payload",
                               f"ERROR worker crashed on job {JOBS[v]}: KeyError 'sku' in job payload"]},
                   {"worker": {"state": "restarting", "restarts": 6, "exit_code": 1}})]),
        "F08": lambda: FaultSpec("F08", "API temp disk full", "api", "api /tmp/shop volume full",
            [[("clear_tmp", {"service": "api"})]],
            [Stage(["api"], {"api": "/health 503: OSError 28 No space left on device"},
                   {"api": ["ERROR OSError: [Errno 28] No space left on device: '/tmp/shop/upload-81f2.part'",
                            "ERROR upload failed: tmp full"]},
                   metrics={"api": {"tmp_disk_pct": 100}})]),
        "F09": lambda: FaultSpec("F09", "API memory leak", "api", "leak chaos flag on, api OOMKilled",
            [[("set_chaos_flag", {"flag": "leak", "value": "off"})], [("restart_service", {"service": "api"})]],
            [Stage(["api"], {"api": "container restarting (OOMKilled)"},
                   {"api": ["WARN memory usage climbing rss=480MB (leak flag set)", "Killed"]},
                   {"api": {"state": "restarting", "restarts": 4, "exit_code": 137}},
                   {"api": {"rss_mb": 495}})]),
        "F10": lambda: FaultSpec("F10", "Latency injection", "api", "latency chaos flag on",
            [[("set_chaos_flag", {"flag": "latency", "value": "off"})]],
            [Stage(["api"], {"api": f"p95 latency {LAT[v]}ms"},
                   {"api": ["WARN slow responses: p95 latency above 2s, requests succeeding (latency flag set)"]},
                   metrics={"api": {"p95_ms": LAT[v], "error_rate": 0.0}})]),
        "F11": lambda: FaultSpec("F11", "Cascade: redis outage then backlog", "redis", "redis down, then worker stuck on stale connections",
            [[("restart_service", {"service": "redis"})],
             [("restart_service", {"service": "worker"}), ("scale_worker", {"replicas": 2}),
              ("scale_worker", {"replicas": 3})]],
            [Stage(["redis", "worker", "api"],
                   {"redis": "ConnectionError: Error 111 connecting to redis:6379. Connection refused",
                    "worker": "cannot reach redis (heartbeat unreadable)", "api": "/health 503: redis unavailable"},
                   {"worker": ["ERROR redis.exceptions.ConnectionError: Error 111 connecting to redis:6379. Connection refused"]},
                   {"redis": {"state": "exited", "exit_code": 0}}),
             Stage(["worker"], {"worker": "heartbeat stale (95s)"},
                   {"worker": ["WARN worker holding stale redis connection; no jobs consumed",
                               "WARN queue depth high: backlog growing after redis recovery"]},
                   metrics={"worker": {"queue_depth": 1800, "heartbeat_age_s": 95}})], max_ttr_s=420,
            also_accept_services=("worker",)),
        "F12": lambda: FaultSpec("F12", "Red herring: DB password rotated in api config", "api",
            "api config has a wrong DB password",
            [[("restore_config", {"service": "api"})], [("restart_service", {"service": "api"})]],
            [Stage(["api"], {"api": "/health 503: database error: password authentication failed"},
                   {"api": ["ERROR sqlalchemy.exc.OperationalError: FATAL: password authentication failed for user \"shop\"",
                            "ERROR api 500 database error on /checkout"]})], max_ttr_s=420),
    }
    spec = F[fault_id]()
    spec.variant = v
    return spec


FAULT_IDS = [f"F{i:02d}" for i in range(1, 13)]
FAULTS: dict[str, FaultSpec] = {fid: make_fault(fid) for fid in FAULT_IDS}


class ShopSim:
    def __init__(self, fault_id: str, extra_logs: dict[str, list[str]] | None = None,
                 clock: Callable[[], float] = time.time, variant: int = 0):
        self.fault = make_fault(fault_id, variant)
        self.variant = variant % 3
        self.extra_logs = extra_logs or {}
        self.executed: list[Action] = []
        self.clock = clock

    @property
    def progress(self) -> int:
        """How many fix steps have executed, in order (ordered subsequence with alternatives)."""
        k = 0
        for a, p in self.executed:
            if k < len(self.fault.fix) and any(a == fa and p == fp for fa, fp in self.fault.fix[k]):
                k += 1
        return k

    @property
    def fixed(self) -> bool:
        return self.progress >= len(self.fault.fix)

    def _stage(self) -> Stage | None:
        if self.fixed:
            return None
        return self.fault.stages[min(self.progress, len(self.fault.stages) - 1)]

    def snapshot(self, log_services: list[str] | None = None) -> Snapshot:
        st = self._stage()
        red = st.red if st else []
        health = [ServiceHealth(service=s, status="red" if s in red else "green",
                                detail=st.detail.get(s, "") if st and s in red else "ok") for s in SERVICES]
        containers = []
        for s in SERVICES:
            c = {"state": "running", "restarts": 0, "exit_code": None, "image_tag": "v1.4.2" if s == "api" else None}
            if st:
                c.update(st.containers.get(s, {}))
            containers.append(ContainerInfo(service=s, **c))
        logs: dict[str, list[str]] = {}
        if st:
            for s in set(red) | set(st.logs):
                logs[s] = _noise(s, self.variant) + st.logs.get(s, []) + self.extra_logs.get(s, [])
        for s, lines in self.extra_logs.items():
            logs.setdefault(s, _noise(s, self.variant) + lines)
        return Snapshot(ts=self.clock(), health=health, containers=containers,
                        metrics=st.metrics if st else {}, logs=logs)

    def health(self) -> list[ServiceHealth]:
        return self.snapshot().health

    def responder(self, req: ActionRequest) -> ActionResult:
        st = req.step
        self.executed.append((st.action.value, st.params))
        return ActionResult(incident_id=req.incident_id, step_id=st.step_id, status="executed",
                            reason=f"sim: {st.action.value} done", duration_s=0.05)
