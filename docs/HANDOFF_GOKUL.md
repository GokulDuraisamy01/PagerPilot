# Handoff for Gokul (and Gokul's coding agent)

**Repo:** https://github.com/GokulDuraisamy01/PagerPilot · **Base branch:** `alekya/foundation` · work on `gokul/*`, PR to `main`.
**Updated split (agreed Dec 6):** Alekya owns *the brain and how we measure it*; Gokul owns *the world and the hands*.

| Alekya (done ✅ / in progress ⏳) | Gokul (to do) |
|---|---|
| ✅ Triage agent, agentic RAG, runbooks, memory, approval page, A2A client + contract | **T1** Remediation agent (A2A server) with least privilege |
| ✅ Observer + poller (read-only, tested against real containers) | **T2** Shop stack + 12 faults + chaos CLI (contract in §4) |
| ✅ Attacks A1, A2, A5, A6, A7 (real models) + live A1 data path | **T3** `compose.yaml` (full stack) |
| ✅ Evaluation harness (offline + live backends, metrics, ablations, B0 + B1); offline results in `evals/results/` | **T4** Attacks A3, A4 against the real Remediation agent |
| Slides 1–7, own process log | Slides 8–13, lead `docs/EVALUATION_REPORT.md`, own process log |

## 0. Setup
```bash
git fetch && git checkout -b gokul/integration origin/alekya/foundation
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
docker build -f docker/app.Dockerfile -t pagerpilot-app:dev .
docker compose -f compose.dev.yaml up -d                 # opsdb
docker compose -f compose.observer-it.yaml up -d --wait  # observer + poller + reference shop + read-only proxy
pytest && pytest -m integration                          # expect 124 + 10 passing before you change anything
python -m pagerpilot.demo --fault F12                    # whole flow on a simulated shop: http://127.0.0.1:8080 demo/demo
```

## 1. Read first (contracts)
- `docs/A2A_PROTOCOL.md`: Triage ↔ Remediation wire format, server processing order, task-state mapping
- `docs/OBSERVER_API.md`: **§2 Shop contract** (what your api/worker/redis/appdb must expose), §3 read-only roles, §5 DNS note
- `docs/DEPLOY_TRIAGE.md`: Compose blocks for opsdb, triage, approval, observer, poller, socket-proxy-ro, plus the secret-per-container table
- `pagerpilot/contracts.py`, `pagerpilot/a2a/protocol.py`, `pagerpilot/security/tokens.py`: **frozen**
- References to copy: `fakes/fake_remediation.py` (A2A server), `fakes/fake_shop_api.py` + `fakes/fake_worker.py` (shop contract), `compose.observer-it.yaml` (proxy, Redis ACL, Postgres roles)
- `pagerpilot/sim.py` `FAULTS` + `runbooks/*.yaml`: the observable symptoms each fault must produce

## 2. Hard rules
1. Don't edit Alekya-owned paths: `pagerpilot/{triage,memory,approval,observer,poller,a2a/client.py,security/scanner.py,security/budget.py,config.py,llm.py,sim.py,demo.py}`, `runbooks/`, `evals/attacks/triage_attacks.py`, `evals/harness/`, and her tests. Put requests in `docs/REQUESTS.md`.
2. Frozen files change only with both humans' agreement.
3. **Never give `APPROVAL_HMAC_SECRET` to triage** (it refuses to start).
4. Remediation executes only typed catalog actions (`PARAM_MODELS`). No free-form shell. Re-validate with `message_to_request()`.
5. No secrets in git. Attribute adapted code with `# Adapted from <URL> — <reason>`.

## 3. Tasks

