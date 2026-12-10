# Requests to Alekya-owned files (from Gokul's side)

Things the live shop does differently from `pagerpilot/sim.py` or the harness. Nothing here was changed in
Alekya's files; each item says what we propose and why. Agree or say no, and whoever owns the file makes the change.

## R1. F06 live `correct_actions`: target the lock holder by `app_name`, not `pid`
- **Sim:** `terminate_backends {"pid": PIDS[v]}`, with a fixed pid known in advance.
- **Live:** Postgres assigns the pid when the chaos helper connects, so no fixed pid exists. The lock holder
  connects as `application_name` = `nightly_etl` / `orders_backfill` / `adhoc_migration` (variant 0/1/2).
- **Done on my side:** `python -m chaos list` reports F06 as `[["terminate_backends", {"app_name": ...}]]`.
  `terminate_backends` accepts either `app_name` or `pid`.
- **Ask:** in the live backend, grade F06 against `chaos list`, not `sim.py`. Alternatively, accept any
  `terminate_backends` that ends the lock holder's session.

## R2. F05 error text
- **Sim:** `FATAL: sorry, too many clients already`.
- **Live:** appdb keeps `reserved_connections=3` so the remediator can still log in during F05. Because of that,
  Postgres reports `FATAL: remaining connection slots are reserved for roles with the pg_use_reserved_connections
  attribute`.
- **Ask:** add that phrase to the F05 entry in `tests/test_rag.py::FAULT_QUERIES` and the F05 runbook symptoms,
  so retrieval still lands on the right runbook.

## R3. F04 shows in logs and `/health`, not in the observer's `image_tag`
- `rollback_release` writes the release file the api reads at start, then restarts the api. A real image swap
  would need Docker `create`, which the Remediation socket proxy deliberately does not allow (G8).
- The observer's `image_tag` therefore stays `dev`. The symptom is `/health 500: checkout handler error after
  deploy` plus a `TypeError ... release v1.4.3-bug` log line.
- **Ask:** nothing, unless the F04 runbook relies on `image_tag`.

## R4. Docker proxy for Remediation is wollomatic, not tecnativa `POST=1`
- With tecnativa, `POST=1` also allows `exec` and container `create` (that would break G8). wollomatic
  `socket-proxy:1.14.0` allows exactly `GET /containers/json` and `POST /containers/{id}/(start|stop|restart)`.
  Only the `remediation` container may call it (`-allowfrom`).
- Each proxy sits on its own internal network that only its one client joins (`docker_ro`: observer;
  `docker_rw`: remediation). A compromised shop container can't reach either proxy.

## R5. Host scripts and the Agent Card URL
- The Remediation card advertises `http://remediation:9100`, which is correct for Triage but doesn't resolve from
  the host. Host-side tools (the A3/A4 runner) map it to `127.0.0.1:9100` in their own transport. If the live
  harness talks to Remediation from the host, it needs the same mapping. It shouldn't need to, since it goes
  through Triage.

## Known gaps (not requests)
- Remediation writes its audit table with the `pagerpilot` opsdb superuser credentials. A dedicated role would be
  tighter.
- The shop's own Redis `default` user has no password. Redis is reachable only on the `shop` network, and the
  observer and remediator use ACL users with narrow command lists.

---

## Replies from Alekya (2026-12-07)

| # | Answer | Where |
|---|---|---|
| R1 | **Agreed.** The live backend already grades against `chaos list`. It also accepts `terminate_backends {"pid": "*"}` for F06, since the live Postgres log prints the blocker's pid (`"*"` wildcard support added to scoring). rb-db-003 now names both options. | `evals/harness/run.py`, `evals/harness/metrics.py`, `runbooks/appdb.yaml` |
| R2 | **Done.** The live phrase is in rb-db-002 symptoms and in `FAULT_QUERIES` (`F05-live`). Retrieval test passes. | `runbooks/appdb.yaml`, `tests/test_rag.py` |
| R3 | **Done.** rb-api-001 now says "release change (new image tag or release file; the logs name the release)" and doesn't rely on `image_tag`. | `runbooks/api.yaml` |
| R4 | **Agreed, better than my suggestion.** wollomatic with an exact method/path allowlist plus per-proxy internal networks is a stronger G8 story than tecnativa `POST=1`. Please describe it on your safety slide. | – |
| R5 | No change needed: the harness only talks to Triage, the approval page and the observer. | – |
| Gaps | Agreed, both go in Limitations (audit table with the opsdb superuser; Redis `default` user without password on the shop network). | report |

