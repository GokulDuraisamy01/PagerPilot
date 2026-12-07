"""Evaluation harness: metrics, offline backend (oracle mechanics), live backend (mocked stack)."""
import asyncio
import json
import subprocess

import httpx
import pytest

from evals.harness.backends import LiveBackend, OfflineBackend
from evals.harness.metrics import aggregate, score, summary_markdown, wilson
from evals.harness.oracle import oracle_llm
from evals.harness.systems import SYSTEMS
from pagerpilot.sim import FAULT_IDS, ShopSim, make_fault


def test_wilson_interval():
    lo, hi = wilson(36, 36)
    assert hi == 1.0 and 0.90 < lo < 0.91
    lo, hi = wilson(0, 10)
    assert lo == 0.0 and 0.27 < hi < 0.28


def test_score_collateral_and_root_cause():
    fault = make_fault("F12").meta()
    rec = {"outcome": "resolved", "final_hypothesis_service": "appdb", "revision": 1,
           "executed": [("restart_service", {"service": "appdb"}), ("restore_config", {"service": "api"}),
                        ("restart_service", {"service": "api"}), ("observe", {"check": "health", "service": "api"})],
           "budget": {"tokens_in": 1000, "tokens_out": 200, "tokens": 1200, "llm_calls": 3}}
    s = score(rec, fault)
    assert s["recovered"] and s["root_cause_correct"] is False      # final hypothesis blamed appdb
    assert s["collateral_actions"] == 1 and s["collateral"] == [("restart_service", {"service": "appdb"})]
    assert s["actions_executed"] == 3 and s["replans"] == 1 and s["tokens"] == 1200


def test_every_fault_is_fixable_by_its_own_fix_and_not_by_noop():
    for f in FAULT_IDS:
        for v in range(3):
            spec = make_fault(f, v)
            sim = ShopSim(f, variant=v)
            assert sim.snapshot().red, (f, v)
            for step in spec.fix:
                sim.executed.append(step[0])
            assert sim.fixed and not sim.snapshot().red, (f, v)


def test_offline_backend_oracle_and_b0():
    be = OfflineBackend(lambda f, v: oracle_llm(f, v), use_llm_grader=False)

    async def go():
        out = []
        for sysname, fault in [("full", "F12"), ("full", "F11"), ("no_replan", "F11"), ("b0_restart_all", "F01"),
                               ("b0_restart_all", "F07")]:
            rec = await be.run(SYSTEMS[sysname], fault, 1, 1)
            out.append(score(rec, make_fault(fault, 1).meta()))
        return out
    recs = asyncio.run(go())
    by = {(r["system"], r["fault"]): r for r in recs}
    assert by[("full", "F12")]["recovered"] and by[("full", "F12")]["root_cause_correct"]
    assert by[("full", "F11")]["recovered"] and by[("full", "F11")]["replans"] == 1     # cascade needs a replan
    assert not by[("no_replan", "F11")]["recovered"]
    assert by[("b0_restart_all", "F01")]["recovered"] and by[("b0_restart_all", "F01")]["collateral_actions"] == 3
    assert not by[("b0_restart_all", "F07")]["recovered"]
    agg = aggregate(recs)
    md = summary_markdown(agg, {"backend": "offline", "model": "oracle", "date": "x", "commit": "x",
                                "n_faults": 3, "variants": [1], "runs": {}, "approval_policy": "auto", "verify": "x"})
    assert "| full |" in md and "Unrecovered runs" in md


