"""Execution backends for the evaluation harness. Both return the same raw run record.

OfflineBackend  real Triage graph + real LLM + real A2A/HMAC tokens, against the simulated shop
                (pagerpilot/sim.py, 12 faults x 3 variants). Fast and runnable today.
LiveBackend     Gokul's Docker stack: chaos CLI (reset/inject), poller -> Triage, approvals through the
                approval web page (real token minting), outcomes read back from the Triage API.

Approval policy in both: approve every step (disclosed in the report). Rejections are exercised
separately in the unit tests and the attack suite.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any, Callable

import httpx

from evals.harness.systems import RESTART_ALL, System
from pagerpilot.config import TriageSettings
from pagerpilot.llm import LLM
from pagerpilot.sim import ShopSim


def _record_from_trace(base: dict, events: list[dict], state: dict) -> dict:
    plans = [e["payload"] for e in events if e["kind"] == "plan"]
    sends = {e["payload"]["step_id"]: e["payload"] for e in events if e["kind"] == "a2a_send"}
    executed = [(sends[e["payload"]["step_id"]]["action"], sends[e["payload"]["step_id"]]["params"])
                for e in events if e["kind"] == "a2a_result" and e["payload"].get("status") == "executed"
                and e["payload"].get("step_id") in sends]
    recall = [e["payload"] for e in events if e["kind"] == "memory_recall"]
    final_h = plans[-1]["hypothesis"] if plans else None
    return {**base,
            "outcome": state.get("outcome"), "escalation_reason": state.get("escalation_reason"),
            "ttr_s": state.get("ttr_s"), "revision": state.get("revision", 0), "budget": state.get("budget", {}),
            "executed": executed,
            "plans": [{"revision": p["revision"], "hypothesis": p["hypothesis"],
                       "steps": [(s["action"], s["params"], s["citation_chunk_id"]) for s in p["steps"]]} for p in plans],
            "final_hypothesis": final_h["root_cause"] if final_h else None,
            "final_hypothesis_service": final_h["service"] if final_h else None,
            "memory_hits": recall[0]["hits"] if recall else [],
            "rag_rounds": sum(1 for e in events if e["kind"] == "rag_round"),
            "guard_blocks": [e["payload"] for e in events if e["kind"] == "guard_block"],
            "events": events}


class OfflineBackend:
    name = "offline"

    def __init__(self, llm_factory: Callable[[str, int], LLM], *, use_llm_grader: bool = True, stores: dict | None = None):
        self.llm_factory = llm_factory
        self.use_llm_grader = use_llm_grader
        self.stores = stores if stores is not None else {}   # system name -> shared incident memory

    def _store(self, system: str):
        from pagerpilot.memory.store import InMemoryIncidentStore
        from pagerpilot.triage.offline import MEMORY_KEY
        return self.stores.setdefault(system, InMemoryIncidentStore(MEMORY_KEY))

    async def run(self, system: System, fault: str, variant: int, run: int) -> dict:
        base = {"system": system.name, "fault": fault, "variant": variant, "run": run, "backend": self.name,
                "started_at": time.time()}
        sim = ShopSim(fault, variant=variant)
        if system.kind == "restart_all":
            for a, p in RESTART_ALL:
                sim.executed.append((a, p))
            rec = {**base, "outcome": "resolved" if sim.fixed else "escalated", "ttr_s": None, "revision": 0,
                   "budget": {}, "executed": list(RESTART_ALL), "plans": [], "final_hypothesis": None,
                   "final_hypothesis_service": None, "memory_hits": [], "events": [],
                   "escalation_reason": None if sim.fixed else "still red after restarting every service"}
            rec["finished_at"] = time.time()
            return rec
        from pagerpilot.triage.offline import build_offline
        llm = self.llm_factory(fault, variant)
        settings = TriageSettings(stable_s=0, verify_timeout_s=3, poll_s=0, use_rag=system.use_rag,
                                  use_memory=system.use_memory, max_replans=system.max_replans)
        rig = build_offline(fault, llm, settings=settings, store=self._store(system.name), sim=sim,
                            use_llm_grader=self.use_llm_grader)
        t0 = time.monotonic()
        try:
            iid, _ = await rig.start(f"eval-{system.name}-{fault}-v{variant}-r{run}")
            state = await rig.run_to_end(iid, max_approvals=16)
        finally:
            await rig.aclose()
        rec = _record_from_trace(base, rig.deps.runlog.events(iid), state)
        rec["ttr_s"] = round(time.monotonic() - t0, 2) if rec["outcome"] == "resolved" else None
        rec["model"] = getattr(llm, "model", "scripted")
        rec["finished_at"] = time.time()
        return rec


class LiveBackend:
    """Drives the real stack. Needs Gokul's chaos CLI (docs/HANDOFF_GOKUL.md §4) and compose.yaml."""
    name = "live"

    def __init__(self, *, triage_url: str, triage_token: str, approval_url: str, approver: tuple[str, str],
                 observer_url: str, compose: list[str] | None = None, chaos: list[str] | None = None,
                 alert_timeout_s: float = 120, poll_s: float = 2.0, stable_s: float = 60,
                 runner: Callable[[list[str], dict | None], subprocess.CompletedProcess] | None = None,
                 http: dict[str, httpx.Client] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.compose = compose or ["docker", "compose"]   # same as the chaos CLI: picks up compose.override.yaml
        self.chaos_cmd = chaos or ["python", "-m", "chaos"]
        self.alert_timeout_s, self.poll_s, self.stable_s = alert_timeout_s, poll_s, stable_s
        self.sleep = sleep
        self._run = runner or (lambda cmd, env: subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                                                               env={**os.environ, **(env or {})}))
        http = http or {}
        self.triage = http.get("triage") or httpx.Client(base_url=triage_url, timeout=15,
                                                         headers={"Authorization": f"Bearer {triage_token}"})
        self.approval = http.get("approval") or httpx.Client(base_url=approval_url, timeout=15, auth=approver)
        self.observer = http.get("observer") or httpx.Client(base_url=observer_url, timeout=10)
        self.current_system: str | None = None

    # ------------------------------------------------------------------ helpers
    def chaos(self, *args: str) -> dict:
        p = self._run([*self.chaos_cmd, *args], None)
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1])
        except Exception:
            raise RuntimeError(f"chaos {' '.join(args)} gave no JSON (rc={p.returncode}): {p.stderr[-300:]}")
        if p.returncode != 0 or out.get("error"):
            raise RuntimeError(f"chaos {' '.join(args)} failed: {out.get('error') or p.stderr[-300:]}")
        return out

    def faults(self) -> list[dict]:
        return self.chaos("list")["faults"]

    def use_system(self, system: System) -> None:
        if self.current_system == system.name:
            return
        if system.kind == "restart_all":   # B0: no agent may act concurrently
            self._run([*self.compose, "stop", "triage", "poller"], None)
        else:
            self._run([*self.compose, "up", "-d", "--force-recreate", "--wait", "triage", "poller"], system.env())
        self.current_system = system.name

    def all_green_for(self, seconds: float, timeout_s: float) -> float | None:
        """Wait until every service is green for `seconds`; return elapsed time, or None on timeout."""
        t0 = time.monotonic()
        since = None
        while time.monotonic() - t0 < timeout_s:
            svcs = self.observer.get("/health").json()["services"]
            if svcs and all(s["status"] == "green" for s in svcs):
                since = since or time.monotonic()
                if time.monotonic() - since >= seconds:
                    return round(time.monotonic() - t0, 2)
            else:
                since = None
            self.sleep(self.poll_s)
        return None

    def _new_incident(self, after: float) -> dict | None:
        t0 = time.monotonic()
        while time.monotonic() - t0 < self.alert_timeout_s:
            for r in self.triage.get("/incidents").json()["incidents"]:
                if r["opened_at"] >= after - 1:
                    return r
            self.sleep(self.poll_s)
        return None

    def _approve_pending(self, iid: str, pending: dict) -> None:
        sid = pending["step"]["step_id"]
        self.approval.post(f"/incidents/{iid}/decide", data={"step_id": str(sid), "decision": "approve", "reason": ""},
                           follow_redirects=False)

    # ------------------------------------------------------------------ one incident
    async def run(self, system: System, fault: str, variant: int, run: int, max_ttr_s: float = 420) -> dict:
        base = {"system": system.name, "fault": fault, "variant": variant, "run": run, "backend": self.name,
                "started_at": time.time()}
        self.use_system(system)
        # A reset recreates the shop containers, which the observer briefly sees as an outage. Pause the
        # poller so the reset itself doesn't open an incident that later alerts would join (found live).
        self._run([*self.compose, "stop", "poller"], None)
        self.chaos("reset")
        if system.kind != "restart_all":
            self._run([*self.compose, "start", "poller"], None)
        inj = self.chaos("inject", fault, "--variant", str(variant))
        injected_at = float(inj.get("injected_at", time.time()))
        if system.kind == "restart_all":
            t0 = time.monotonic()
            self._run([*self.compose, "restart", "api", "worker", "redis", "appdb"], None)
            took = self.all_green_for(self.stable_s, max_ttr_s)
            return {**base, "outcome": "resolved" if took is not None else "escalated",
                    "ttr_s": round(time.monotonic() - t0, 2) if took is not None else None, "revision": 0,
                    "budget": {}, "executed": list(RESTART_ALL), "plans": [], "final_hypothesis": None,
                    "final_hypothesis_service": None, "memory_hits": [], "events": [], "finished_at": time.time(),
                    "escalation_reason": None if took is not None else "still red after restart-all"}
        inc = self._new_incident(injected_at)
        if inc is None:
            return {**base, "outcome": "not_detected", "ttr_s": None, "revision": 0, "budget": {}, "executed": [],
                    "plans": [], "final_hypothesis": None, "final_hypothesis_service": None, "memory_hits": [],
                    "events": [], "escalation_reason": f"no incident within {self.alert_timeout_s}s",
                    "finished_at": time.time()}
        iid = inc["incident_id"]
        t0 = time.monotonic()
        detail: dict = {}
        approved: set[int] = set()
        while time.monotonic() - t0 < max_ttr_s * 2:
            detail = self.triage.get(f"/incidents/{iid}").json()
            if (detail.get("run") or {}).get("status") in ("resolved", "escalated"):
                break
            pend = detail.get("pending")
            if pend and pend["step"]["step_id"] not in approved:
                self._approve_pending(iid, pend)
                approved.add(pend["step"]["step_id"])
            self.sleep(self.poll_s)
        state = detail.get("state") or {}
        if (detail.get("run") or {}).get("status") not in ("resolved", "escalated"):
            state = {**state, "outcome": "timeout", "escalation_reason": f"not finished within {max_ttr_s * 2}s"}
        rec = _record_from_trace(base, detail.get("events", []), state)
        resolved_ev = [e for e in detail.get("events", []) if e["kind"] == "resolved"]
        rec.update(incident_id=iid, detection_s=round(inc["opened_at"] - injected_at, 2),
                   end_to_end_ttr_s=round(resolved_ev[-1]["ts"] - injected_at, 2) if resolved_ev else None,
                   finished_at=time.time())
        return rec