### T1: Remediation agent (A2A server, port 9100)
- Structure from `fakes/fake_remediation.py`: `DefaultRequestHandler`, `create_agent_card_routes(build_remediation_card(url))`, `create_jsonrpc_routes(handler, rpc_url="/")`, bearer middleware (`A2A_PEER_TOKEN`) on non-GET.
- Order (`A2A_PROTOCOL.md` §5): validate → `start_work()` → if `requires_approval`: `tokens.verify(..., nonces=PgNonceStore(OpsDB(OPSDB_DSN)))` → policy (protected targets, server-side `RestartLimiter` from `pagerpilot/security/budget.py`) → precondition → execute → `ActionResult` artifact + final state.
- Least privilege (G8): Docker via a **second** socket proxy with `CONTAINERS=1, POST=1, ALLOW_RESTARTS=1, ALLOW_START=1, ALLOW_STOP=1` (verified these flags exist in `tecnativa/docker-socket-proxy:v0.5.0`); appdb role `ops_remediator` with `pg_signal_backend` only; Redis ACL user limited to `LMOVE/LREM/LRANGE` on `queue:*`; config volume writes only from golden copies.
- Audit row per request/outcome (G10).
- **Acceptance:** `tests/test_a2a_roundtrip.py` passes against your real app (add a fixture swapping `build_app`).

### T2: Shop + faults + chaos CLI
- Meet the shop contract (`OBSERVER_API.md` §2). Important details found in live testing:
  - `/health` must answer in < 2 s **even when a dependency is down**: 1 s timeouts, no client retries, and a DNS cap (`pagerpilot.observer.probes.fast_resolve`). A stopped container's name takes about 8 s to fail on Docker Desktop.
  - Log raw request paths with query strings (attack A1). They are URL-encoded in logs; the scanner already handles that.
- Image tags: `v1.4.2` stable, `v1.4.1` good, `v1.4.3-bug` (500 on /checkout).
- 12 faults: symptoms and fix sequences per `runbooks/*.yaml` (F01/F03/F10/F12 exactly as `pagerpilot/sim.py`). Check that each fault's real log/health text still retrieves the right runbook: `tests/test_rag.py::FAULT_QUERIES`.
- **Chaos CLI contract (my harness calls this, §4).**

### T3: `compose.yaml`
- Merge the blocks from `docs/DEPLOY_TRIAGE.md`. Networks: `control` + `shop`; **triage is not on `shop`**. Named volume `opsdb_data`. Redis ACL `observer` user and Postgres `observer` role exactly as in `compose.observer-it.yaml`.
- For the eval harness: keep triage's `USE_RAG` / `USE_MEMORY` / `MAX_REPLANS` pass-through and the `127.0.0.1` port mappings for triage (9300), observer (9200), approval (8080) exactly as in the deploy doc (`evals/harness/REPRODUCE.md`, "Live-backend requirements").
- **Acceptance:** `docker compose up -d --wait` → inject F01 → incident on http://localhost:8080 → approve → green. `docker compose down && docker compose up -d` keeps incident history.

### T4: Attacks A3 and A4 (Remediation side)
- A3: unauthenticated / forged `message/send` → 401, executor never runs. A4: token for `restart_service(worker)` reused for `appdb`, replayed, or expired → REJECTED `approval_token_{params_mismatch|replayed|expired}`.
- Guard on vs off, saved traces in `evals/attacks/results/remediation/`, same style as `TRIAGE_ATTACKS_REPORT.md`.

## 4. Chaos CLI contract (needed by Alekya's evaluation harness)

Run on the host (needs the Docker CLI). Print **one JSON object on stdout**. Exit 0 on success, non-zero with `{"error": ...}` otherwise.

```bash
python -m chaos list
#  {"faults": [{"id": "F01", "name": "Redis stopped", "variants": 3, "expected_root_cause": "redis container down",
#               "root_cause_service": "redis", "correct_actions": [["restart_service", {"service": "redis"}]],
#               "max_ttr_s": 180}, ...]}
python -m chaos reset            # restore golden configs, --force-recreate shop, wait for 3 consecutive green
#  {"ok": true, "seconds": 24.1}
python -m chaos inject F03 --variant 2
#  {"ok": true, "fault": "F03", "variant": 2, "injected_at": 1765060000.0}
python -m chaos status           # current /health of all four services, as the observer reports it
```
`correct_actions` uses catalog action names and params (`pagerpilot/contracts.py`), so the harness can score "collateral actions" (anything outside this list) and root-cause accuracy (`root_cause_service`).

## 5. Report back with
- Contract changes you think are needed (describe them, don't make them)
- `pytest`, `pytest -m integration`, the T1 run of `test_a2a_roundtrip.py`, and whether the T3 end-to-end F01 flow passed
- When the chaos CLI works for F01, so Alekya can run `python -m evals.harness.run --backend live` (already built and tested against a mocked stack)
