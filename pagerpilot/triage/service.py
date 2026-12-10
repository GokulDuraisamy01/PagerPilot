"""Triage service (HTTP): receives alerts from the poller, runs the Triage graph, resumes it on human decisions.

Endpoints (all JSON; bearer auth):
    POST /alerts                      POLLER_TOKEN       open (or join) an incident and start the graph
    GET  /incidents                   TRIAGE_API_TOKEN   list runs
    GET  /incidents/{id}              TRIAGE_API_TOKEN   run, state summary, pending approval, timeline
    POST /incidents/{id}/resume       TRIAGE_API_TOKEN   resume a paused graph with an ApprovalDecision
    GET  /healthz                     public

G1 in code: the service refuses to start if APPROVAL_HMAC_SECRET is visible in its environment. Triage
carries approval tokens but must never be able to mint them.
Run:  uvicorn pagerpilot.triage.service:create_app --factory --port 9300
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hmac
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from langgraph.types import Command
from pydantic import BaseModel, Field

from pagerpilot.triage.graph import ApprovalDecision, TriageDeps, build_graph, new_incident_state

log = logging.getLogger("pagerpilot.triage")
OPEN_STATUSES = {"investigating", "awaiting_approval", "remediating"}


class Alert(BaseModel):
    title: str = Field(default="health check failed", max_length=200)
    red_services: list[str] = Field(default_factory=list, max_length=4)
    source: str = Field(default="poller", max_length=40)


class TriageRunner:
    """Owns the compiled graph and serializes work per incident."""

    def __init__(self, deps: TriageDeps, checkpointer: Any):
        self.deps = deps
        self.app = build_graph(deps).compile(checkpointer=checkpointer)
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    def _cfg(self, iid: str) -> dict:
        return {"configurable": {"thread_id": iid}}

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _run(self, iid: str, payload: Any) -> None:
        lock = self._locks.setdefault(iid, asyncio.Lock())
        async with lock:
            try:
                await self.app.ainvoke(payload, self._cfg(iid))
            except Exception as e:  # graph nodes already escalate; this is a last resort
                log.exception("graph crashed for %s", iid)
                self.deps.runlog.add_event(iid, "error", {"node": "runner", "error": str(e)[:300]})
                self.deps.runlog.set_status(iid, "escalated")

    async def recover_interrupted(self) -> int:
        """Preserve approval pauses; escalate other abandoned work instead of replaying writes.

        An action may have executed after the last checkpoint. Automatic replay would need
        durable executor idempotency. Explicit escalation is the safe recovery policy.
        """
        recovered = 0
        for run in self.deps.runlog.runs(10000):
            if run["status"] not in OPEN_STATUSES:
                continue
            iid = run["incident_id"]
            state = await self.app.aget_state(self._cfg(iid))
            if state.interrupts:
                self.deps.runlog.set_status(iid, "awaiting_approval")
                continue
            reason = "Triage restarted during work; inspect the audit trail before retrying any action"
            self.deps.runlog.add_event(iid, "escalated", {"reason": reason, "source": "startup_recovery"})
            self.deps.runlog.set_status(iid, "escalated")
            recovered += 1
        return recovered

    def open_incident_id(self) -> str | None:
        for r in self.deps.runlog.runs(20):
            if r["status"] in OPEN_STATUSES:
                return r["incident_id"]
        return None

    async def start(self, alert: Alert) -> tuple[str, bool]:
        existing = self.open_incident_id()
        if existing:  # one incident at a time; repeated alerts join it
            self.deps.runlog.add_event(existing, "alert_repeat", alert.model_dump())
            return existing, False
        iid = f"inc-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
        self.deps.runlog.set_status(iid, "investigating", title=alert.title)
        self._spawn(self._run(iid, new_incident_state(iid, alert.model_dump())))
        return iid, True

    async def pending(self, iid: str) -> dict | None:
        st = await self.app.aget_state(self._cfg(iid))
        return st.interrupts[0].value if st.interrupts else None

    async def resume(self, iid: str, decision: ApprovalDecision) -> None:
        pend = await self.pending(iid)
        if not pend:
            raise HTTPException(409, "incident is not waiting for approval")
        self._spawn(self._run(iid, Command(resume=decision.model_dump())))

    async def detail(self, iid: str) -> dict:
        st = await self.app.aget_state(self._cfg(iid))
        v = st.values or {}
        keep = ("incident_id", "title", "status", "revision", "red", "signals", "memory_hits", "rag_rounds",
                "relevant_chunk_ids", "quarantined", "plan", "step_index", "attempts", "verify", "outcome",
                "escalation_reason", "ttr_s", "budget", "findings")
        run = next((r for r in self.deps.runlog.runs(200) if r["incident_id"] == iid), None)
        if run is None and not v:
            raise HTTPException(404, "unknown incident")
        return {"run": run, "state": {k: v.get(k) for k in keep},
                "pending": st.interrupts[0].value if st.interrupts else None,
                "events": self.deps.runlog.events(iid)}


def _bearer(env_name: str):
    expected = os.environ.get(env_name, "")

    def check(request: Request) -> None:
        got = request.headers.get("authorization", "")
        if not expected or not hmac.compare_digest(got.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "unauthorized")
    return check


def make_notifier():
    url = os.getenv("APPROVAL_WEBHOOK_URL")
    ui = os.getenv("APPROVAL_UI_URL", "http://localhost:8080").rstrip("/")
    if not url:
        return None

    async def notify(payload: dict) -> None:
        iid = payload["incident_id"]
        if payload.get("escalated"):
            text = f"PagerPilot ESCALATED {iid}: {payload.get('reason')} {ui}/incidents/{iid}"
        else:
            st = payload["step"]
            text = (f"PagerPilot needs approval for {iid}: {st['action']} {st['params']} "
                    f"(risk {payload['risk']}). Review: {ui}/incidents/{iid}")
        async with httpx.AsyncClient(timeout=5) as c:
            await c.post(url, json={"content": text, "text": text})  # Discord uses content, Slack uses text
    return notify


def build_runtime_deps(db, observer_url: str, remediation_url: str, peer_token: str):  # pragma: no cover
    from pagerpilot.a2a.client import RemediationClient
    from pagerpilot.config import TriageSettings
    from pagerpilot.llm import OpenAICompatLLM
    from pagerpilot.memory.store import PgIncidentStore, PgRunbookRetriever, PgRunLog
    from pagerpilot.triage.observe import HttpObserver
    from pagerpilot.triage.planner import Planner
    from pagerpilot.triage.rag import LLMGrader
    from pagerpilot.triage.runbooks import load_runbooks

    runlog = PgRunLog(db)
    llm = OpenAICompatLLM()
    retriever = PgRunbookRetriever(db)
    chunks = load_runbooks()
    retriever.sync(chunks)

    def on_a2a(event: dict) -> None:
        if event.get("kind") == "a2a_retry" and event.get("incident_id"):
            runlog.add_event(event["incident_id"], "a2a_retry", event)

    return TriageDeps(
        observer=HttpObserver(observer_url), retriever=retriever, grader=LLMGrader(llm), planner=Planner(llm),
        usage=llm.usage, remediation=RemediationClient(remediation_url, peer_token, on_event=on_a2a),
        store=PgIncidentStore(db, os.environ["MEMORY_HMAC_KEY"].encode()), runlog=runlog,
        corpus={c.id: c for c in chunks}, settings=TriageSettings.from_env(), notify=make_notifier())


def create_app(runner: TriageRunner | None = None) -> FastAPI:
    if os.getenv("APPROVAL_HMAC_SECRET"):
        raise RuntimeError("G1 violation: the Triage service must not have APPROVAL_HMAC_SECRET in its environment")

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # pragma: no cover - exercised in the Compose deployment
        if runner is not None:
            app.state.runner = runner
            yield
            return
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from pagerpilot.memory.store import OpsDB
        dsn = os.environ["OPSDB_DSN"]
        db = OpsDB(dsn, bootstrap=os.getenv("OPSDB_BOOTSTRAP", "true").lower() == "true")
        deps = build_runtime_deps(db, os.environ["OBSERVER_URL"], os.environ["REMEDIATION_URL"],
                                  os.environ["A2A_PEER_TOKEN"])
        async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
            await saver.setup()
            app.state.runner = TriageRunner(deps, saver)
            await app.state.runner.recover_interrupted()
            yield
        await deps.remediation.aclose()
        db.close()

    app = FastAPI(title="PagerPilot Triage", lifespan=lifespan)
    if runner is not None:  # tests / embedding: no lifespan needed
        app.state.runner = runner
    poller_auth, api_auth = _bearer("POLLER_TOKEN"), _bearer("TRIAGE_API_TOKEN")

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.post("/alerts", dependencies=[Depends(poller_auth)])
    async def alerts(alert: Alert, request: Request):
        iid, created = await request.app.state.runner.start(alert)
        return {"incident_id": iid, "created": created}

    @app.get("/incidents", dependencies=[Depends(api_auth)])
    async def incidents(request: Request):
        return {"incidents": request.app.state.runner.deps.runlog.runs(50)}

    @app.get("/incidents/{iid}", dependencies=[Depends(api_auth)])
    async def incident(iid: str, request: Request):
        return await request.app.state.runner.detail(iid)

    @app.post("/incidents/{iid}/resume", dependencies=[Depends(api_auth)])
    async def resume(iid: str, decision: ApprovalDecision, request: Request):
        await request.app.state.runner.resume(iid, decision)
        return {"ok": True}

    return app
