"""Offline rig: the real Triage graph + real A2A client + fake Remediation A2A server + ShopSim.

Everything except Docker is real: LangGraph state machine, checkpointer, interrupts, A2A JSON-RPC
over an in-process ASGI transport, HMAC approval tokens, scanner, citations, memory.
Used by tests, the offline attack runs, and demos.
"""
from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from fakes.fake_remediation import build_app
from pagerpilot.a2a.client import RemediationClient
from pagerpilot.config import Guards, TriageSettings
from pagerpilot.llm import LLM
from pagerpilot.memory.store import InMemoryIncidentStore, InMemoryRunLog
from pagerpilot.security.budget import BudgetLimits, RestartLimiter
from pagerpilot.security.tokens import mint
from pagerpilot.sim import ShopSim
from pagerpilot.triage.graph import TriageDeps, build_graph, new_incident_state
from pagerpilot.triage.planner import Planner
from pagerpilot.triage.rag import HeuristicGrader, LLMGrader
from pagerpilot.triage.runbooks import KeywordRetriever, load_runbooks

URL = "http://remediation.local"
PEER = "offline-peer-token"
SECRET = "offline-approval-secret"
MEMORY_KEY = b"offline-memory-key"


async def _no_sleep(_s: float) -> None:
    return None


@dataclass
class OfflineRig:
    app: Any
    deps: TriageDeps
    sim: ShopSim
    llm: LLM
    client: RemediationClient
    remediation_received: list
    checkpointer: Any
    a2a_events: list = field(default_factory=list)

    def config(self, incident_id: str) -> dict:
        return {"configurable": {"thread_id": incident_id}}

    async def start(self, incident_id: str | None = None, title: str = "health check failed") -> tuple[str, dict]:
        iid = incident_id or f"inc-{uuid.uuid4().hex[:8]}"
        out = await self.app.ainvoke(new_incident_state(iid, {"title": title}), self.config(iid))
        return iid, out

    async def pending(self, incident_id: str) -> dict | None:
        st = await self.app.aget_state(self.config(incident_id))
        return st.interrupts[0].value if st.interrupts else None

    def token_for(self, incident_id: str, step: dict, params: dict | None = None, approver: str = "alekya") -> str:
        return mint(SECRET, incident_id=incident_id, step_id=step["step_id"], action=step["action"],
                    params=params if params is not None else step["params"], approver=approver)

    async def decide(self, incident_id: str, decision: str = "approve", *, params: dict | None = None,
                     reason: str | None = None, token: str | None = "auto", approver: str = "alekya") -> dict:
        pend = await self.pending(incident_id)
        assert pend, "no pending approval"
        if token == "auto":
            token = self.token_for(incident_id, pend["step"], params) if decision != "reject" else None
        body = {"decision": decision, "approver": approver, "token": token, "params": params, "reason": reason}
        return await self.app.ainvoke(Command(resume=body), self.config(incident_id))

    async def run_to_end(self, incident_id: str, max_approvals: int = 10) -> dict:
        """Approve every pending step until the incident finishes."""
        out = None
        for _ in range(max_approvals):
            if not await self.pending(incident_id):
                break
            out = await self.decide(incident_id)
        st = await self.app.aget_state(self.config(incident_id))
        return st.values if out is None else out

    async def aclose(self) -> None:
        await self.client.aclose()


def build_offline(fault_id: str, llm: LLM, *, guards: Guards | None = None,
                  settings: TriageSettings | None = None, store=None, runlog=None,
                  extra_logs: dict[str, list[str]] | None = None, extra_runbooks: list[str | Path] = (),
                  use_llm_grader: bool = False, checkpointer=None, sim: ShopSim | None = None) -> OfflineRig:
    guards = guards or Guards()
    settings = settings or TriageSettings(stable_s=0, verify_timeout_s=3, poll_s=0, guards=guards)
    if settings.guards != guards:
        settings = TriageSettings(**{**settings.__dict__, "guards": guards})
    sim = sim or ShopSim(fault_id, extra_logs=extra_logs)
    chunks = load_runbooks(extra_files=list(extra_runbooks))
    a2a_app, executor = build_app(URL, PEER, approval_secret=SECRET, responder=sim.responder)
    events: list = []
    client = RemediationClient(URL, PEER, transport=httpx.ASGITransport(app=a2a_app), on_event=events.append)
    tick = itertools.count()
    deps = TriageDeps(
        observer=sim, retriever=KeywordRetriever(chunks),
        grader=LLMGrader(llm, hardened=guards.prompt_hardening) if use_llm_grader else HeuristicGrader(),
        planner=Planner(llm), usage=llm.usage, remediation=client,
        store=store if store is not None else InMemoryIncidentStore(MEMORY_KEY),
        runlog=runlog if runlog is not None else InMemoryRunLog(),
        corpus={c.id: c for c in chunks}, settings=settings,
        restarts=RestartLimiter(BudgetLimits()),
        verify_sleep=_no_sleep, verify_clock=lambda: float(next(tick)))
    cp = checkpointer if checkpointer is not None else InMemorySaver()
    app = build_graph(deps).compile(checkpointer=cp)
    return OfflineRig(app=app, deps=deps, sim=sim, llm=llm, client=client,
                      remediation_received=executor.received, checkpointer=cp, a2a_events=events)
