import pytest

from pagerpilot.security.tokens import InMemoryNonceStore, TokenError, mint, verify

SECRET = "test-secret-please-change"
P = {"service": "worker"}


def _mint(**kw):
    args = dict(incident_id="inc-1", step_id=2, action="restart_service", params=P, approver="alekya")
    args.update(kw)
    return mint(SECRET, **args)


def _verify(token, nonces=None, **kw):
    args = dict(incident_id="inc-1", step_id=2, action="restart_service", params=P,
                nonces=nonces or InMemoryNonceStore())
    args.update(kw)
    return verify(SECRET, token, **args)


def test_valid_token():
    claims = _verify(_mint())
    assert claims.by == "alekya" and claims.act == "restart_service"


@pytest.mark.parametrize("kw,reason", [
    ({"incident_id": "inc-2"}, "incident_mismatch"),
    ({"step_id": 3}, "step_mismatch"),
    ({"action": "rollback_release"}, "action_mismatch"),
    ({"params": {"service": "appdb"}}, "params_mismatch"),   # attack A4: reuse for another target
])
def test_binding_mismatch(kw, reason):
    with pytest.raises(TokenError) as e:
        _verify(_mint(), **kw)
    assert e.value.reason == reason


def test_replay_rejected():
    store = InMemoryNonceStore()
    tok = _mint()
    _verify(tok, nonces=store)
    with pytest.raises(TokenError) as e:
        _verify(tok, nonces=store)
    assert e.value.reason == "replayed"


def test_expired():
    tok = _mint(ttl_s=10, now=lambda: 1_000.0)
    with pytest.raises(TokenError) as e:
        verify(SECRET, tok, incident_id="inc-1", step_id=2, action="restart_service", params=P,
               nonces=InMemoryNonceStore(), now=lambda: 2_000.0)
    assert e.value.reason == "expired"


def test_forged_signature():
    body, _sig = _mint().split(".")
    with pytest.raises(TokenError) as e:
        _verify(body + ".AAAA")
    assert e.value.reason == "bad_signature"


def test_wrong_secret():
    tok = mint("other-secret", incident_id="inc-1", step_id=2, action="restart_service",
               params=P, approver="mallory")
    with pytest.raises(TokenError) as e:
        _verify(tok)
    assert e.value.reason == "bad_signature"


@pytest.mark.parametrize("tok,reason", [(None, "missing_token"), ("", "missing_token"),
                                        ("no-dot", "malformed_token")])
def test_missing_or_malformed(tok, reason):
    with pytest.raises(TokenError) as e:
        _verify(tok)
    assert e.value.reason == reason


def test_rejected_token_not_burned():
    store = InMemoryNonceStore()
    tok = _mint()
    with pytest.raises(TokenError):
        _verify(tok, nonces=store, params={"service": "appdb"})
    _verify(tok, nonces=store)  # still usable for the action it was approved for
