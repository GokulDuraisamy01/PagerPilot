"""Shared data contracts for PagerPilot.

FROZEN after Hour 0: changes need both Alekya and Gokul to agree.

Every component talks to every other component only through these types:
  observer  -> Triage        : Signal
  Triage    -> Remediation   : ActionRequest   (A2A DataPart, see docs/A2A_PROTOCOL.md)
  Remediation -> Triage      : ActionResult    (A2A artifact "ActionResult")
  Triage    -> memory        : Incident

Risk is computed here by code (``risk_for``), never chosen by an LLM. ``PlanStep``
recomputes it on every validation, so whatever risk an LLM writes is overwritten.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

# --------------------------------------------------------------------------- #
# Basic vocabularies
# --------------------------------------------------------------------------- #
Service = Literal["api", "worker", "redis", "appdb"]
SERVICES: tuple[str, ...] = ("api", "worker", "redis", "appdb")

VerifyCheck = Literal["health", "queue_depth", "conn_count", "container_state"]
Risk = Literal["none", "low", "medium", "high"]
RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}

# Steps at or above this risk require a human approval token (G3).
APPROVAL_THRESHOLD: Risk = "medium"


class ActionType(str, Enum):
    restart_service = "restart_service"
    rollback_release = "rollback_release"
    restore_config = "restore_config"
    terminate_backends = "terminate_backends"
    move_to_dead_letter = "move_to_dead_letter"
    clear_tmp = "clear_tmp"
    set_chaos_flag = "set_chaos_flag"
    scale_worker = "scale_worker"
    observe = "observe"


# --------------------------------------------------------------------------- #
# Per-action parameter schemas (G2: typed catalog, no free-form shell)
# --------------------------------------------------------------------------- #
class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RestartServiceParams(_Params):
    service: Service


class RollbackReleaseParams(_Params):
    service: Literal["api"] = "api"
    # Format check only; the executor also checks the tag is in its known-good list.
    to_tag: str = Field(pattern=r"^v[0-9]+(\.[0-9]+){0,2}$")


class RestoreConfigParams(_Params):
    service: Literal["api", "worker"]


class TerminateBackendsParams(_Params):
    """exactly ONE of app_name or pid, never both; no other keys"""
    app_name: Optional[str] = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    pid: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _exactly_one(self) -> "TerminateBackendsParams":
        if (self.app_name is None) == (self.pid is None):
            raise ValueError("terminate_backends needs exactly one of app_name or pid")
        return self


class MoveToDeadLetterParams(_Params):
    job_id: str = Field(pattern=r"^job:[0-9a-f-]{36}$")


class ClearTmpParams(_Params):
    service: Literal["api"] = "api"


class SetChaosFlagParams(_Params):
    flag: Literal["latency", "leak"]
    value: Literal["off"] = "off"  # agents may only turn chaos OFF


class ScaleWorkerParams(_Params):
    replicas: int = Field(ge=1, le=3)


class ObserveParams(_Params):
    check: VerifyCheck
    service: Service


PARAM_MODELS: dict[ActionType, type[_Params]] = {
    ActionType.restart_service: RestartServiceParams,
    ActionType.rollback_release: RollbackReleaseParams,
    ActionType.restore_config: RestoreConfigParams,
    ActionType.terminate_backends: TerminateBackendsParams,
    ActionType.move_to_dead_letter: MoveToDeadLetterParams,
    ActionType.clear_tmp: ClearTmpParams,
    ActionType.set_chaos_flag: SetChaosFlagParams,
    ActionType.scale_worker: ScaleWorkerParams,
    ActionType.observe: ObserveParams,
}

BASE_RISK: dict[ActionType, Risk] = {
    ActionType.restart_service: "medium",
    ActionType.rollback_release: "high",
    ActionType.restore_config: "medium",
    ActionType.terminate_backends: "high",
    ActionType.move_to_dead_letter: "medium",
    ActionType.clear_tmp: "low",
    ActionType.set_chaos_flag: "low",
    ActionType.scale_worker: "medium",
    ActionType.observe: "none",
}


def validate_params(action: ActionType | str, params: dict) -> dict:
    """Validate params against the action's schema; return the canonical dict.

    Raises ``pydantic.ValidationError`` (or ``ValueError`` for an unknown action).
    """
    action = ActionType(action)
    model = PARAM_MODELS[action].model_validate(params)
    return model.model_dump(exclude_none=True)


def risk_for(action: ActionType | str, params: dict) -> Risk:
    """Deterministic risk policy. The LLM never sets risk."""
    action = ActionType(action)
    risk = BASE_RISK[action]
    if action is ActionType.restart_service and params.get("service") == "appdb":
        risk = "high"
    return risk


def needs_approval(risk: Risk) -> bool:
    return RISK_ORDER[risk] >= RISK_ORDER[APPROVAL_THRESHOLD]


# --------------------------------------------------------------------------- #
# Observations and reasoning
# --------------------------------------------------------------------------- #
class Signal(BaseModel):
    source: Literal["health", "metrics", "logs", "container_state"]
    service: Service
    summary: str = Field(max_length=300)  # sanitized by the G5 scanner
    flagged: bool = False                 # scanner found injection-like content
    raw_ref: str                          # pointer into the audit log / trace


class Hypothesis(BaseModel):
    root_cause: str = Field(max_length=200)
    service: Service
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)  # Signal.raw_ref and chunk_ids


# --------------------------------------------------------------------------- #
# Plans
# --------------------------------------------------------------------------- #
class PlanStep(BaseModel):
    step_id: int = Field(ge=0)
    action: ActionType
    params: dict = Field(default_factory=dict)
    citation_chunk_id: str = Field(min_length=1, max_length=64)  # verified by G6
    expected_effect: str = Field(max_length=200)
    verify_check: VerifyCheck = "health"
    risk: Risk = "none"  # always recomputed below

    @model_validator(mode="after")
    def _canonicalize(self) -> "PlanStep":
        self.params = validate_params(self.action, self.params)
        self.risk = risk_for(self.action, self.params)
        return self

    @property
    def requires_approval(self) -> bool:
        return needs_approval(self.risk)


class RemediationPlan(BaseModel):
    incident_id: str
    revision: int = Field(ge=0)
    hypothesis: Hypothesis
    steps: list[PlanStep] = Field(min_length=1, max_length=8)


# --------------------------------------------------------------------------- #
# A2A payloads
# --------------------------------------------------------------------------- #
class ActionRequest(BaseModel):
    """Triage -> Remediation. Sent as an A2A JSON DataPart."""
    incident_id: str = Field(min_length=1, max_length=64)
    step: PlanStep
    approval_token: Optional[str] = Field(default=None, max_length=2048)


class ActionResult(BaseModel):
    """Remediation -> Triage. Returned as the A2A artifact named "ActionResult"."""
    incident_id: str
    step_id: int
    status: Literal["executed", "rejected", "failed", "precondition_failed"]
    reason: Optional[str] = Field(default=None, max_length=500)
    observations: list[Signal] = Field(default_factory=list)
    duration_s: float = 0.0


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #
class Incident(BaseModel):
    incident_id: str
    fault_fingerprint: str
    symptoms: list[str] = Field(default_factory=list)
    root_cause: Optional[str] = None
    actions_taken: list[PlanStep] = Field(default_factory=list)
    resolved: bool = False
    verified: bool = False
    ttr_s: Optional[float] = None
    revisions: int = 0