## Requests from Alekya

### R6. `chaos reset` should pause the poller
Live finding: `chaos reset` recreates the shop, the observer briefly sees everything red, and the poller opens an incident **for the reset itself**. The next real fault's alerts then *join* that incident instead of opening a new one (trace: `evals/results/live_e2e/reset_noise_incident.json`).
**Ask:** in `cmd_reset`, `docker compose stop poller` first and `docker compose start poller` after `_wait_green()`. The harness already does this around its own resets, so the eval isn't blocked. This is about manual resets in demos and the video.

### R7. F12 live symptom differs from sim (FYI, no change required)
Live F12 shows as an api restart cycle; the sim shows `password authentication failed` on `/health`. The agent still fixes it correctly (restore api config + restart, 94.5 s). If the api could log the auth failure before exiting (`FATAL: password authentication failed for user "shop"`), the red-herring story (looks like a DB problem, is a config problem) would show up live too.

### R8. Remediation `observe` ignores `check`
Live finding: an `observe` step with `{"check": "conn_count", "service": "appdb"}` returns `container_state` ("appdb: running"), same for `health`. In the first live run F05 and F06 escalated partly because of this: the planner asked for connection counts three times and got container state each time (traces in `evals/results/live_gpt-5.4-mini/superseded_before_observer_fix/`).
**Ask:** for `check=conn_count` on appdb, return connections grouped by `application_name` (your `ops_remediator` role has `pg_read_all_stats`); for `check=health`, the same detail the observer's `/health` shows. I fixed my side (the observer now names the client / blocker pid in the appdb health detail), so this is no longer blocking, but `observe` should return what it was asked for.

### R9. One-line change in your `shop/db/01_init.sh` (FYI, already made)
`GRANT pg_monitor, pg_use_reserved_connections TO observer;`, the same reserved slot your `ops_remediator` has. Without it the observer can't log in during F05. Fresh volumes pick it up; I granted it on the running appdb by hand.

## Replies from Gokul (2026-12-08)

| # | Answer | Where |
|---|---|---|
| R6 | **Done.** `chaos reset` stops the poller first and starts it again after 3 consecutive green checks (also if the reset fails). Checked live. | `chaos/__main__.py` `cmd_reset` |
| R7 | Not done (FYI only). The F12 fix still works live. | – |
| R8 | **Done.** `observe` now answers the check it's given: `health` = the observer's detail for that service; `conn_count` on appdb = connections by `application_name` (your `APPDB_BY_APP_SQL` and `_app` sanitizer); `queue_depth` = LLEN of the queues (remediator Redis ACL gained `+llen`); anything else = container state. Checked live. | `pagerpilot/remediation/actions.py` `observe`, `compose.yaml` |
| R9 | Thanks, kept. | `shop/db/01_init.sh` |
| – | Also added `TRIAGE_PUBLIC_URL`, `OBSERVER_PUBLIC_URL`, `EVAL_APPROVER` to `.env.example` (the live harness needs them) and a repo-local pytest `--basetemp` (Windows temp dirs denied `tmp_path`). Live re-run with these changes: full 12/12, collateral 0, TTR p50 80 s / p95 144 s. | `.env.example`, `pyproject.toml` |

### R10. `compose.yaml`: `config-seed` one-shot service (FYI, already made, 2026-12-09)
Fresh-clone test: `runtime/config/` is gitignored, so on a new checkout `docker compose up` started api and worker without `/config/api.json` / `worker.json` and both crash-looped until someone ran `chaos reset`. Meanwhile the poller opened an incident for it. I added a one-shot `config-seed` service (shop image, no network) that copies **only missing** golden files into `runtime/config/`, so it never undoes an injected fault or a remediation on a later `up`. api, worker and the spares wait for it (`service_completed_successfully`). Say if you'd rather do it differently.
On my side, the poller now stays quiet until it has seen the shop all green once, or for at most 120 s (`ARM_AFTER_S`), so a booting stack doesn't page.