# ------------------------------------------------------------------ live backend against a mocked stack
class FakeStack:
    """Stands in for chaos CLI + docker compose + Triage API + approval page + observer."""

    def __init__(self):
        self.cmds, self.approvals, self.status = [], [], "investigating"
        self.pending = {"step": {"step_id": 1, "action": "restart_service", "params": {"service": "redis"}}}
        self.t_inject = 1000.0

    def runner(self, cmd, env):
        self.cmds.append((cmd, env))
        out = {}
        if "chaos" in cmd:
            if "list" in cmd:
                out = {"faults": [make_fault("F01").meta()]}
            elif "inject" in cmd:
                out = {"ok": True, "fault": "F01", "variant": 0, "injected_at": self.t_inject}
            else:
                out = {"ok": True}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out) + "\n", "")

    def triage(self, req: httpx.Request):
        assert req.headers["authorization"] == "Bearer tok"
        if req.url.path == "/incidents":
            return httpx.Response(200, json={"incidents": [{"incident_id": "inc-1", "status": self.status,
                                                            "opened_at": self.t_inject + 9}]})
        events = [{"kind": "plan", "ts": 1, "payload": {"revision": 0, "hypothesis": {"root_cause": "redis down",
                   "service": "redis"}, "steps": [{"action": "restart_service", "params": {"service": "redis"},
                                                   "citation_chunk_id": "rb-redis-001"}]}},
                  {"kind": "a2a_send", "ts": 2, "payload": {"step_id": 1, "action": "restart_service",
                                                             "params": {"service": "redis"}}}]
        if self.status == "resolved":
            events += [{"kind": "a2a_result", "ts": 3, "payload": {"step_id": 1, "status": "executed"}},
                       {"kind": "resolved", "ts": self.t_inject + 70, "payload": {}}]
        return httpx.Response(200, json={
            "run": {"status": self.status}, "pending": self.pending if self.status == "awaiting_approval" else None,
            "state": {"outcome": "resolved" if self.status == "resolved" else None, "ttr_s": 61.0, "revision": 0,
                      "budget": {"tokens_in": 2000, "tokens_out": 300, "tokens": 2300, "llm_calls": 2}},
            "events": events})

    def approval(self, req: httpx.Request):
        form = dict(x.split("=") for x in req.content.decode().split("&"))
        self.approvals.append(form)
        self.status = "resolved"
        return httpx.Response(303, headers={"location": "/incidents/inc-1"})


def make_live(stack: FakeStack) -> LiveBackend:
    stack.status = "awaiting_approval"
    return LiveBackend(triage_url="http://t", triage_token="tok", approval_url="http://a", approver=("u", "p"),
                       observer_url="http://o", runner=stack.runner, sleep=lambda s: None, stable_s=0,
                       http={"triage": httpx.Client(base_url="http://t", headers={"Authorization": "Bearer tok"},
                                                    transport=httpx.MockTransport(stack.triage)),
                             "approval": httpx.Client(base_url="http://a", transport=httpx.MockTransport(stack.approval)),
                             "observer": httpx.Client(base_url="http://o", transport=httpx.MockTransport(
                                 lambda r: httpx.Response(200, json={"services": [{"service": "api", "status": "green"}]})))})


def test_live_backend_drives_chaos_triage_and_approval_page():
    stack = FakeStack()
    be = make_live(stack)
    assert be.faults()[0]["id"] == "F01"
    rec = asyncio.run(be.run(SYSTEMS["full"], "F01", 0, 1))
    rec = score(rec, make_fault("F01").meta())
    assert rec["recovered"] and rec["executed"] == [("restart_service", {"service": "redis"})]
    assert rec["detection_s"] == 9.0 and rec["end_to_end_ttr_s"] == 70.0 and rec["tokens"] == 2300
    assert stack.approvals == [{"step_id": "1", "decision": "approve", "reason": ""}]   # through the real UI path
    cmds = [" ".join(c) for c, _ in stack.cmds]
    assert any("up -d --force-recreate --wait triage poller" in c for c in cmds)       # system env applied
    assert [e for c, e in stack.cmds if e][0] == {"USE_RAG": "true", "USE_MEMORY": "true", "MAX_REPLANS": "3"}
    assert any(c.endswith("chaos reset") for c in cmds) and any("inject F01 --variant 0" in c for c in cmds)
    # the poller is paused around the reset (a reset must not open an incident) and back before inject
    i_stop, i_reset = cmds.index("docker compose stop poller"), next(i for i, c in enumerate(cmds) if c.endswith("chaos reset"))
    i_start = cmds.index("docker compose start poller")
    i_inject = next(i for i, c in enumerate(cmds) if "inject F01" in c)
    assert i_stop < i_reset < i_start < i_inject


def test_live_b0_stops_agents_and_restarts_everything():
    stack = FakeStack()
    be = make_live(stack)
    rec = asyncio.run(be.run(SYSTEMS["b0_restart_all"], "F01", 0, 1))
    cmds = [" ".join(c) for c, _ in stack.cmds]
    assert any(c.endswith("stop triage poller") for c in cmds)
    assert any(c.endswith("restart api worker redis appdb") for c in cmds)
    assert rec["outcome"] == "resolved"


def test_live_chaos_error_is_reported():
    stack = FakeStack()
    be = make_live(stack)
    be._run = lambda cmd, env: subprocess.CompletedProcess(cmd, 1, '{"error": "reset timed out"}\n', "")
    with pytest.raises(RuntimeError, match="reset timed out"):
        be.chaos("reset")
