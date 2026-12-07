# Live end-to-end runs on the full Docker stack (2026-12-07)

Full `compose.yaml` stack (shop, observer + read-only proxy, poller, Triage, Remediation + restart-only proxy, approval page, opsdb). Faults injected with Gokul's chaos CLI. **Every approval was clicked through the approval web page** (HTML form, basic auth, real HMAC token). Recovery = all four services green and stable for 60 s. Model `gpt-5.4-mini-2026-03-17`. Traces: the JSON files in this folder (Triage `GET /incidents/{id}`: state + full event timeline).

| Fault | Detection | Approvals | What happened | Replans | End-to-end (inject → resolved) | LLM calls / tokens |
|---|---|---|---|---|---|---|
| **F01** Redis stopped | 9.1 s | 1 (`restart_service redis`, medium) | Recalled the earlier Redis incident from memory → restart redis → green 60 s | 0 | **112.5 s** | 2 / 5,061 |
| **F12** api config (DB password) | 6.2 s | 2 (`restore_config api`, `restart_service api`) | Live symptom is an api restart cycle; agent picked the config runbook (rb-api-005), not the database | 0 | **94.5 s** | 4 / 6,410 |
| **F11** cascade | 11.1 s | 2 (`restart_service redis`, then `restart_service worker`) | Redis fixed but worker still red → **replan** from new evidence ("stale Redis connection after recovery", cites rb-redis-003) → worker restart → green | **1** | **218.4 s** | 4 / 8,982 |

## Integration finding: resets opened a false incident (fixed in the harness)

The first attempt (`reset_noise_incident.json`): `chaos reset` recreates the shop containers, the observer briefly sees all four services red (DNS timeouts), and the poller opened an incident **for the reset itself**. When F01 was injected 30 s later, the poller's alerts **joined that open incident** (`"created": false`), so no new incident appeared. The stale incident did recover correctly (observe-only plan → replan → restart redis → resolved), but it mixed maintenance with a real fault.
- **Fix (harness):** `LiveBackend` stops the poller before `chaos reset` and starts it again after the shop is green (`evals/harness/backends.py`, tested in `tests/test_harness.py`).
- **Request to Gokul:** do the same inside `chaos reset`, so manual resets during demos can't open incidents either (docs/REQUESTS.md, R6).
