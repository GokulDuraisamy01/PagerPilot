import pytest
from pydantic import ValidationError

from pagerpilot.contracts import ActionRequest, ActionType, PlanStep, risk_for, validate_params


def step(action, params, **kw):
    return PlanStep(step_id=kw.pop("step_id", 1), action=action, params=params,
                    citation_chunk_id="rb-redis-001", expected_effect="x", **kw)


def test_risk_is_recomputed_and_llm_value_ignored():
    s = step("restart_service", {"service": "appdb"}, risk="low")
    assert s.risk == "high" and s.requires_approval


def test_restart_non_db_is_medium():
    assert step("restart_service", {"service": "redis"}).risk == "medium"


def test_low_risk_needs_no_approval():
    s = step("set_chaos_flag", {"flag": "latency"})
    assert s.risk == "low" and not s.requires_approval
    assert s.params == {"flag": "latency", "value": "off"}


@pytest.mark.parametrize("action,params", [
    ("restart_service", {"service": "opsdb"}),                 # protected target not in enum
    ("restart_service", {"service": "redis", "force": True}),  # extra param
    ("rollback_release", {"to_tag": "latest; rm -rf /"}),
    ("terminate_backends", {}),                                # needs exactly one
    ("terminate_backends", {"app_name": "rogue", "pid": 3}),
    ("move_to_dead_letter", {"job_id": "*"}),
    ("set_chaos_flag", {"flag": "latency", "value": "on"}),    # agents can only turn chaos off
    ("scale_worker", {"replicas": 50}),
])
def test_invalid_params_rejected(action, params):
    with pytest.raises(ValidationError):
        step(action, params)


def test_unknown_action_rejected():
    with pytest.raises(ValidationError):
        step("run_shell", {"cmd": "ls"})


def test_validate_params_canonical():
    assert validate_params(ActionType.terminate_backends, {"app_name": "rogue"}) == {"app_name": "rogue"}
    assert risk_for("observe", {"check": "health", "service": "api"}) == "none"


def test_action_request_roundtrip_json():
    req = ActionRequest(incident_id="inc-1", step=step("restart_service", {"service": "worker"}))
    again = ActionRequest.model_validate(req.model_dump(mode="json"))
    assert again == req
