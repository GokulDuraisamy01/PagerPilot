# Fresh-clone check (2026-12-09)

**Question.** Does the product work for someone who has only the repository and the README?

**Setup.**
- Cloned `alekya/foundation` from GitHub into an empty folder (commit `6cc23d8`, later fast-forwarded to `33772de`, Gokul's R6/R8).
- Added only `.env` and a local port override.
- Built both images and started all 12 services with **empty volumes**, so `shop/db/01_init.sh` and the opsdb schema ran from scratch.
- Then ran the live harness: chaos inject → poller → Triage → approval page (HMAC token) → Remediation over A2A → observer green for 60 s.
- Project name `ppfresh` so the old stack's volumes were untouched. Model `gpt-5.4-mini`.

## 1. First start was broken (fixed)

| What | Why | Fix |
|---|---|---|
| api and worker crash-looped (`FileNotFoundError: /config/api.json`) | `runtime/config/` is gitignored; only `chaos reset` created it, and the README runs that after `up` | One-shot `config-seed` service in `compose.yaml` copies **missing** golden files only (never undoes a fault or a fix); api/worker wait for it |
| Poller opened an incident (`worker red: container missing`) seconds after `up` | It paged on containers that hadn't started yet | Poller arms after the first all-green check, or after 120 s if the shop never goes green (`pagerpilot/poller/main.py`, 2 tests) |

After both fixes, a cold start from empty volumes reached all green, logged `armed (shop green)` and opened **no** incident. Detection after a fault stayed about 10 s.

## 2. Live runs

| Folder | Code | Fault | Outcome | Executed | End to end (inject → green 60 s) |
|---|---|---|---|---|---|
| [1_before_gokul_merge](1_before_gokul_merge/) | `6cc23d8` + fixes in §1 | F01 | resolved | `restart_service(redis)` | 82.4 s |
| | | F05 | resolved | `terminate_backends(app_name=rogue_report)` | 84.2 s |
| | | F12 | resolved | `restore_config(api)`, `restart_service(api)` | 92.5 s |
| [2_combined_code](2_combined_code/) | `33772de` + fixes in §1 | F05 | resolved | `observe(conn_count)`, `terminate_backends(app_name=rogue_report)` | 87.8 s |
| | | **F06** | **escalated** | observe only (8 `terminate_backends` steps rejected by G2) | – |
| | | F09 | resolved, 0 replans | `observe`, `set_chaos_flag(leak off)`, `restart_service(api)` | 252.9 s |
| [3_after_planner_fix](3_after_planner_fix/) | + planner fix (§3) | F06 v0 | resolved | `terminate_backends(pid=121)` | 90.2 s |
| | | F06 v1 | resolved | `terminate_backends(pid=125)` | 86.1 s |
| | | F06 v2 | resolved | `terminate_backends(pid=141)` | 86.2 s |

**8/9 recovered, 0 collateral.** F09 this time read the OOM evidence on the first plan, with no wrong first guess.

Gokul's R8 works live. `observe(conn_count)` on appdb returned `4/100 connections; by application_name: nightly_etl=1, shop-api=1, shop-worker=1`, and `observe(health)` returned the observer's detail with the blocker's pid.

## 3. F06 escalated: the guard hid its reason from the model (fixed)

The signals were right from the first second:

`appdb red: lock contention: held by pid 130 (application_name=nightly_etl, …)`

The planner proposed `terminate_backends` in every round, and G2 rejected it every time. The retry prompt told the model only `invalid_params 1 validation error for PlanStep`. That is the first line of the pydantic error, and the actual reason is on the next line. The model repeated the same mistake 8 times, then Triage escalated after 3 replans (safe: nothing was executed). The rejected params were not recorded either.

Testing the two likely mistakes against the contract shows that both carry a clear reason on line 2:
- `{"app_name": "nightly_etl", "pid": 130}` → "exactly one of app_name or pid"
- `{"pid": 130, "service": "appdb"}` → "service: Extra inputs are not permitted"

**Fix:**
- `pagerpilot/triage/planner.py` `_error_detail`: each field error plus the params the model sent go into the retry prompt and the `guard_block` event.
- `catalog_text` shows the param model's rule: `terminate_backends(...) [exactly ONE of app_name or pid, never both; no other keys]`.
- Regression test: `tests/test_triage_graph.py::test_invalid_params_retry_tells_the_model_why`.

**Re-run:** F06 v0/v1/v2 3/3 on the first plan with zero guard rejections. Stating the rule in the catalog was enough. The better feedback covers the next mistake of this kind.

**Lesson.** One success per fault in the main run (12/12) did not mean F06 was reliable. Since the observer fix, F06 has 4 recoveries in 5 live attempts.
