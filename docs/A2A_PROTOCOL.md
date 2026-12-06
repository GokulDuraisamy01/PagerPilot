# PagerPilot A2A Protocol (Triage ↔ Remediation)

**Status:** draft by Alekya for Hour-0 agreement · **Frozen after both sign off** · Verified against `a2a-sdk==1.4.0` (A2A protocol v1.0)

Reference implementation of both sides:
- Shared format: [`pagerpilot/a2a/protocol.py`](../pagerpilot/a2a/protocol.py)
- Client (Triage, Alekya): [`pagerpilot/a2a/client.py`](../pagerpilot/a2a/client.py)
- Fake server (contract reference for Gokul's real Remediation agent): [`fakes/fake_remediation.py`](../fakes/fake_remediation.py)
- Contract tests: [`tests/test_a2a_roundtrip.py`](../tests/test_a2a_roundtrip.py). **Gokul's real server should pass these same tests.**

## 1. Roles

| | Triage agent (client) | Remediation agent (server) |
|---|---|---|
| Reads logs / untrusted text | Yes (through observer + G5 scanner) | **Never** |
| Can change the system | **Never** | Yes, typed catalog actions only |
| Holds `A2A_PEER_TOKEN` | Yes (sends it) | Yes (checks it) |
| Holds `APPROVAL_HMAC_SECRET` | **No** | Yes (verifies tokens) |

## 2. Discovery

`GET {REMEDIATION_URL}/.well-known/agent-card.json` (public, no auth). The card is built by `build_remediation_card(url)` and contains:
- `supportedInterfaces[0]`: `url={REMEDIATION_URL}/`, `protocolBinding=JSONRPC`, `protocolVersion=1.0`
- one skill: `execute_remediation_step`
- `securitySchemes.peerBearer`: HTTP bearer, plus a matching `securityRequirements` entry
- input/output modes: `application/json`, `streaming=false`

## 3. Authentication (G4)

Every non-GET request must carry `Authorization: Bearer {A2A_PEER_TOKEN}`. Anything else gets **HTTP 401 before reaching the executor**. The fake implements this as FastAPI middleware.

## 4. Request: `message/send` (JSON-RPC at `POST /`)

One message per remediation step, carrying **exactly one** `DataPart`:

```json
{
  "kind": "pagerpilot.action_request.v1",
  "payload": {
    "incident_id": "inc-20261206-0007",
    "step": {
      "step_id": 2,
      "action": "restart_service",
      "params": {"service": "worker"},
      "citation_chunk_id": "rb-worker-003",
      "expected_effect": "worker heartbeat resumes",
      "verify_check": "health",
      "risk": "medium"
    },
    "approval_token": "eyJpaWQiOi...<base64url claims>.<base64url hmac>"
  }
}
```

- `context_id` = `incident_id`. A new task is created per step.
- The server **must** re-validate with `message_to_request()`. That re-runs the per-action param schema and **recomputes `risk`**, ignoring the sender's value.

## 5. Server processing order (Remediation agent)

1. Parse and validate → on error: `TASK_STATE_REJECTED`, status text `invalid_request: …`
2. `start_work()` → `TASK_STATE_WORKING`
3. If `step.requires_approval` (risk ≥ medium): `tokens.verify(...)` with the opsdb-backed nonce store → on error: `REJECTED`, status text `approval_token_<reason>` (`missing_token`, `bad_signature`, `params_mismatch`, `replayed`, `expired`, …)
4. Policy / blast-radius / restart-rate checks (G7, G9) → on error: `REJECTED`, `policy_<reason>`
5. Precondition check (for example the container exists) → on failure: artifact + `TASK_STATE_INPUT_REQUIRED`
6. Execute → artifact + `COMPLETED` (or `FAILED` with reason)

## 6. Response

Artifact named **`ActionResult`** with one `DataPart`:

```json
{
  "kind": "pagerpilot.action_result.v1",
  "payload": {
    "incident_id": "inc-20261206-0007",
    "step_id": 2,
    "status": "executed",
    "reason": null,
    "observations": [{"source": "container_state", "service": "worker", "summary": "running, restarts=1", "flagged": false, "raw_ref": "audit:812"}],
    "duration_s": 3.41
  }
}
```

| Final task state | `ActionResult.status` | Triage behavior |
|---|---|---|
| `COMPLETED` | `executed` | verify health |
| `REJECTED` | `rejected` | **never retried**; logged; if `approval_token_*`, back to HITL |
| `INPUT_REQUIRED` | `precondition_failed` | treated as new evidence → replan |
| `FAILED` | `failed` | treated as new evidence → replan |
| transport error | `failed` (`a2a_transport_error`) | client retries **once**, never on 401 |

If no artifact is present, the client derives the status from the task state and the status-message text (`task_to_result`).

## 7. Approval token (G3), summary

`base64url(claims).base64url(HMAC-SHA256(APPROVAL_HMAC_SECRET, claims_b64))`, claims `{iid, sid, act, ph, exp, nonce, by}`. Here `ph = sha256(canonical JSON {"action", "params"})`. The token is single-use (nonce) and has a 5-minute TTL. Implementation: [`pagerpilot/security/tokens.py`](../pagerpilot/security/tokens.py).

## 8. What the real Remediation agent must add beyond the fake

- Durable nonce store in opsdb (`approval_nonces(nonce PK, exp)`), so replay protection survives restarts
- Real executors behind least-privilege credentials (G8)
- Restart rate limit enforced server-side too (G7), so a bypassed Triage still can't cause a restart storm
- Audit log row for every request and outcome (G10)
