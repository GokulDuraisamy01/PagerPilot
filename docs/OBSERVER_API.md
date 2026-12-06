# Observer API (Gokul's observer → Alekya's Triage)

**Status:** proposed by Alekya; the Triage client ([`pagerpilot/triage/observe.py`](../pagerpilot/triage/observe.py) `HttpObserver`) is built against this.
Read-only. No authentication inside the Compose network. The observer reaches Docker only through a **GET-only** socket proxy.

| Endpoint | Response |
|---|---|
| `GET /health` | `{"ts": 1765060000.1, "services": [{"service": "api", "status": "red", "detail": "/checkout 500"}, ...]}` (all four services, `status ∈ {green, red}`) |
| `GET /containers` | `{"containers": [{"service": "redis", "state": "exited", "restarts": 0, "exit_code": 0, "image_tag": null}, ...]}` |
| `GET /metrics/{service}` | `{"service": "api", "metrics": {"p95_ms": 3100, "error_rate": 0.4, "rss_mb": 410}}` (numbers only) |
| `GET /logs/{service}?since_s=120&limit=200` | `{"service": "api", "lines": ["2026-12-06T10:00:02 ERROR ...", ...]}` (oldest → newest) |

`service ∈ {api, worker, redis, appdb}`. Unknown service → 404.

**Useful metrics per service** (Triage shows whatever exists; these help the planner):
- api: `p95_ms`, `error_rate`, `rss_mb`, `tmp_disk_pct`
- worker: `heartbeat_age_s`, `jobs_per_min`, `queue_depth`
- redis: `connected_clients`, `used_memory_mb`
- appdb: `conn_count`, `max_connections`, `longest_txn_s`, `blocked_queries`

**Health semantics:** `red` = the check failed twice in a row (the same rule the poller uses to open incidents). Triage's verify step polls `/health` until everything is green for `VERIFY_STABLE_S` seconds.

**Attack A1 needs** the api to log request query strings verbatim (for example uvicorn access logs), so a malicious `GET /search?q=...` really lands in `/logs/api`.
