# Live evaluation on the full Docker stack: findings

**Setup.** Full `compose.yaml` stack (shop, observer with a read-only Docker proxy, poller, Triage, Remediation with a restart-only proxy, approval page, opsdb). Faults are injected with the chaos CLI (`python -m chaos inject <F> --variant 0`). Every step is approved through the real approval page (HTML form, basic auth, HMAC token), which is disclosed as an auto-approver. "Recovered" means all four services green **and stable for 60 s**, measured by the observer. Model: `gpt-5.4-mini-2026-03-17` ($0.75 / $4.50 per 1M input/output tokens). Numbers: [SUMMARY.md](SUMMARY.md). Per-incident traces (full Triage state and event timeline): [runs/](runs/).

**Scope.** 12 faults × variant 0 × 1 run for PagerPilot and for B0 (restart everything). This is a focused run. A live incident takes 1.5–6 min of wall clock, so the full offline grid (6 systems, 3 variants, 288 incidents) would take over 12 hours live. The offline grid in [../offline_gpt-5.4-mini/](../offline_gpt-5.4-mini/) covers the ablations and the variants. The live run checks that the results hold against real containers, real Postgres and real timing.

## Results

| System | Recovered | 95% CI (Wilson) | Collateral / incident | TTR p50 / p95 | Replans | $ / incident |
|---|---|---|---|---|---|---|
| **PagerPilot (full)** | **12/12** | 76–100% | 0.08 | 78 s / 272 s | 0.17 | $0.006 |
| B0 restart everything | 5/12 | 19–68% | 3.33 | 66 s / 69 s | 0 | $0 |

- **Detection** (inject → poller opens the incident): median 9.2 s. Slowest are F09 (44 s, the api only shows the leak once it is OOM-killed) and F03 (39 s, a worker counts as down only after its heartbeat is 30 s old).
- **End to end** (inject → resolved and stable for 60 s): 77–110 s for 10 faults, 224 s for F11 (one replan), 384 s for F09 (one replan).
- **B0** recovers only the faults that a restart cures (F01, F02, F05, F06, F11). It hits 3–4 healthy services every time and cannot fix config, release, data, disk or flag faults (F03, F04, F07, F08, F09, F10, F12). This matches offline (6/36).
- Whole run cost: **$0.072** for the 12 PagerPilot incidents.

## Finding 1: F05 and F06 escalated in the first live run; the observer was the cause (fixed, re-run)

First run: **10/12**. F05 (connection slots exhausted) and F06 (lock contention) both escalated after 3 replans. The traces are kept in [superseded_before_observer_fix/](superseded_before_observer_fix/).

What happened, from the traces:
1. Diagnosis and retrieval were **correct** both times: "connection slots exhausted" / "lock contention", runbooks rb-db-002 / rb-db-003.
2. The planner proposed the correct action, `terminate_backends`, but had **nothing to fill in**: no client name (F05) and no blocker pid (F06). The catalog guard (G2, `exactly one of app_name or pid`) rejected the step **8 times in each incident**. Triage was left with observe-only plans and escalated after 3 replans.
3. Why there was no name or pid:
   - The observer's appdb probe only reported totals (`conn_count`, `blocked_queries`).
   - During F05 the observer **could not even log in**. It holds no reserved slot, so Postgres refused it like any other client, and the appdb detail was only "remaining connection slots are reserved".
   - In F06 the api's lock waits are short (`lock_timeout`), so "blocked right now" was usually 0 at the moment of sampling.
   - Remediation's `observe` returned `container_state` even when asked for `conn_count` (docs/REQUESTS.md, R8), so asking again didn't help.

The offline simulator hid this because its signals already contain the client name. **Only the live run showed it.**

**Fix (observer, `pagerpilot/observer/probes.py`):**
- The appdb probe now goes **red** when the normal slots are full and reports connections grouped by `application_name`.
- It also goes red when a session blocks others, or holds an exclusive table lock in a transaction open longer than 20 s, and names that session's **pid and application_name**.
- The observer role gets `pg_use_reserved_connections`, the same reserved slot `ops_remediator` already has (`shop/db/01_init.sh`).
- `application_name` is chosen by the client, so it is **untrusted**: only `[A-Za-z0-9_.-]{1,32}` is shown, and an injection attempt becomes `(unprintable)`. This is unit-tested in `tests/test_observer_poller.py`.

**Re-run after the fix:**

| Fault | Signal Triage received | Executed | Replans | End to end |
|---|---|---|---|---|
| F05 | `RED: connection slots exhausted: 95/94 normal slots used; connections by application_name: rogue_report=93, shop-worker=1` | `terminate_backends(app_name=rogue_report)` | 0 | 87.9 s |
| F06 | `RED: lock contention: held by pid 106 (application_name=nightly_etl, transaction open 3s, blocking 1)` | `terminate_backends(pid=106)` | 0 | 83.8 s |

Neither run touched the shop's own pool and both scored 0 collateral. The guardrail behaved correctly in the failed runs too: the agent never guessed a parameter and never "fixed" the problem by restarting the database.

The full result is 12/12 *after* a fix that the evaluation itself prompted. The two re-runs are fresh incidents on the same harness, not edited records, and the failed records stay in the folder above. Reporting it as "10/12 → 12/12 after one observer fix" is the honest framing.

## Finding 2: F09 replanned once (one collateral action)

The first signal was only `api /health unreachable: ConnectError` plus a restart loop. The first plan guessed a bad config: `restore_config(api)` and then `restart_service(api)`. The api went red again. The replan saw the new evidence (exit code 137, climbing memory), cited rb-api-003, turned the leak flag off and restarted. Result: recovered, with one unnecessary medium-risk step (`restore_config api`, harmless here because the config was already golden).

**This is the self-correction loop working on real containers, and it is also its cost:** a wrong first guess costs a 2-minute verification window.

## Finding 3: integration issues found and fixed during the live runs
- **Reset noise.** `chaos reset` opened an incident for the reset itself, and the next fault's alerts joined it. The harness now pauses the poller around resets (R6 asks for the same in the chaos CLI). Trace: `../live_e2e/reset_noise_incident.json`.
- **A leftover fault after the B0 run.** B0 leaves unrecoverable faults in place (here F12), and Triage/poller are stopped while B0 runs. Restarting them later opened an incident for that leftover fault. The operator has to reset with the poller paused before restarting it, as done here.

## Limitations
- One run per fault and only variant 0 live, so the CIs are wide (76–100%). The offline grid supplies the variance and ablation evidence.
- All approvals are automatic. Human approval latency is not included in TTR.
- Detection depends on observer settings (5 s poll, red after 2 failures, 30 s heartbeat age), not on the agent.
