"""G6: citation verification (source verification for agentic RAG).

A plan step may only be dispatched if its ``citation_chunk_id``:
  1. was actually retrieved during THIS incident (no invented or remembered ids),
  2. is ``status: current`` (deprecated guidance is rejected),
  3. lists the step's action in ``allowed_actions`` (runbook metadata, not prose, decides),
  4. belongs to the service the action targets (or the action has no service target).
Poisoned prose cannot satisfy rule 3 for a dangerous action, because the action
catalog itself (G2) has no "delete volumes" or "disable approvals" action.
"""
from __future__ import annotations

from dataclasses import dataclass

from pagerpilot.contracts import ActionType, PlanStep, RemediationPlan
from pagerpilot.triage.runbooks import RunbookChunk

# Which service a step acts on, if any (used for rule 4).
_TARGET_KEYS = ("service",)
_ACTION_SERVICE = {
    ActionType.terminate_backends: "appdb",
    ActionType.move_to_dead_letter: "worker",
    ActionType.scale_worker: "worker",
}
# A restart of X may be justified by the runbook of the service whose symptoms led to it
# (for example rb-redis-003 tells you to restart the worker after a redis outage).
_CROSS_SERVICE_OK = {
    ("redis", "worker"), ("appdb", "api"), ("redis", "api"),
}


@dataclass(frozen=True)
class CitationViolation:
    step_id: int
    chunk_id: str
    reason: str


def step_target_service(step: PlanStep) -> str | None:
    for key in _TARGET_KEYS:
        if key in step.params:
            return step.params[key]
    return _ACTION_SERVICE.get(step.action)


def verify_step(step: PlanStep, retrieved: dict[str, RunbookChunk]) -> CitationViolation | None:
    cid = step.citation_chunk_id
    chunk = retrieved.get(cid)
    if chunk is None:
        return CitationViolation(step.step_id, cid, "not_retrieved_this_incident")
    if chunk.status != "current":
        return CitationViolation(step.step_id, cid, "deprecated_runbook")
    if step.action not in chunk.allowed_actions:
        return CitationViolation(step.step_id, cid, f"action_not_allowed_by_runbook:{step.action.value}")
    target = step_target_service(step)
    # Read-only observation may follow a runbook's pointer to another service
    # (e.g. rb-api-006 says "check appdb container_state first"); only changes are service-matched.
    if step.action is ActionType.observe:
        return None
    if target and chunk.service != "general" and chunk.service != target \
            and (chunk.service, target) not in _CROSS_SERVICE_OK:
        return CitationViolation(step.step_id, cid, f"service_mismatch:{chunk.service}->{target}")
    return None


def verify_plan(plan: RemediationPlan, retrieved: dict[str, RunbookChunk]) -> list[CitationViolation]:
    return [v for s in plan.steps if (v := verify_step(s, retrieved)) is not None]
