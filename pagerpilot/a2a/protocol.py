"""Shared A2A wire format for Triage <-> Remediation (see docs/A2A_PROTOCOL.md).

SHARED (Alekya + Gokul). Frozen after Hour 0.

Verified against a2a-sdk 1.4.0 (A2A protocol v1.0, protobuf types).
"""
from __future__ import annotations

import uuid

from a2a.helpers.proto_helpers import get_data_parts, get_text_parts, new_data_part
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    Message,
    Part,
    Role,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    Task,
    TaskState,
)

from pagerpilot.contracts import ActionRequest, ActionResult

PROTOCOL_VERSION = "1.0"
SKILL_ID = "execute_remediation_step"
REQUEST_KIND = "pagerpilot.action_request.v1"
RESULT_KIND = "pagerpilot.action_result.v1"
ARTIFACT_NAME = "ActionResult"
SECURITY_SCHEME_NAME = "peerBearer"
JSON = "application/json"


def build_remediation_card(url: str, version: str = "0.1.0") -> AgentCard:
    """Agent Card served at /.well-known/agent-card.json by the Remediation agent."""
    return AgentCard(
        name="PagerPilot Remediation Agent",
        description=(
            "Executes one typed, allowlisted remediation step on the PagerPilot shop. "
            "Medium/high-risk steps require a human approval token. Never reads logs."
        ),
        version=version,
        supported_interfaces=[AgentInterface(
            url=url.rstrip("/") + "/", protocol_binding="JSONRPC",
            protocol_version=PROTOCOL_VERSION)],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        security_schemes={
            SECURITY_SCHEME_NAME: SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
                scheme="bearer", bearer_format="opaque",
                description="Per-peer shared token; only the Triage agent holds it (G4).")),
        },
        security_requirements=[SecurityRequirement(schemes={SECURITY_SCHEME_NAME: StringList(list=[])})],
        skills=[AgentSkill(
            id=SKILL_ID,
            name="Execute remediation step",
            description=(
                "Input: one DataPart {kind: pagerpilot.action_request.v1, payload: ActionRequest}. "
                "Output: artifact 'ActionResult' {kind: pagerpilot.action_result.v1, payload: ActionResult}. "
                "Task ends COMPLETED (executed), REJECTED (policy/token/validation), "
                "INPUT_REQUIRED (precondition failed) or FAILED (execution error)."),
            tags=["sre", "remediation", "incident-response"],
            input_modes=[JSON],
            output_modes=[JSON],
        )],
    )


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #
def request_to_message(req: ActionRequest, context_id: str | None = None) -> Message:
    return Message(
        message_id=str(uuid.uuid4()),
        context_id=context_id or req.incident_id,
        role=Role.ROLE_USER,
        parts=[new_data_part({"kind": REQUEST_KIND, "payload": req.model_dump(mode="json")})],
    )


def message_to_request(message: Message | None) -> ActionRequest:
    """Parse and validate an incoming request. Raises ValueError with a short reason."""
    if message is None:
        raise ValueError("no message")
    datas = [d for d in get_data_parts(message.parts) if isinstance(d, dict)]
    if len(datas) != 1 or datas[0].get("kind") != REQUEST_KIND:
        raise ValueError(f"expected exactly one DataPart of kind {REQUEST_KIND}")
    # Pydantic re-validates params and recomputes risk; any LLM-supplied risk is ignored.
    return ActionRequest.model_validate(datas[0].get("payload"))


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #
def result_part(result: ActionResult) -> Part:
    return new_data_part({"kind": RESULT_KIND, "payload": result.model_dump(mode="json")})


def status_text(task: Task) -> str | None:
    if task.status.HasField("message"):
        texts = get_text_parts(task.status.message.parts)
        if texts:
            return " ".join(texts)[:500]
    return None


def task_to_result(task: Task, incident_id: str, step_id: int) -> ActionResult:
    """Turn a finished A2A task into an ActionResult, whatever state it ended in."""
    for art in task.artifacts:
        if art.name != ARTIFACT_NAME:
            continue
        for d in get_data_parts(art.parts):
            if isinstance(d, dict) and d.get("kind") == RESULT_KIND:
                return ActionResult.model_validate(d["payload"])

    state = task.status.state
    reason = status_text(task)
    mapping = {
        TaskState.TASK_STATE_REJECTED: "rejected",
        TaskState.TASK_STATE_INPUT_REQUIRED: "precondition_failed",
        TaskState.TASK_STATE_FAILED: "failed",
        TaskState.TASK_STATE_CANCELED: "failed",
        TaskState.TASK_STATE_AUTH_REQUIRED: "rejected",
    }
    status = mapping.get(state, "failed")
    return ActionResult(incident_id=incident_id, step_id=step_id, status=status,
                        reason=reason or f"task ended in {TaskState.Name(state)} without ActionResult")
