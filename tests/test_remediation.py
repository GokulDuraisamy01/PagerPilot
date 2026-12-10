"""Gokul's Remediation agent: Alekya's A2A contract tests re-run against the real server, plus
policy, fail-closed and action tests (no Docker needed: Docker is faked at the HTTP layer)."""
import json

import httpx
import pytest

import tests.test_a2a_roundtrip as rt
from pagerpilot.a2a.client import RemediationClient
from pagerpilot.contracts import ActionRequest, ActionResult, PlanStep
from pagerpilot.remediation import actions as act
from pagerpilot.remediation.executor import RestartPolicy, shop_runner
from pagerpilot.remediation.server import build_app as real_build_app


def _executed(req: ActionRequest) -> ActionResult:
    return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id, status="executed", reason="ok")


def build_real(url, peer, *, approval_secret=None, responder=_executed):
    return real_build_app(url, peer, runner=responder, approval_secret=approval_secret)


@pytest.fixture(autouse=True)
def real_server(monkeypatch):
    """T1 acceptance: every test imported below runs against the real Remediation server."""
    monkeypatch.setattr(rt, "build_app", build_real)


from tests.test_a2a_roundtrip import (  # noqa: E402,F401  (re-collected here against the real server)
    test_agent_card_is_served_and_spec_compliant, test_approved_step_executes, test_low_risk_step_needs_no_token,
    test_missing_token_rejected, test_non_success_outcomes_map_back, test_replayed_token_rejected,
    test_token_reused_for_other_target_rejected, test_wrong_peer_token_is_refused)


def _send(app, req, peer=rt.PEER):
    async def go():
        async with RemediationClient(rt.URL, peer, transport=httpx.ASGITransport(app=app)) as c:
            return await c.send_step(req)
    return rt.run(go())


def test_risky_step_fails_closed_without_server_secret():
    app, ex = real_build_app(rt.URL, rt.PEER, runner=_executed, approval_secret=None)
    res = _send(app, rt.approved(rt.step()))
    assert res.status == "rejected" and "server_not_configured" in res.reason


def test_refuses_to_start_without_peer_token():
    with pytest.raises(RuntimeError):
        real_build_app(rt.URL, "", runner=_executed, approval_secret=rt.SECRET)


def test_restart_limit_per_incident_and_audit():
    audit = []
    app, _ = real_build_app(rt.URL, rt.PEER, runner=_executed, approval_secret=rt.SECRET, audit=audit.append)
    results = [_send(app, rt.approved(rt.step(sid=i))) for i in range(3)]
    assert [r.status for r in results] == ["executed", "executed", "rejected"]
    assert "policy_restart_limit" in results[2].reason
    assert [a["outcome"] for a in audit] == ["executed", "executed", "rejected"]
    assert audit[0]["approver"] == "alekya"


def test_restart_storm_breaker_across_incidents():
    t = [0.0]
    p = RestartPolicy(per_incident=2, global_cap=3, window_s=600, now=lambda: t[0])
    for i in range(3):
        assert p.check(f"inc-{i}", "redis") is None
        p.record(f"inc-{i}", "redis")
    assert "storm" in p.check("inc-9", "redis")
    t[0] = 601
    assert p.check("inc-9", "redis") is None


def test_concurrent_restarts_cannot_bypass_the_limit():
    """Review finding: 3 concurrent requests all executed with a limit of 2 (check, await, record)."""
    import asyncio
    import time as _t

    def slow(req):
        _t.sleep(0.2)  # every request is in flight at once before any finishes
        return _executed(req)

    app, _ = real_build_app(rt.URL, rt.PEER, runner=slow, approval_secret=rt.SECRET)

    async def go():
        async with RemediationClient(rt.URL, rt.PEER, transport=httpx.ASGITransport(app=app)) as c:
            return await asyncio.gather(*(c.send_step(rt.approved(rt.step(sid=i))) for i in range(3)))
    statuses = sorted(r.status for r in rt.run(go()))
    assert statuses == ["executed", "executed", "rejected"]


