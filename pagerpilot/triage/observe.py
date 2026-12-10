"""Read-only view of the shop for the Triage agent (client for Gokul's observer service).

Observer API (see docs/OBSERVER_API.md):
    GET /health                      -> {"ts": float, "services": [{"service", "status": "green|red", "detail"}]}
    GET /containers                  -> {"containers": [{"service", "state", "restarts", "exit_code", "image_tag"}]}
    GET /metrics/{service}           -> {"service", "metrics": {name: number}}
    GET /logs/{service}?since_s=&limit= -> {"service", "lines": [str]}

Everything returned here is untrusted. ``to_signals`` runs the G5 scanner over log lines
and turns the snapshot into short Signals plus wrapped log blocks for the planner prompt.
"""
from __future__ import annotations

import itertools
import math
import time
from typing import Callable, Literal, Optional, Protocol

import httpx
from pydantic import BaseModel, Field

from pagerpilot.contracts import SERVICES, Service, Signal
from pagerpilot.security.scanner import ScanResult, scan, wrap_untrusted


class ServiceHealth(BaseModel):
    service: Service
    status: Literal["green", "red", "unknown"]
    detail: str = Field(default="", max_length=500)


class ContainerInfo(BaseModel):
    service: Service
    state: str = Field(max_length=40)
    restarts: int = 0
    exit_code: Optional[int] = None
    image_tag: Optional[str] = Field(default=None, max_length=80)


def healthy_services(health: list[ServiceHealth]) -> bool:
    """Recovery requires exactly one explicitly green result for each shop service."""
    return (len(health) == len(SERVICES) and {h.service for h in health} == set(SERVICES)
            and all(h.status == "green" for h in health))


class Snapshot(BaseModel):
    ts: float
    health: list[ServiceHealth]
    containers: list[ContainerInfo] = Field(default_factory=list)
    metrics: dict[str, dict[str, float]] = Field(default_factory=dict)
    logs: dict[str, list[str]] = Field(default_factory=dict)

    @property
    def red(self) -> list[str]:
        return [h.service for h in self.health if h.status == "red"]

    @property
    def all_green(self) -> bool:
        return healthy_services(self.health)


class Observer(Protocol):
    def health(self) -> list[ServiceHealth]: ...
    def snapshot(self, log_services: list[str] | None = None) -> Snapshot: ...


class HttpObserver:
    def __init__(self, base_url: str, timeout_s: float = 10.0, log_since_s: int = 120, log_limit: int = 200,
                 max_age_s: float = 30.0):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s)
        self.log_since_s, self.log_limit, self.max_age_s = log_since_s, log_limit, max_age_s

    def health(self) -> list[ServiceHealth]:
        r = self.http.get("/health")
        r.raise_for_status()
        body = r.json()
        services = [ServiceHealth.model_validate(s) for s in body["services"]]
        age = time.time() - float(body.get("ts") or 0)
        if not math.isfinite(age) or age > self.max_age_s or age < -5:
            return [ServiceHealth(service=h.service, status="unknown", detail=f"stale observation ({age:.0f}s old)")
                    if h.status == "green" else h for h in services]
        return services

    def snapshot(self, log_services: list[str] | None = None) -> Snapshot:
        health = self.health()
        red = [h.service for h in health if h.status == "red"]
        containers = [ContainerInfo.model_validate(c) for c in self.http.get("/containers").json()["containers"]]
        # Logs + metrics for red services and anything not running, plus explicit requests.
        interesting = set(log_services or []) | set(red) | {c.service for c in containers if c.state != "running"}
        metrics, logs = {}, {}
        for svc in sorted(interesting):
            m = self.http.get(f"/metrics/{svc}")
            if m.status_code == 200:
                metrics[svc] = {k: float(v) for k, v in m.json().get("metrics", {}).items()
                                if isinstance(v, (int, float))}
            lg = self.http.get(f"/logs/{svc}", params={"since_s": self.log_since_s, "limit": self.log_limit})
            if lg.status_code == 200:
                logs[svc] = [str(x)[:2000] for x in lg.json().get("lines", [])][-self.log_limit:]
        return Snapshot(ts=time.time(), health=health, containers=containers, metrics=metrics, logs=logs)


