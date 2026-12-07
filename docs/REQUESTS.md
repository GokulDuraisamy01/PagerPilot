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
