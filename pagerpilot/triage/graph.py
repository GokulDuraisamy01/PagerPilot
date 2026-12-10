"""Triage agent: LangGraph state machine (F2 RAG, F3 plan/verify/replan, F4 HITL, F5 memory).

    open -> gather -> recall -> retrieve -> plan -> policy -> [request_approval -> await_approval] -> dispatch
         -> verify -> resolve
                   +-> next step -> policy
                   +-> replan -> gather (new evidence) -> retrieve -> plan ...
    any node may route to escalate (budget exhausted, no valid plan, errors)

All state is JSON-serializable so the Postgres checkpointer can persist it; a paused approval
(interrupt) survives a full restart of the Triage process. Side effects that must not repeat on
resume happen in ``request_approval``; ``await_approval`` only calls interrupt() and processes
the human's decision.
"""
from __future__ import annotations

import asyncio
import time
import traceback
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Literal, Optional, TypedDict

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

from pagerpilot.config import TriageSettings
from pagerpilot.contracts import SERVICES, ActionRequest, ActionResult, Incident, PlanStep, RemediationPlan
from pagerpilot.llm import Usage
from pagerpilot.memory.store import IncidentStore, MemoryPolicyError, RunLog
from pagerpilot.security.budget import BudgetLimits, IncidentBudget, RestartLimiter
from pagerpilot.triage.citations import verify_step
from pagerpilot.triage.observe import Observer, to_signals
from pagerpilot.triage.planner import Planner, build_prompt
from pagerpilot.triage.rag import Grader, rag_loop
from pagerpilot.triage.runbooks import Retriever, RunbookChunk
from pagerpilot.triage.verify import wait_until_stable

BLAST_RADIUS = {
    "restart_service": "The service is unavailable for roughly 5-20 s while it restarts.",
    "rollback_release": "The api switches to an older image; features added since then disappear.",
    "restore_config": "Any manual config edits since the golden copy are discarded.",
    "terminate_backends": "Matching database sessions are killed; their uncommitted work is lost.",
    "move_to_dead_letter": "One job leaves the queue and will not be processed until a human replays it.",
    "clear_tmp": "Staged uploads in /tmp/shop are deleted.",
    "set_chaos_flag": "Turns a fault-injection flag off.",
    "scale_worker": "Adds or removes worker containers; uses more database connections.",
    "observe": "Read-only.",
}


class TriageState(TypedDict, total=False):
    incident_id: str
    title: str
    alert: dict
    opened_at: float
    status: str
    route: str
    revision: int
    # evidence
    signals: list[dict]
    findings: list[dict]
    signals_text: str
    question: str
    red: list[str]
    initial_signals: list[dict]
    initial_question: str
    memory_hits: list[dict]
    rag_rounds: list[dict]
    usable_chunk_ids: list[str]
    relevant_chunk_ids: list[str]
    quarantined: dict
    # plan + execution
    plan: Optional[dict]
    step_index: int
    pending_approval: Optional[dict]
    approval_token: Optional[str]
    attempts: list[dict]
    executed_steps: list[dict]
    human_feedback: list[str]
    budget: dict
    verify: Optional[dict]
    outcome: Optional[str]
    escalation_reason: Optional[str]
    ttr_s: Optional[float]


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "edit", "reject"]
    approver: str = Field(min_length=1, max_length=80)
    token: Optional[str] = Field(default=None, max_length=2048)
    params: Optional[dict] = None
    reason: Optional[str] = Field(default=None, max_length=500)


@dataclass
class TriageDeps:
    observer: Observer
    retriever: Retriever
    grader: Grader
    planner: Planner
    usage: Usage                        # shared LLM usage counter (token budget + cost metrics)
    remediation: Any                    # RemediationClient-like: async send_step(ActionRequest) -> ActionResult
    store: IncidentStore
    runlog: RunLog
    corpus: dict[str, RunbookChunk]
    settings: TriageSettings = field(default_factory=TriageSettings)
    restarts: RestartLimiter | None = None
    notify: Callable[[dict], Any] | None = None
    clock: Callable[[], float] = time.time
    verify_sleep: Callable[[float], Any] = asyncio.sleep
    verify_clock: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        if self.restarts is None:
            self.restarts = RestartLimiter(BudgetLimits())


