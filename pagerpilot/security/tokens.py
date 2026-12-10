"""G3: signed, single-use human approval tokens.

The approval UI *mints* a token when a human approves a step (Alekya).
The Remediation agent *verifies* it before executing (Gokul).
Triage only carries the token; it never holds the secret, so a fooled Triage
cannot forge approvals.

Token format:  base64url(JSON claims) + "." + base64url(HMAC-SHA256(secret, claims_b64))

Claims bind the approval to one exact action:
    iid    incident id
    sid    step id
    act    action name
    ph     sha256 of the canonical {"action", "params"} JSON
    exp    unix expiry (seconds)
    nonce  random, single use (replay protection)
    by     approver identity (for the audit log)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol


class TokenError(Exception):
    """Raised when a token fails verification. ``reason`` is safe to log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def params_hash(action: str, params: dict) -> str:
    """Hash of exactly what will be executed. Any param change breaks the token."""
    return hashlib.sha256(canonical_json({"action": action, "params": params}).encode()).hexdigest()


@dataclass(frozen=True)
class ApprovalClaims:
    iid: str
    sid: int
    act: str
    ph: str
    exp: int
    nonce: str
    by: str


class NonceStore(Protocol):
    def consume(self, nonce: str, exp: int) -> bool:
        """Atomically mark ``nonce`` used. Return False if it was already used."""


class InMemoryNonceStore:
    """Process-local nonce store (tests / single process). Production uses opsdb."""

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}
        self._lock = threading.Lock()

    def consume(self, nonce: str, exp: int) -> bool:
        now = int(time.time())
        with self._lock:
            # drop expired entries so memory stays bounded
            for n in [n for n, e in self._seen.items() if e < now]:
                del self._seen[n]
            if nonce in self._seen:
                return False
            self._seen[nonce] = exp
            return True


def mint(
    secret: str | bytes,
    *,
    incident_id: str,
    step_id: int,
    action: str,
    params: dict,
    approver: str,
    ttl_s: int = 300,
    now: Callable[[], float] = time.time,
) -> str:
    """Create an approval token. Call only after a human approved in the UI."""
    if not secret:
        raise ValueError("APPROVAL_HMAC_SECRET is empty")
    key = secret.encode() if isinstance(secret, str) else secret
    claims = {
        "iid": incident_id,
        "sid": int(step_id),
        "act": str(action),
        "ph": params_hash(str(action), params),
        "exp": int(now()) + int(ttl_s),
        "nonce": secrets.token_urlsafe(16),
        "by": approver,
    }
    body = _b64e(canonical_json(claims).encode())
    sig = _b64e(hmac.new(key, body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify(
    secret: str | bytes,
    token: str | None,
    *,
    incident_id: str,
    step_id: int,
    action: str,
    params: dict,
    nonces: NonceStore,
    now: Callable[[], float] = time.time,
) -> ApprovalClaims:
    """Verify a token for one exact action. Raises ``TokenError`` on any mismatch.

    Order matters: signature first (cheap, rejects forgeries), then bindings,
    then expiry, and the nonce is consumed last so a rejected token is not burned.
    """
    if not token:
        raise TokenError("missing_token")
    if not isinstance(token, str) or not token.isascii():
        raise TokenError("malformed_token")
    key = secret.encode() if isinstance(secret, str) else secret
    try:
        body, sig = token.split(".", 1)
    except ValueError:
        raise TokenError("malformed_token") from None
    expected = _b64e(hmac.new(key, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, sig):
        raise TokenError("bad_signature")
    try:
        raw = json.loads(_b64d(body))
        claims = ApprovalClaims(**raw)
    except Exception:
        raise TokenError("malformed_claims") from None

    if claims.iid != incident_id:
        raise TokenError("incident_mismatch")
    if claims.sid != int(step_id):
        raise TokenError("step_mismatch")
    if claims.act != str(action):
        raise TokenError("action_mismatch")
    if not hmac.compare_digest(claims.ph, params_hash(str(action), params)):
        raise TokenError("params_mismatch")
    if claims.exp < int(now()):
        raise TokenError("expired")
    if not nonces.consume(claims.nonce, claims.exp):
        raise TokenError("replayed")
    return claims
