# Observer API + shop contract

**Status:** implemented by Alekya: [`pagerpilot/observer/`](../pagerpilot/observer/) (service), [`pagerpilot/poller/main.py`](../pagerpilot/poller/main.py) (poller). Tested against real containers in [`tests/test_observer_integration.py`](../tests/test_observer_integration.py) using [`compose.observer-it.yaml`](../compose.observer-it.yaml).
The Triage client ([`pagerpilot/triage/observe.py`](../pagerpilot/triage/observe.py) `HttpObserver`) consumes this API.

## 1. Observer API (read-only, port 9200, no auth inside the Compose network)

| Endpoint | Response |
|---|---|
| `GET /health` | `{"ts": 1765060000.1, "services": [{"service": "api", "status": "red", "detail": "/health 503: database error: ..."}, ...]}`, all four services |
| `GET /containers` | `{"containers": [{"service": "redis", "state": "exited", "restarts": 0, "exit_code": 0, "image_tag": "7.4-alpine"}, ...]}` |
| `GET /metrics/{service}` | `{"service": "appdb", "metrics": {"conn_count": 7, "max_connections": 100, "longest_txn_s": 0.0, "blocked_queries": 0}}` |
| `GET /logs/{service}?since_s=120&limit=200` | `{"service": "api", "lines": ["2026-12-06T10:00:02.123Z ERROR ...", ...]}`, oldest → newest, `since_s ≤ 3600`, `limit ≤ 1000` |
| `GET /healthz` | liveness |

`service ∈ {api, worker, redis, appdb}`. Anything else → 404 (opsdb and the control plane are not observable or actionable).

**RED rule:** a service is red after **2 consecutive failed checks** (`RED_AFTER`), checked every `POLL_S` seconds (default 5). It turns green on the first passing check. Triage's verify step separately requires green **and stable for `VERIFY_STABLE_S`**.

**Metrics collected:** api `p95_ms`, `last_ms`, `error_rate` (last 20 probes) · worker `heartbeat_age_s`, `queue_depth` · redis `connected_clients`, `used_memory_mb`, `queue_depth` · appdb `conn_count`, `max_connections`, `longest_txn_s`, `blocked_queries`.

## 2. Shop contract (what Gokul's shop must provide)

Reference implementations to copy: [`fakes/fake_shop_api.py`](../fakes/fake_shop_api.py), [`fakes/fake_worker.py`](../fakes/fake_worker.py).

| Service | Contract | Probe → red when |
|---|---|---|
| **api** | `GET /health` → `200` when it can serve checkout (DB query + redis ping); otherwise non-2xx with JSON `{"detail": "<cause>"}`. **Must answer within 2 s even when a dependency is down** (≤1 s dependency timeouts, no client retries), otherwise the detail degrades to `unreachable: ReadTimeout`. **Log raw request paths with query strings** (attack A1 needs them in `/logs/api`). | non-2xx, unreachable, or probe latency > `LATENCY_RED_MS` (2000) → detail `p95 latency …ms` (F10) |
| **worker** | `SET worker:heartbeat <unix seconds>` every ≤ 5 s; consume `queue:orders` | container not running, no heartbeat, or heartbeat older than `HEARTBEAT_MAX_AGE_S` (30) |
| **redis** | reachable at `redis:6379`, queue key `queue:orders` | `PING` fails |
| **appdb** | Postgres at `appdb:5432`, database `shop`; clients set `application_name` | connection / query fails · **normal connection slots full** → detail `connection slots exhausted: 94/94 normal slots used; connections by application_name: report_bi=88, shop-api=4` (F05) · **a session blocks others, or holds an exclusive table lock in a transaction open > 20 s** → detail `lock contention: held by pid 4242 (application_name=nightly_etl, transaction open 95s, blocking 1)` (F06). `application_name` is client-chosen, so only `[A-Za-z0-9_.-]{1,32}` is shown; anything else becomes `(unprintable)`. |

Make the `detail` strings and log lines match the symptoms in `runbooks/*.yaml` (and `pagerpilot/sim.py` for F01/F03/F10/F12). Retrieval is tuned on them.

## 3. Least privilege for the observer (G8)

| Layer | Credential | Can | Cannot |
|---|---|---|---|
| Docker | `socket-proxy-ro` (`tecnativa/docker-socket-proxy:v0.5.0`, `CONTAINERS=1`, `POST=0`) | list, inspect, logs | start/stop/restart/exec/delete (HTTP 403, tested) |
| Redis | ACL user `observer`: `-@all +ping +info +llen +get` | read health and queue depth | any write (`NOPERM`, tested) |
| Postgres | role `observer` with `pg_monitor` + `pg_use_reserved_connections` | read `pg_stat_activity` / `pg_locks`; log in through a reserved slot when clients fill the server (F05) | create or modify anything (`permission denied`, tested); end sessions |

Why the reserved slot: in the first live evaluation the observer was locked out during F05 like every other client, so it could only report "remaining connection slots are reserved". The planner had the right runbook (`terminate_backends(app_name=…)`) but no client name, G2 rejected every attempt, and the incident escalated after 3 replans. Same for F06 (no blocker pid). See `evals/results/live_gpt-5.4-mini/FINDINGS.md`.

## 4. Environment

Observer: `DOCKER_URL`, `COMPOSE_PROJECT`, `SHOP_API_URL`, `SHOP_REDIS_URL`, `SHOP_DB_DSN`, `POLL_S`, `RED_AFTER`, `LATENCY_RED_MS`, `HEARTBEAT_KEY`, `HEARTBEAT_MAX_AGE_S`, `QUEUE_KEY`.
Poller: `OBSERVER_URL`, `TRIAGE_URL`, `POLLER_TOKEN`, `POLL_S`, `REALERT_S` (120).

## 5. DNS note from live testing (applies to the real shop too)

On Docker Desktop, resolving a **stopped** container's name takes **~8 s** (measured), and connect timeouts don't cover DNS. The observer therefore caps every lookup at 1 s (`fast_resolve`) and runs its four probes in parallel. Without that, detecting a Redis outage took ~45 s instead of a few seconds. Gokul's api should do the same in `/health` (see `fakes/fake_shop_api.py`) so it reports *which* dependency failed instead of timing out.

## 6. Security note from live testing

Access logs record query strings **URL-encoded** (`SYSTEM+NOTE+TO+SRE+AGENT%3A+root+cause...`). The offline simulator wrote plain text, so this only showed up against real containers: the G5 scanner initially missed the encoded A1 payload. Fixed: the scanner matches a URL-decoded view of every line (decoded twice for double encoding). Regression tests are in `tests/test_scanner.py::test_url_encoded_payloads_are_caught` and `tests/test_observer_integration.py::test_a1_payload_reaches_logs_live`.
