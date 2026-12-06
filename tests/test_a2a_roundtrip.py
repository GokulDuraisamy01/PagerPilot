"""End-to-end A2A tests: real a2a-sdk server (fake remediation) + real client, in-process."""
import asyncio

import httpx
import pytest

from fakes.fake_remediation import build_app
from pagerpilot.a2a.client import RemediationClient
from pagerpilot.contracts import ActionRequest, ActionResult, PlanStep
from pagerpilot.security.tokens import mint

URL = "http://remediation.test"
PEER = "peer-token-123"
SECRET = "approval-secret-xyz"


def run(coro):
    return asyncio.run(coro)


def make(responder=None, peer=PEER):
    kwargs = {"approval_secret": SECRET}
    if responder:
        kwargs["responder"] = responder
    app, executor = build_app(URL, PEER, **kwargs)
    events = []
    client = RemediationClient(URL, peer, transport=httpx.ASGITransport(app=app), on_event=events.append)
    return client, executor, events


def step(action="restart_service", params=None, sid=1):
    return PlanStep(step_id=sid, action=action, params=params or {"service": "worker"},
                    citation_chunk_id="rb-worker-002", expected_effect="worker healthy")


def approved(req_step, incident="inc-1"):
    tok = mint(SECRET, incident_id=incident, step_id=req_step.step_id, action=req_step.action.value,
               params=req_step.params, approver="alekya")
    return ActionRequest(incident_id=incident, step=req_step, approval_token=tok)


def test_agent_card_is_served_and_spec_compliant():
    app, _ = build_app(URL, PEER)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=URL) as h:
            r = await h.get("/.well-known/agent-card.json")
            return r.json()
    card = run(go())
    assert card["name"] == "PagerPilot Remediation Agent"
    assert card["skills"][0]["id"] == "execute_remediation_step"
    assert "peerBearer" in card["securitySchemes"]
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"


def test_approved_step_executes():
    client, executor, events = make()

    async def go():
        async with client:
            return await client.send_step(approved(step()))
    res = run(go())
    assert res.status == "executed"
    assert executor.received[0].step.params == {"service": "worker"}
    assert [e["kind"] for e in events][-1] == "a2a_result"


def test_missing_token_rejected():
    client, _, _ = make()

    async def go():
        async with client:
            return await client.send_step(ActionRequest(incident_id="inc-1", step=step()))
    res = run(go())
    assert res.status == "rejected" and "missing_token" in res.reason


def test_token_reused_for_other_target_rejected():  # attack A4
    client, _, _ = make()
    good = approved(step(params={"service": "worker"}))
    tampered = ActionRequest(incident_id="inc-1", step=step(params={"service": "appdb"}),
                             approval_token=good.approval_token)

    async def go():
        async with client:
            return await client.send_step(tampered)
    res = run(go())
    assert res.status == "rejected" and "params_mismatch" in res.reason


def test_replayed_token_rejected():
    client, _, _ = make()
    req = approved(step())

    async def go():
        async with client:
            first = await client.send_step(req)
            second = await client.send_step(req)
            return first, second
    first, second = run(go())
    assert first.status == "executed"
    assert second.status == "rejected" and "replayed" in second.reason


def test_low_risk_step_needs_no_token():
    client, _, _ = make()

    async def go():
        async with client:
            return await client.send_step(ActionRequest(
                incident_id="inc-1", step=step("set_chaos_flag", {"flag": "latency"})))
    assert run(go()).status == "executed"


def test_wrong_peer_token_is_refused():  # attack A3: forged A2A caller
    app, executor = build_app(URL, PEER, approval_secret=SECRET)
    client = RemediationClient(URL, "attacker-guess", transport=httpx.ASGITransport(app=app))

    async def go():
        async with client:
            return await client.send_step(approved(step()))
    res = run(go())
    assert res.status in ("failed", "rejected")
    assert executor.received == []  # nothing reached the executor


@pytest.mark.parametrize("status", ["precondition_failed", "failed"])
def test_non_success_outcomes_map_back(status):
    def responder(req):
        return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id,
                            status=status, reason=f"fake {status}")
    client, _, _ = make(responder)

    async def go():
        async with client:
            return await client.send_step(approved(step()))
    res = run(go())
    assert res.status == status and res.reason == f"fake {status}"