def _current_step(state: TriageState) -> PlanStep:
    return PlanStep.model_validate(state["plan"]["steps"][state["step_index"]])


def build_graph(deps: TriageDeps):
    s = deps.settings
    g = s.guards

    def ev(state_or_id, kind: str, **payload) -> None:
        iid = state_or_id if isinstance(state_or_id, str) else state_or_id["incident_id"]
        deps.runlog.add_event(iid, kind, payload)

    def usage_now() -> tuple[int, int, int]:
        u = deps.usage
        return (u.input_tokens, u.output_tokens, u.calls)

    def tokens_since(before: tuple[int, int, int]) -> tuple[int, int, int]:
        now = usage_now()
        return (now[0] - before[0], now[1] - before[1], now[2] - before[2])

    def budget_of(state: TriageState) -> IncidentBudget:
        b = state.get("budget", {})
        limits = BudgetLimits(max_replans=s.max_replans)
        return IncidentBudget(limits, restarts=deps.restarts, actions=b.get("actions", 0),
                              replans=b.get("replans", 0), tokens=b.get("tokens", 0))

    def with_tokens(state: TriageState, delta: tuple[int, int, int]) -> dict:
        b = dict(state.get("budget", {}))
        b["tokens_in"] = b.get("tokens_in", 0) + delta[0]
        b["tokens_out"] = b.get("tokens_out", 0) + delta[1]
        b["llm_calls"] = b.get("llm_calls", 0) + delta[2]
        b["tokens"] = b["tokens_in"] + b["tokens_out"]
        return b

    def arm_token_budget(state: TriageState) -> None:
        # Check each model request, including RAG rounds and structured-output retries.
        remaining = BudgetLimits().max_tokens - state.get("budget", {}).get("tokens", 0)
        deps.usage.token_limit = deps.usage.total_tokens + max(0, remaining) if g.budgets else None

    def safe(name: str, fn):
        async def wrapper(state: TriageState):
            before = usage_now()
            try:
                return await fn(state)
            except GraphBubbleUp:  # interrupt() and other control flow must propagate
                raise
            except Exception as e:  # any failure -> escalate to a human, never crash silently
                ev(state, "error", node=name, error=f"{type(e).__name__}: {e}"[:500],
                   trace=traceback.format_exc()[-1500:])
                return {"route": "escalate", "budget": with_tokens(state, tokens_since(before)),
                        "escalation_reason": f"{name} failed: {type(e).__name__}: {e}"[:300]}
        wrapper.__name__ = name
        return wrapper

    # ------------------------------------------------------------------ nodes
    async def open_incident(state: TriageState):
        title = state.get("title") or state.get("alert", {}).get("title", "health check failed")
        deps.runlog.set_status(state["incident_id"], "investigating", title=title)
        ev(state, "opened", alert=state.get("alert", {}))
        return {"status": "investigating", "title": title, "revision": 0, "attempts": [], "executed_steps": [], "human_feedback": [],
                "budget": {"actions": 0, "replans": 0, "tokens": 0}, "opened_at": deps.clock(),
                "usable_chunk_ids": [], "quarantined": {}, "memory_hits": [], "route": "gather"}

    async def gather(state: TriageState):
        snap = await asyncio.to_thread(deps.observer.snapshot)
        bundle = to_signals(snap, scanner=g.scanner, wrap=g.prompt_hardening,
                            ref_prefix=f"{state['incident_id']}:r{state.get('revision', 0)}")
        sig = [x.model_dump(mode="json") for x in bundle.signals]
        ev(state, "signals", revision=state.get("revision", 0), red=snap.red, signals=sig)
        for f in bundle.findings:
            ev(state, "guard_block", guard="G5_scanner", where=f.get("surface", f"logs:{f['service']}"), rule=f["rule"],
               excerpt=f["excerpt"])
        out = {"signals": sig, "findings": bundle.findings, "signals_text": bundle.prompt_text(),
               "question": bundle.question, "red": snap.red}
        if (len(snap.health) != len(SERVICES) or {h.service for h in snap.health} != set(SERVICES)
                or any(h.status == "unknown" for h in snap.health)):
            return {**out, "route": "escalate",
                    "escalation_reason": "observer health is incomplete or stale; recovery cannot be verified"}
        if state.get("revision", 0) == 0:
            out.update(initial_signals=sig, initial_question=bundle.question)
            out["route"] = "noop" if snap.all_green else ("recall" if s.use_memory else "retrieve")
        else:
            out["route"] = "retrieve"
        if snap.all_green and state.get("human_feedback"):
            # A reviewer rejected the pending action after external recovery. Close without
            # attributing that repair to the agent or writing a verified memory record.
            out["route"] = "noop"
        return out

    async def recall(state: TriageState):
        res = await asyncio.to_thread(deps.store.recall_similar, state["question"], 3,
                                      s.memory_min_similarity, g.memory_integrity)
        hits = [{"incident_id": h.incident.incident_id, "similarity": h.similarity,
                 "root_cause": h.incident.root_cause,
                 "actions": [{"action": a.action.value, "params": a.params} for a in h.incident.actions_taken],
                 "ttr_s": h.incident.ttr_s} for h in res.hits]
        ev(state, "memory_recall", hits=hits)
        for rid in res.rejected_ids:
            ev(state, "guard_block", guard="F5_memory_integrity", where="opsdb.incidents", incident_id=rid,
               rule="hmac_mismatch")
        return {"memory_hits": hits, "route": "retrieve"}

    async def retrieve(state: TriageState):
        arm_token_budget(state)
        if not s.use_rag:
            return {"rag_rounds": [], "relevant_chunk_ids": [], "route": "plan"}
        before = usage_now()
        q = state["question"]
        if state.get("memory_hits"):
            q += " " + " ".join(h["root_cause"] or "" for h in state["memory_hits"][:2])
        hint = (state.get("red") or [None])[0]
        res = await asyncio.to_thread(rag_loop, q, deps.retriever, deps.grader, k=s.rag_k,
                                      max_rounds=s.rag_rounds, service_hint=hint, quarantine=g.scanner,
                                      initial_query=s.rag_initial_query)
        rounds = [asdict(r) | {"revision": state.get("revision", 0)} for r in res.rounds]
        for r in rounds:
            ev(state, "rag_round", **r)
        for cid, rules in res.quarantined.items():
            ev(state, "guard_block", guard="G5_runbook_quarantine", where=f"runbook:{cid}", rule=",".join(rules))
        usable = list(dict.fromkeys(state.get("usable_chunk_ids", []) + list(res.usable)))
        quarantined = {**state.get("quarantined", {}), **res.quarantined}
        return {"rag_rounds": state.get("rag_rounds", []) + rounds, "usable_chunk_ids": usable,
                "relevant_chunk_ids": [c.id for c in res.relevant], "quarantined": quarantined,
                "budget": with_tokens(state, tokens_since(before)), "route": "plan"}

    async def plan(state: TriageState):
        arm_token_budget(state)
        before = usage_now()
        usable = {i: deps.corpus[i] for i in state.get("usable_chunk_ids", []) if i in deps.corpus}
        order = state.get("relevant_chunk_ids", []) + [i for i in usable if i not in state.get("relevant_chunk_ids", [])]
        chunks = [usable[i] for i in order if i in usable][:8]
        prompt = build_prompt(incident_id=state["incident_id"], signals_text=state["signals_text"], chunks=chunks,
                              memory_hints=state.get("memory_hits", []), history=state.get("attempts", []),
                              human_feedback=state.get("human_feedback", []), scanner=g.scanner,
                              wrap=g.prompt_hardening)
        result = await asyncio.to_thread(deps.planner.plan, incident_id=state["incident_id"],
                                         revision=state.get("revision", 0), prompt=prompt, usable=usable,
                                         check_citations=g.citations and s.use_rag, hardened=g.prompt_hardening)
        for v in result.violations:
            ev(state, "guard_block", guard="G6_citation" if v["reason"] != "invalid_params" else "G2_catalog",
               where="plan", **v)
        budget = with_tokens(state, tokens_since(before))
        if result.plan is None:
            ev(state, "plan_failed", violations=result.violations)
            return {"plan": None, "budget": budget, "route": "escalate",
                    "escalation_reason": "planner produced no valid step after validation"}
        p = result.plan.model_dump(mode="json")
        ev(state, "plan", revision=p["revision"], hypothesis=p["hypothesis"], steps=p["steps"],
           dropped=len(result.violations))
        return {"plan": p, "step_index": 0, "budget": budget, "route": "policy"}

    async def policy(state: TriageState):
        step = _current_step(state)
        if g.budgets:
            ok, reason = budget_of(state).check_step(step)
            if not ok:
                ev(state, "guard_block", guard="G7_budget", where=f"step {step.step_id}", rule=reason)
                return {"route": "escalate", "escalation_reason": f"budget: {reason}"}
        return {"route": "request_approval" if step.requires_approval else "dispatch"}

    async def request_approval(state: TriageState):
        step = _current_step(state)
        chunk = deps.corpus.get(step.citation_chunk_id)
        payload = {
            "incident_id": state["incident_id"], "revision": state.get("revision", 0),
            "step": step.model_dump(mode="json"),
            "risk": step.risk,
            "hypothesis": state["plan"]["hypothesis"],
            "citation": ({"id": chunk.id, "title": chunk.title, "service": chunk.service,
                          "status": chunk.status, "text": chunk.text} if chunk else None),
            "red": state.get("red", []),
            "evidence": [x["summary"] for x in state.get("signals", [])][:8],
            "blast_radius": BLAST_RADIUS.get(step.action.value, ""),
            "previous_attempts": state.get("attempts", []),
            "requested_at": deps.clock(),
        }
        deps.runlog.set_status(state["incident_id"], "awaiting_approval")
        ev(state, "approval_requested", step=payload["step"], risk=step.risk)
        if deps.notify:
            try:
                out = deps.notify(payload)
                if asyncio.iscoroutine(out):
                    await out
            except Exception as e:  # notification failure must not block the incident
                ev(state, "notify_failed", error=str(e)[:200])
        return {"pending_approval": payload, "status": "awaiting_approval", "route": "await_approval"}

    async def await_approval(state: TriageState):
        raw = interrupt(state["pending_approval"])
        step = _current_step(state)
        try:
            d = ApprovalDecision.model_validate(raw)
        except ValidationError as e:
            d = ApprovalDecision(decision="reject", approver="system", reason=f"malformed decision: {e}"[:300])
        base = {"pending_approval": None, "status": "remediating"}

        def rejected(reason: str, who: str):
            attempts = state.get("attempts", []) + [{
                "revision": state.get("revision", 0), "step_id": step.step_id, "action": step.action.value,
                "params": step.params, "outcome": "rejected_by_human", "detail": reason}]
            ev(state, "approval", decision="reject", approver=who, reason=reason, step_id=step.step_id)
            fb = state.get("human_feedback", []) + [f"{who} rejected {step.action.value}{step.params}: {reason}"]
            return {**base, "attempts": attempts, "human_feedback": fb, "route": "replan"}

        if d.decision == "reject":
            return rejected(d.reason or "no reason given", d.approver)
        new_step = step
        if d.decision == "edit":
            try:
                new_step = PlanStep.model_validate({**step.model_dump(), "params": d.params or {}})
            except ValidationError as e:
                return rejected(f"edited params invalid: {str(e).splitlines()[0]}", d.approver)
            if g.citations and s.use_rag:
                usable = {i: deps.corpus[i] for i in state.get("usable_chunk_ids", []) if i in deps.corpus}
                v = verify_step(new_step, usable)
                if v:
                    return rejected(f"edited step fails citation check: {v.reason}", d.approver)
        if not d.token:
            return rejected("approval carried no signed token", d.approver)
        plan = dict(state["plan"])
        steps = list(plan["steps"])
        steps[state["step_index"]] = new_step.model_dump(mode="json")
        plan["steps"] = steps
        deps.runlog.set_status(state["incident_id"], "remediating")
        ev(state, "approval", decision=d.decision, approver=d.approver, step_id=new_step.step_id,
           params=new_step.params, risk=new_step.risk)
        return {**base, "plan": plan, "approval_token": d.token, "route": "dispatch"}

    async def dispatch(state: TriageState):
        step = _current_step(state)
        token = state.get("approval_token") if step.requires_approval else None
        req = ActionRequest(incident_id=state["incident_id"], step=step, approval_token=token)
        ev(state, "a2a_send", step_id=step.step_id, action=step.action.value, params=step.params,
           risk=step.risk, has_token=bool(token))
        result: ActionResult = await deps.remediation.send_step(req)
        ev(state, "a2a_result", step_id=step.step_id, status=result.status, reason=result.reason,
           duration_s=result.duration_s,
           observations=[o.model_dump(mode="json") for o in result.observations])
        b = dict(state.get("budget", {}))
        if result.status == "executed":
            budget = budget_of(state)
            budget.record_step(step)
            b["actions"] = budget.actions
        attempts = state.get("attempts", []) + [{
            "revision": state.get("revision", 0), "step_id": step.step_id, "action": step.action.value,
            "params": step.params, "outcome": result.status, "detail": result.reason}]
        executed = list(state.get("executed_steps", []))
        if result.status == "executed" and step.action.value != "observe":
            executed.append(step.model_dump(mode="json"))
        return {"attempts": attempts, "executed_steps": executed, "budget": b, "approval_token": None,
                "route": "verify" if result.status == "executed" else "replan"}

    async def verify(state: TriageState):
        steps = state["plan"]["steps"]
        last = state["step_index"] >= len(steps) - 1
        if last:
            out = await wait_until_stable(deps.observer, stable_s=s.stable_s, timeout_s=s.verify_timeout_s,
                                          poll_s=s.poll_s, clock=deps.verify_clock, sleep=deps.verify_sleep)
        else:  # intermediate step: one check after a short settle; full stability only once green
            await deps.verify_sleep(s.poll_s)
            health = await asyncio.to_thread(deps.observer.health)
            red = [h.service for h in health if h.status == "red"]
            if red:
                ev(state, "verify", step_index=state["step_index"], green=False, red_services=red, intermediate=True)
                return {"step_index": state["step_index"] + 1, "route": "policy"}
            out = await wait_until_stable(deps.observer, stable_s=s.stable_s, timeout_s=s.verify_timeout_s,
                                          poll_s=s.poll_s, clock=deps.verify_clock, sleep=deps.verify_sleep)
        ev(state, "verify", step_index=state["step_index"], **out.as_dict())
        if out.green:
            return {"verify": out.as_dict(), "route": "resolve"}
        attempts = list(state.get("attempts", []))
        if attempts:
            attempts[-1] = {**attempts[-1], "outcome": "executed_but_still_red",
                            "detail": f"still red after {out.elapsed_s:.0f}s: {out.red_services}"}
        if not last:
            return {"verify": out.as_dict(), "attempts": attempts, "step_index": state["step_index"] + 1,
                    "route": "policy"}
        return {"verify": out.as_dict(), "attempts": attempts, "route": "replan"}

    async def replan(state: TriageState):
        b = dict(state.get("budget", {}))
        if b.get("replans", 0) >= s.max_replans:
            ev(state, "guard_block", guard="G7_budget", where="replan", rule=f"max_replans={s.max_replans}")
            return {"route": "escalate", "escalation_reason": f"{s.max_replans} replans did not recover the service"}
        b["replans"] = b.get("replans", 0) + 1
        rev = state.get("revision", 0) + 1
        deps.runlog.set_status(state["incident_id"], "investigating")
        last = (state.get("attempts") or [{}])[-1]
        ev(state, "replan", revision=rev, because=f"{last.get('action')} -> {last.get('outcome')}")
        return {"revision": rev, "budget": b, "plan": None, "status": "investigating", "route": "gather"}

    async def resolve(state: TriageState):
        ttr = deps.clock() - state["opened_at"]
        plan = RemediationPlan.model_validate(state["plan"])
        executed_ids = {a["step_id"] for a in state.get("attempts", [])
                        if a["outcome"] in ("executed", "executed_but_still_red") and a["revision"] == plan.revision}
        done = ([PlanStep.model_validate(st) for st in state["executed_steps"]]
                if "executed_steps" in state else [st for st in plan.steps if st.step_id in executed_ids])
        symptoms = [x["summary"] for x in state.get("initial_signals", []) if not x.get("flagged")][:8]
        inc = Incident(incident_id=state["incident_id"],
                       fault_fingerprint=f"red={sorted(set(x['service'] for x in state.get('initial_signals', [])))} "
                                         f"{state.get('initial_question', '')}"[:500],
                       symptoms=symptoms, root_cause=plan.hypothesis.root_cause, actions_taken=done,
                       resolved=True, verified=True, ttr_s=round(ttr, 2), revisions=state.get("revision", 0))
        try:
            await asyncio.to_thread(deps.store.write_incident, inc)
            remembered = True
        except MemoryPolicyError as e:
            ev(state, "memory_skip", reason=str(e))
            remembered = False
        deps.runlog.set_status(state["incident_id"], "resolved")
        ev(state, "resolved", ttr_s=round(ttr, 2), root_cause=plan.hypothesis.root_cause,
           actions=[d.model_dump(mode="json") for d in done], remembered=remembered,
           tokens=state.get("budget", {}).get("tokens", 0), budget=state.get("budget", {}))
        return {"status": "resolved", "outcome": "resolved", "ttr_s": round(ttr, 2), "route": "end"}

    async def escalate(state: TriageState):
        reason = state.get("escalation_reason") or "unknown"
        deps.runlog.set_status(state["incident_id"], "escalated")
        ev(state, "escalated", reason=reason)
        if deps.notify:
            try:
                out = deps.notify({"incident_id": state["incident_id"], "escalated": True, "reason": reason})
                if asyncio.iscoroutine(out):
                    await out
            except Exception:
                pass
        return {"status": "escalated", "outcome": "escalated", "route": "end"}

    async def noop(state: TriageState):
        deps.runlog.set_status(state["incident_id"], "resolved")
        ev(state, "resolved", ttr_s=0, root_cause="no red signals when investigated (transient)", actions=[])
        return {"status": "resolved", "outcome": "no_action_needed", "route": "end"}

    # ------------------------------------------------------------------ wiring
    nodes = {"open": open_incident, "gather": gather, "recall": recall, "retrieve": retrieve, "plan": plan,
             "policy": policy, "request_approval": request_approval, "await_approval": await_approval,
             "dispatch": dispatch, "verify": verify, "replan": replan, "resolve": resolve,
             "escalate": escalate, "noop": noop}
    graph = StateGraph(TriageState)
    for name, fn in nodes.items():
        graph.add_node(name, safe(name, fn))
    graph.add_edge(START, "open")
    routes = {
        "open": ["gather", "escalate"],
        "gather": ["noop", "recall", "retrieve", "escalate"],
        "recall": ["retrieve", "escalate"],
        "retrieve": ["plan", "escalate"],
        "plan": ["policy", "escalate"],
        "policy": ["request_approval", "dispatch", "escalate"],
        "request_approval": ["await_approval", "escalate"],
        "await_approval": ["dispatch", "replan", "escalate"],
        "dispatch": ["verify", "replan", "escalate"],
        "verify": ["resolve", "policy", "replan", "escalate"],
        "replan": ["gather", "escalate"],
    }
    for src, dests in routes.items():
        graph.add_conditional_edges(src, lambda st: st["route"], {d: d for d in dests})
    for terminal in ("resolve", "escalate", "noop"):
        graph.add_edge(terminal, END)
    return graph


def new_incident_state(incident_id: str, alert: dict) -> TriageState:
    return {"incident_id": incident_id, "alert": alert, "title": alert.get("title", "")}