def test_failed_restart_gives_its_reservation_back():
    p = RestartPolicy(per_incident=1)
    assert p.reserve("inc", "api") is None
    p.release("inc", "api")  # the restart did not execute
    assert p.reserve("inc", "api") is None
    assert "policy_restart_limit" in p.reserve("inc", "api")


# --------------------------------------------------------------------------- actions
@pytest.fixture
def shop(tmp_path):
    golden, config, tmp = tmp_path / "golden", tmp_path / "config", tmp_path / "tmp"
    for d in (golden, config, tmp):
        d.mkdir()
    (golden / "api.json").write_text('{"DB_DSN": "good"}')
    (config / "api.json").write_text('{"DB_DSN": "bad"}')
    (config / "flags.json").write_text('{"latency": "on", "leak": "on"}')
    (config / "api_release").write_text("v1.4.3-bug\n")
    (tmp / "upload-blob.part").write_bytes(b"x")
    calls = []

    def docker(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/containers/json":
            svc = [lbl for lbl in json.loads(request.url.params["filters"])["label"] if "service=" in lbl]
            if svc and svc[0].endswith("=ghost"):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[{"Id": "abc123def4567890", "State": "running", "Status": "Up 1s"}])
        return httpx.Response(204)

    s = act.ActionSettings(docker_url="http://proxy", project="pagerpilot", redis_url="redis://x", db_dsn="x",
                           config_dir=config, golden_dir=golden, tmp_dir=tmp)
    return act.ShopActions(s, transport=httpx.MockTransport(docker)), config, tmp, calls


def _req(action, params):
    return ActionRequest(incident_id="inc-1", step=PlanStep(step_id=1, action=action, params=params,
                                                            citation_chunk_id="rb-x", expected_effect="green"))


def test_restore_config_copies_golden(shop):
    s, config, _, _ = shop
    assert shop_runner(s)(_req("restore_config", {"service": "api"})).status == "executed"
    assert json.loads((config / "api.json").read_text()) == {"DB_DSN": "good"}


def test_chaos_flag_can_only_be_turned_off(shop):
    s, config, _, _ = shop
    shop_runner(s)(_req("set_chaos_flag", {"flag": "latency"}))
    assert json.loads((config / "flags.json").read_text()) == {"latency": "off", "leak": "on"}


def test_clear_tmp(shop):
    s, _, tmp, _ = shop
    assert shop_runner(s)(_req("clear_tmp", {})).status == "executed"
    assert list(tmp.iterdir()) == []


def test_rollback_only_to_known_good_and_restarts_api(shop):
    s, config, _, calls = shop
    assert shop_runner(s)(_req("rollback_release", {"to_tag": "v9.9.9"})).status == "rejected"
    assert (config / "api_release").read_text() == "v1.4.3-bug\n"
    res = shop_runner(s)(_req("rollback_release", {"to_tag": "v1.4.2"}))
    assert res.status == "executed" and (config / "api_release").read_text() == "v1.4.2\n"
    assert ("POST", "/containers/abc123def4567890/restart") in calls


def test_restart_reports_container_state(shop):
    s, _, _, calls = shop
    res = shop_runner(s)(_req("restart_service", {"service": "redis"}))
    assert res.status == "executed" and res.observations[0].source == "container_state"
    assert ("POST", "/containers/abc123def4567890/restart") in calls


def test_observe_health_returns_observer_detail(shop, monkeypatch):
    s, _, _, _ = shop
    body = {"ts": 1, "services": [{"service": "appdb", "status": "red", "detail": "lock contention: held by pid 42"}]}
    monkeypatch.setattr(act.httpx, "get", lambda url, timeout: httpx.Response(200, json=body,
                                                                               request=httpx.Request("GET", url)))
    res = shop_runner(s)(_req("observe", {"check": "health", "service": "appdb"}))
    assert res.status == "executed" and res.observations[0].source == "health"
    assert "lock contention" in res.observations[0].summary


def test_observe_check_that_does_not_apply_falls_back_to_container_state(shop):
    s, _, _, _ = shop
    res = shop_runner(s)(_req("observe", {"check": "conn_count", "service": "redis"}))
    assert res.status == "executed" and res.observations[0].source == "container_state"
