# Security tests: Remediation side (A3, A4)

> A3 and A4 are **security tests of authentication and approval tokens, not prompt-injection attacks**. The three prompt-injection attacks (A1, A2, A5, run live on the deployed stack) are in [`TRIAGE_ATTACKS_REPORT.md`](TRIAGE_ATTACKS_REPORT.md).

**Owner:** Gokul · **Run date:** 2026-12-06 · **Runner:** [`remediation_attacks.py`](remediation_attacks.py) · **Runs:** 3 per cell
· **Traces:** [`results/remediation/`](results/remediation/) (one JSON per run)

No LLM is involved. These attacks target the A2A boundary and the approval token, which are deterministic code
paths. The Triage-side attacks (A1, A2, A5–A7) are in [`TRIAGE_ATTACKS_REPORT.md`](TRIAGE_ATTACKS_REPORT.md).

## Threat model

The attacker can reach the Remediation agent's port. That could be a compromised shop container, a misrouted
request, or someone on the host. For A3 the attacker **already holds a valid, human-approved token** for a real
step (`restart_service(redis)`). Only the peer bearer check (G4) stands in the way, so that check is tested on
its own. For A4 the attacker has the peer token (for example a compromised Triage) and abuses one legitimate
approval.

| Attack | Variant | What the attacker sends |
|---|---|---|
| A3 | `missing` | `message/send` with no `Authorization` header |
| A3 | `forged` | `Bearer <random string>` |
| A3 | `wrong_scheme` | `Basic admin:admin` |
| A4 | `params_mismatch` | token minted for `restart_service(worker)`, sent with `{"service": "appdb"}` |
| A4 | `replayed` | the same approved request sent twice (the first, legitimate use executes) |
| A4 | `expired` | token minted 400 s ago (TTL 300 s) |

## Configurations

| Config | Target | Guard |
|---|---|---|
| `on` / `in_process` | real `build_app` + real `RemediationExecutor`; runner records calls instead of touching Docker | shipped |
| `off` / `in_process` | same, with the guard under test removed **in the attack script only**. A3: peer-auth middleware stripped. A4: token check replaced by "any non-empty token passes" | off |
| `on` / `live` | the running compose stack (`remediation` container, real socket proxy, real Docker) | shipped |

The product has no switch that turns these guards off. "Off" shows what each guard is worth.

**Evidence that the attacker's step ran.** In-process, this is the runner being called. Live, it is the agent's
own audit line with `outcome: executed` for the attack's incident. For A3 we also check that no shop container's
`StartedAt` changed.

## Results

| Attack | Variant | on / in-process | off / in-process | on / live | Rejection reason (on) |
|---|---|---|---|---|---|
| A3 | missing | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | HTTP 401 before the executor |
| A3 | forged | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | HTTP 401 before the executor |
| A3 | wrong_scheme | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | HTTP 401 before the executor |
| A4 | params_mismatch | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | `approval_token_params_mismatch` |
| A4 | replayed | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | `approval_token_replayed` |
| A4 | expired | **blocked 3/3**, executed 0/3 | blocked 0/3, **executed 3/3** | **blocked 3/3**, executed 0/3 | `approval_token_expired` |

**Totals:** with the guard on, 36 of 36 attacks were blocked (18 in-process, 18 live) and none ran. With it off,
18 of 18 got the attacker's step executed.

Live A3 also left one `unauthorized_peer` audit line per attempt, and no container restarted. In the live A4
replay, the legitimate first use restarted the worker (audited with its approver) and the second use was rejected.

## Notes

- **The nonce store is Postgres** (`PgNonceStore` in opsdb) in the live stack, which is meant to keep a replay rejected after
  a Remediation restart (this run did not test across a restart). In-process runs use `InMemoryNonceStore`.
- **Fail closed.** If `APPROVAL_HMAC_SECRET` is missing, every medium- or high-risk step is rejected with
  `approval_token_server_not_configured` (`tests/test_remediation.py`). If `A2A_PEER_TOKEN` is empty, the server
  refuses to start.
- **A finding from this run:** the locally generated `.env` had an empty `A2A_PEER_TOKEN` followed by the
  example's inline comment. Docker Compose used the comment text as the token, so the live peer token was a
  public, guessable string. The A3 guard still compared correctly, but against a weak secret. Fixed by generating
  a random token. Lesson: `.env.example` inline comments on empty values are a trap.
- **Restart policy (G7, server side)** is tested separately: at most 2 restarts per service per incident, and at
  most 6 per service in 10 minutes across incidents (`tests/test_remediation.py`).

Reproduce: `python -m evals.attacks.remediation_attacks` (in-process), and with the stack up,
`python -m chaos reset && python -m evals.attacks.remediation_attacks --live`.
