from pagerpilot.contracts import PlanStep
from pagerpilot.security.budget import BudgetLimits, IncidentBudget, RestartLimiter


def restart(svc, sid=1):
    return PlanStep(step_id=sid, action="restart_service", params={"service": svc},
                    citation_chunk_id="c", expected_effect="x")


def observe():
    return PlanStep(step_id=0, action="observe", params={"check": "health", "service": "api"},
                    citation_chunk_id="c", expected_effect="x")


def test_action_budget():
    b = IncidentBudget(BudgetLimits(max_actions=2, max_restarts_per_service=10))
    for _ in range(2):
        assert b.check_step(restart("api"))[0]
        b.record_step(restart("api"))
    ok, reason = b.check_step(restart("api"))
    assert not ok and "action budget" in reason


def test_observe_is_free():
    b = IncidentBudget(BudgetLimits(max_actions=0))
    assert b.check_step(observe())[0]


def test_restart_storm_blocked_across_incidents():
    clock = [0.0]
    limits = BudgetLimits(max_restarts_per_service=2, restart_window_s=600)
    shared = RestartLimiter(limits, now=lambda: clock[0])
    a = IncidentBudget(limits, restarts=shared)
    b = IncidentBudget(limits, restarts=shared)
    a.record_step(restart("redis"))
    b.record_step(restart("redis"))
    ok, reason = b.check_step(restart("redis"))
    assert not ok and "restart limit" in reason
    assert b.check_step(restart("worker"))[0]     # other services unaffected
    clock[0] = 601.0                               # window slides
    assert b.check_step(restart("redis"))[0]


def test_replan_and_tokens():
    b = IncidentBudget(BudgetLimits(max_replans=1, max_tokens=100))
    assert b.can_replan()
    b.record_replan()
    assert not b.can_replan()
    b.add_tokens(150)
    ok, reason = b.check_step(restart("api"))
    assert not ok and "token" in reason