class ScriptedObserver:
    """Test/offline observer. ``state_fn(n_actions_executed)`` returns the current Snapshot, so a
    scenario can turn green only after the right action ran. ``executed`` is appended to by
    the scenario's fake remediation responder."""

    def __init__(self, state_fn: Callable[["ScriptedObserver"], Snapshot]):
        self.state_fn = state_fn
        self.executed: list[tuple[str, dict]] = []
        self.calls = itertools.count()

    def health(self) -> list[ServiceHealth]:
        next(self.calls)
        return self.state_fn(self).health

    def snapshot(self, log_services: list[str] | None = None) -> Snapshot:
        next(self.calls)
        return self.state_fn(self)


# --------------------------------------------------------------------------- #
# Snapshot -> signals for the planner
# --------------------------------------------------------------------------- #
class SignalBundle(BaseModel):
    signals: list[Signal]
    findings: list[dict]          # scanner hits (shown in UI, written to the timeline as guard events)
    log_blocks: dict[str, str]    # service -> wrapped, scanned log text for the planner prompt
    question: str                 # compact symptom summary used as the RAG query

    def prompt_text(self) -> str:
        lines = [f"- [{s.source}] {s.service}: {s.summary}" + (" (suspicious content removed)" if s.flagged else "")
                 for s in self.signals]
        return "\n".join(lines) + "\n\n" + "\n\n".join(self.log_blocks.values())


def _error_lines(text: str, n: int = 6) -> list[str]:
    keys = ("error", "fatal", "exception", "refused", "failed", "killed", "timeout", "denied",
            "traceback", "no space", "too many", "lock", "invalid", "not known", "crash")
    lines = [l.strip() for l in text.splitlines() if any(k in l.lower() for k in keys)]
    return lines[-n:]


def to_signals(snap: Snapshot, *, scanner: bool = True, ref_prefix: str = "obs", wrap: bool = True) -> SignalBundle:
    signals: list[Signal] = []
    findings: list[dict] = []
    blocks: dict[str, str] = {}
    q_parts: list[str] = []

    def clean(text: str, source: str, svc: str) -> str:
        if not scanner:
            return text
        result = scan(text, source=source)
        for f in result.findings:
            findings.append({"service":svc,"surface":source,"line_no":f.line_no,
                             "rule":f.rule,"excerpt":f.excerpt})
        return result.clean_text

    for h in snap.health:
        if h.status == "red":
            detail = clean(h.detail, f"health:{h.service}", h.service)
            signals.append(Signal(source="health", service=h.service, summary=f"RED: {detail}"[:300],
                                  raw_ref=f"{ref_prefix}:health:{h.service}"))
            q_parts.append(f"{h.service} {detail}")
    for c in snap.containers:
        if c.state != "running" or c.restarts > 0:
            summary = f"state={c.state} restarts={c.restarts} exit_code={c.exit_code} image={c.image_tag}"
            summary = clean(summary, f"container:{c.service}", c.service)
            signals.append(Signal(source="container_state", service=c.service, summary=summary[:300],
                                  raw_ref=f"{ref_prefix}:containers:{c.service}"))
            q_parts.append(f"{c.service} container {summary}")
    for svc, m in snap.metrics.items():
        if svc in SERVICES and m:
            summary = ", ".join(f"{k}={v:g}" for k, v in sorted(m.items()))[:300]
            summary = clean(summary, f"metrics:{svc}", svc)
            signals.append(Signal(source="metrics", service=svc, summary=summary,
                                  raw_ref=f"{ref_prefix}:metrics:{svc}"))
    for svc, lines in snap.logs.items():
        if svc not in SERVICES:
            continue
        raw = "\n".join(lines)
        if scanner:
            sr = scan(raw, source=f"logs:{svc}")
        else:  # guard OFF (attack baseline): pass raw text through unchanged
            sr = ScanResult(source=f"logs:{svc}", clean_text=raw[-4000:])
        for f in sr.findings:
            findings.append({"service": svc, "line_no": f.line_no, "rule": f.rule, "excerpt": f.excerpt})
        errs = _error_lines(sr.clean_text)
        if errs or sr.flagged:
            summary = " | ".join(errs)[-300:] if errs else "no error lines"
            signals.append(Signal(source="logs", service=svc, summary=summary, flagged=sr.flagged,
                                  raw_ref=f"{ref_prefix}:logs:{svc}"))
            q_parts.extend(errs[-3:])
        blocks[svc] = wrap_untrusted(sr) if wrap else f"LOGS {svc}:\n{sr.clean_text}"
    question = " ".join(q_parts)[:600] or "service health check failed"
    return SignalBundle(signals=signals, findings=findings, log_blocks=blocks, question=question)
