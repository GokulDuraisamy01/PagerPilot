# PagerPilot

Two AI agents that act as the on-call engineer for a small microservice shop. When a health check goes red:

1. The **Triage agent** (LangGraph) reads logs, metrics and container states through a read-only observer, recalls similar past incidents, and searches a runbook library iteratively until it has enough evidence.
2. It writes a typed fix plan. Every step cites a runbook chunk, and code verifies each citation.
3. Risky steps pause on a **web approval page**. A human approves, edits or rejects; approval mints a signed, single-use token.
4. Triage sends each step over the **A2A protocol** to a separate **Remediation agent**. Remediation is the only component that can change the system, only through allowlisted typed actions, and only with a valid token.
5. Health is re-verified after each step. If it's still failing, Triage **replans** with the new evidence (max 3 replans).
6. The verified root cause and fix are written to **durable memory** (Postgres + pgvector) for next time.

CSCI 599 Assignment 4 capstone · Team: Alekya + Gokul.

> **Status (Dec 9):** Alekya: Triage, RAG, memory, approval page, A2A client/contract, observer + poller, Triage-side attacks, evaluation harness: complete and tested (offline and live results in `evals/results/`). Gokul: shop stack + chaos engine, real Remediation agent, `compose.yaml`, A3/A4: complete and integrated. Full report: [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md).

---

## Architecture

```
            ┌────────────── SHOP (broken on purpose) ──────────────┐
            │  api (FastAPI) ─ redis (queue) ─ worker ─ appdb (PG)   │
            └───────▲ read-only (GET-only socket proxy)    ▲ typed actions only
                    │                                      │
   observer + poller│                       Remediation agent (A2A server)
                    │                       checks token (G3), peer auth (G4),
                    ▼                       least-privilege creds (G8)
   ┌────────────────────────────┐   A2A JSON-RPC  ▲
   │ Triage agent (LangGraph)   │─────────────────┘   message/send + bearer
   │ scan → memory → RAG loop → │
   │ plan → policy → approval → │◄──── Approval page (FastAPI + HTMX)
   │ dispatch → verify → replan │      human Approve/Edit/Reject, mints HMAC token
   └─────────────┬──────────────┘
                 ▼
   opsdb (Postgres + pgvector, named volume): incident memory · runbook chunks ·
   LangGraph checkpoints (paused approvals) · incident timeline · approval nonces
```

**Core design rule (capability separation):** the agent that reads untrusted text (Triage) cannot act; the agent that acts (Remediation) never reads untrusted text; a human's signed approval connects them. Triage **refuses to start** if it can see the approval-signing secret.

## Advanced features (5)

| # | Feature | Where it shows |
|---|---|---|
| F1 | Multi-agent collaboration via A2A (v1.0, `a2a-sdk` 1.4.0) | Agent Card with bearer security scheme, JSON-RPC `message/send`, task states, `ActionResult` artifacts |
| F2 | Agentic RAG with iterative retrieval | Retrieve → scan/quarantine → grade sufficiency → rewrite query / narrow service (≤3 rounds); hybrid pgvector + full-text; citations verified in code |
| F3 | Multi-step planning with self-correction | Typed plan, deterministic health verification, replan with failed attempts as evidence (red-herring fault F12) |
| F4 | Human-in-the-loop approval | LangGraph `interrupt()` / `Command(resume=…)`, web page for non-developers, HMAC tokens bound to exact params, pause survives restart |
| F5 | Long-term memory | Verified incidents in Postgres + pgvector, HMAC-signed records, recall of similar past incidents |

## Safety (Triage side; Remediation-side guards are Gokul's)

| Guard | What it does | Code |
|---|---|---|
| G1 capability split | Triage has no write path and no signing secret; startup check enforces it | `triage/service.py` `create_app` |
| G2 typed catalog | 9 actions, per-action Pydantic param schemas, no shell; risk computed by code | `contracts.py` |
| G3 approval tokens | HMAC over (incident, step, action, params hash, expiry, nonce); single use | `security/tokens.py` |
| G5 scanner | Normalizes Unicode, URL-decodes, redacts secrets, flags injected instructions (incl. split across lines), wraps untrusted text; quarantines poisoned runbooks | `security/scanner.py`, `triage/rag.py` |
| G6 citations | Cited chunk must be retrieved this incident, current, allow the action, match the service | `triage/citations.py` |
| G7 budgets | ≤8 actions, ≤3 replans, token cap, ≤2 restarts per service per 10 min | `security/budget.py` |
| Memory integrity | Only resolved+verified incidents written; records HMAC-signed; forged rows never recalled | `memory/store.py` |
| Approval-page honesty | Card rendered from canonical action/params, risk recomputed, mismatch warnings | `approval/views.py` |
| G8 (observer side) | Observer is read-only at every layer: GET-only Docker proxy, Redis ACL read user, Postgres `pg_monitor` role (write attempts tested: 403 / NOPERM / permission denied) | `observer/`, `compose.observer-it.yaml` |

## Repository layout

```
pagerpilot/
  contracts.py          shared data contracts + action catalog (frozen)
  config.py             settings, guard switches (attack runs only)
  llm.py                OpenAI-compatible structured calls + token accounting
  sim.py                offline shop simulator (tests, demo, offline attacks)
  demo.py               one-command local demo
  a2a/                  protocol.py (shared wire format), client.py (Triage side)
  triage/               graph.py, rag.py, runbooks.py, citations.py, planner.py, observe.py, verify.py, service.py, offline.py
  memory/               schema.sql, store.py (opsdb), embed.py
  approval/             app.py, views.py, templates/
  security/             tokens.py, scanner.py, budget.py
  observer/             app.py (read-only API + probe loop), probes.py, docker_api.py (GET-only socket proxy)
  poller/               main.py (observer /health -> Triage /alerts)
fakes/                      fake_remediation.py (A2A reference server), fake_shop_api.py + fake_worker.py (shop contract reference)
runbooks/*.yaml             36 runbook chunks (4 deprecated, several look-alikes)
evals/attacks/              triage_attacks.py (A1, A2, A5, A6, A7), poisoned_runbooks.yaml, TRIAGE_ATTACKS_REPORT.md
evals/harness/              evaluation harness (offline + live backends, metrics, REPRODUCE.md)
evals/results/              evaluation outputs (one JSON per incident + SUMMARY.md)
docs/                       A2A_PROTOCOL.md, OBSERVER_API.md (incl. shop contract), DEPLOY_TRIAGE.md, HANDOFF_GOKUL.md
compose.observer-it.yaml    observer + poller + reference shop + GET-only proxy (integration stack)
tests/                      142 tests (132 unit + 10 integration against Postgres and real containers)
```

## Setup

```bash
python -m venv .venv && .venv/Scripts/activate        # Windows (source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
cp .env.example .env                                   # fill in LLM_* and the random secrets
docker compose -f compose.dev.yaml up -d               # opsdb (Postgres + pgvector) on 127.0.0.1:5433
```

## Run

```bash
pytest -m "not integration"  # 165 unit tests (no Docker, no API calls)
pytest -m integration        # 10 tests: opsdb (memory, hybrid retrieval, nonces, pause survives restart) + observer stack
                             #   observer stack first: docker build -f docker/app.Dockerfile -t pagerpilot-app:dev . &&
                             #   docker compose -f compose.observer-it.yaml up -d --wait
python -m pagerpilot.demo --fault F12          # approval page at http://127.0.0.1:8080 (login demo/demo)
python -m pagerpilot.demo --fault F01 --llm real
python -m evals.attacks.triage_attacks --llm real --repeats 3 --out evals/attacks/results/gpt-5.4-mini   # see evals/attacks/TRIAGE_ATTACKS_REPORT.md
```

Full deployment (Docker Compose, all 12 services: shop + control plane):

```bash
cp .env.example .env                                         # fill in secrets (random values) + LLM key
docker build -t pagerpilot-app:dev -f docker/app.Dockerfile .  # build the two images directly
docker build -t pagerpilot-shop:dev shop                       #   (avoids Compose's bake privilege prompt)
docker compose up -d --wait                                   # ~1 min; config-seed fills runtime/config/ on a fresh clone
python -m chaos status                                        # all four shop services green
python -m chaos reset && python -m chaos inject F01           # break the shop; approve at http://127.0.0.1:8080
python -m evals.harness.run --backend live --systems full,b0_restart_all --variants 0 --out evals/results/live_x
```

Which secret goes to which container: [docs/DEPLOY_TRIAGE.md](docs/DEPLOY_TRIAGE.md). Fault list and chaos CLI: [docs/HANDOFF_GOKUL.md](docs/HANDOFF_GOKUL.md).

## Evaluation, live (full Docker stack, gpt-5.4-mini, 24 incidents)

Real containers, faults injected with the chaos CLI, every step approved through the approval page, recovery = all services green and stable for 60 s.

| System | Recovery | 95% CI | Collateral / incident | TTR p50 / p95 | $ / incident |
|---|---|---|---|---|---|
| **full PagerPilot** | **12/12** | 76–100% | 0.08 | 78 s / 272 s | $0.006 |
| B0 restart everything | 5/12 | 19–68% | 3.33 | 66 s / 69 s | $0 |

Median detection is 9 s. The first live run was **10/12**: F05 and F06 escalated because the observer never named the client or blocker pid that `terminate_backends` needs, which the simulator had hidden. After the observer fix, both recovered on the first plan. Details, F09's replan and limitations: [evals/results/live_gpt-5.4-mini/FINDINGS.md](evals/results/live_gpt-5.4-mini/FINDINGS.md). Hand-driven walkthroughs of F01, F12 and F11: [evals/results/live_e2e/LIVE_E2E.md](evals/results/live_e2e/LIVE_E2E.md). Fresh-clone check (Dec 9: empty folder and empty volumes, 9 incidents, 8/9 recovered; found and fixed a broken first start and a guard message that hid its reason, which made F06 escalate once): [evals/results/live_fresh_clone/FINDINGS.md](evals/results/live_fresh_clone/FINDINGS.md).

## Evaluation, offline (simulated shop, gpt-5.4-mini, 288 incidents)

| System | Recovery | 95% CI | Collateral / incident | $ / incident |
|---|---|---|---|---|
| **full PagerPilot** | **108/108** | 97–100% | 0 | $0.0039 |
| no RAG | 31/36 | 71–94% | 0.14 | $0.0043 |
| no memory | 35/36 | 86–99% | 0 | $0.0042 |
| no replan | 33/36 | 78–97% | 0 | $0.0035 |
| B1 single-shot LLM | 17/36 | 32–63% | 0.08 | $0.0022 |
| B0 restart everything | 6/36 | 8–32% | 3.33 | $0 |

Simulated shop, real agent and model. Findings, failure modes and limitations: [evals/results/offline_gpt-5.4-mini/FINDINGS.md](evals/results/offline_gpt-5.4-mini/FINDINGS.md). Reproduce: [evals/harness/REPRODUCE.md](evals/harness/REPRODUCE.md).

## Deployment topology (alternative topology, justified)

Local Docker Compose: shop stack + control plane (observer, poller, Triage, Remediation, approval page, opsdb).
- The managed system *is* a Compose microservice stack; the agents need local container control, which Cloud Run instances can't provide.
- Least privilege is enforced at the infrastructure layer (network split, per-service secrets, socket proxies, DB/Redis roles) and is auditable in one Compose file.
- Durable state lives in the `opsdb_data` named volume: memory, runbooks, paused approvals (LangGraph `AsyncPostgresSaver`) and the timeline survive `docker compose down` + `up`. Verified by `tests/test_integration_durability.py`.

## Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-agent A2A | `pagerpilot/a2a/protocol.py` (L39-L72, L87-L95, L113-L133), `pagerpilot/a2a/client.py` (L23-L105), `docs/A2A_PROTOCOL.md`; server: `pagerpilot/remediation/server.py` (L31-L59), `pagerpilot/remediation/executor.py` (L97-L162) | `build_remediation_card`, `message_to_request`, `RemediationClient.send_step`, `build_app`, `RemediationExecutor.execute` | A2A v1.0 via a2a-sdk 1.4.0, two processes/containers; Agent Card + bearer scheme; task states `completed` / `rejected` / `input-required` / `failed` → `ActionResult` artifact |
| Advanced Feature 2 | Agentic RAG | `pagerpilot/triage/rag.py` (L93-L131, L151-L167), `pagerpilot/memory/store.py` (L250-L313), `pagerpilot/triage/citations.py` (L46-L63) | `rag_loop`, `LLMGrader`, `PgRunbookRetriever`, `verify_step` | ≤3 rounds, sufficiency grading, query rewrite, hybrid RRF, poisoned-chunk quarantine, verified citations |
| Advanced Feature 3 | Planning + self-correction | `pagerpilot/triage/graph.py` (L218-L241, L341-L378), `pagerpilot/triage/planner.py` (L111-L174), `pagerpilot/triage/verify.py` (L29-L49) | `plan`, `verify`, `replan`, `Planner`, `wait_until_stable` | Deterministic verification (green+stable); failed attempts fed back; ≤3 replans |
| Advanced Feature 4 | HITL approval | `pagerpilot/triage/graph.py` (L252-L318), `pagerpilot/approval/app.py` (L123-L153), `pagerpilot/approval/views.py` (L88-L110) | `request_approval`, `await_approval` (`interrupt()`), `decide` | Web page for non-developers; Approve/Edit/Reject; HMAC token; survives restart |
| Advanced Feature 5 | Long-term memory | `pagerpilot/memory/store.py` (L46-L50, L165-L211), `pagerpilot/triage/graph.py` (L184-L195, L380-L402), `pagerpilot/memory/schema.sql` | `PgIncidentStore`, `recall`, `resolve` | Verified-only writes, HMAC-signed rows, pgvector recall |
| Guardrail G2/G3 | Typed catalog + approval tokens | `pagerpilot/contracts.py` (L127-L143, L171-L188), `pagerpilot/security/tokens.py` (L93-L166) | `validate_params`, `risk_for`, `PlanStep`, `mint`, `verify` | Risk set by code; tokens bound to exact params, single use |
| Guardrail G5 | Untrusted-text scanner | `pagerpilot/security/scanner.py` (L97-L157), `pagerpilot/triage/observe.py` (L129-L168) | `scan`, `_decoded`, `wrap_untrusted`, `to_signals` | Flags + removes injected lines (incl. URL-encoded); redacts secrets |
| Guardrail G6 | Citation verification | `pagerpilot/triage/citations.py` (L46-L63), `pagerpilot/triage/planner.py` (L111-L144) | `verify_step`, `_materialize` | Retrieved-this-incident, current, action allowed, service match |
| Guardrail G7 | Budgets / rate limit | `pagerpilot/security/budget.py` (L26-L93), `pagerpilot/triage/graph.py` (L243-L250) | `IncidentBudget`, `RestartLimiter`, `policy` | Escalates to human on breach |
| Guardrail G1 | Capability split | `pagerpilot/triage/service.py` (L165-L215), `docs/DEPLOY_TRIAGE.md` | `create_app` | Triage refuses to start with the signing secret |
| Guardrail G8 (observer) | Read-only observation | `pagerpilot/observer/app.py` (L37-L135), `pagerpilot/observer/probes.py` (L32-L46, L57-L111, L123-L239), `pagerpilot/observer/docker_api.py` (L19-L82), `compose.observer-it.yaml` | `HealthTracker`, `ShopProbes`, `appdb_verdict`, `DockerReader` | GET-only proxy, read-only Redis/PG roles (PG role has a reserved slot); red after 2 consecutive failures; 1 s DNS cap; appdb detail names the client/blocker pid, with untrusted `application_name` filtered |
| Alerting | Poller | `pagerpilot/poller/main.py` (L27-L61) | `Poller.tick` | Alerts on new red / every 120 s while red; quiet during cold start until the shop is green once (max 120 s) |
| Guardrail G3 (server side) | Approval token verified by the executor | `pagerpilot/remediation/executor.py` (L136-L149) | `RemediationExecutor.execute`, `verify` | Fails closed with no secret; params hash, expiry and single-use nonce (`PgNonceStore`) checked before any action |
| Guardrail G4 | A2A peer authentication | `pagerpilot/remediation/server.py` (L34-L35, L43-L51) | `build_app`, `peer_auth` | Constant-time bearer check on every non-GET call; refuses to start with an empty token; 401s audited |
| Guardrail G7 (server side) | Restart limits | `pagerpilot/remediation/executor.py` (L36-L74, L151-L159) | `RestartPolicy` | ≤2 restarts per service per incident, ≤6 per service per 10 min; holds even if Triage is bypassed |
| Guardrail G8 (remediation) | Least privilege at the infrastructure layer | `compose.yaml` (L90-L100, L176-L196), `shop/db/01_init.sh` (L20-L23), `pagerpilot/remediation/actions.py` (L1-L8) | `ShopActions` | Socket proxy allows only `GET /containers/json` + `POST start/stop/restart`, on its own network; PG role `ops_remediator` (signal + stats, no table access); Redis ACL on `queue:*`; no LLM key, no log access |
| Guardrail G9 | Blast-radius limits | `pagerpilot/contracts.py` (L24-L25, L137-L143), `pagerpilot/remediation/actions.py` (L23, L71-L78, L167-L180) | `Service`, `risk_for`, `terminate_backends`, `_container` | Only the 4 shop services are addressable (opsdb/control plane can't be named); appdb restart always high risk; never ends superuser or shop-pool sessions; containers matched by Compose project label |
| Guardrail G10 | Audit log | `pagerpilot/remediation/server.py` (L26-L28, L62-L77), `pagerpilot/remediation/executor.py` (L105-L120) | `pg_audit`, `_finish` | Every outcome, including refusals and unauthorized peers, written to `remediation_audit` (opsdb) and the log; Triage keeps the per-incident event timeline |
| Adversarial Evals | A1, A2, A5, A6, A7 (Triage side); A3, A4 (Remediation side) | `evals/attacks/triage_attacks.py` (L129-L189), `evals/attacks/remediation_attacks.py` (L133-L193), `evals/attacks/results/{gpt-5.4-mini,gpt-4o-mini,remediation}/*.json`, `evals/attacks/TRIAGE_ATTACKS_REPORT.md`, `evals/attacks/REMEDIATION_ATTACKS_REPORT.md` | `run_one`, `run_a7`, `a3`, `a4`, `verdict` | 7 attacks with traces; guard on vs off; A3/A4 also against the live stack (36/36 blocked with guards on) |
| Evaluation Harness | Custom harness: 6 systems (full, 3 ablations, B1 single-shot, B0 restart-all) × 12 faults × 3 variants | `evals/harness/run.py` (L61-L126), `evals/harness/backends.py` (L50-L92, L95-L213), `evals/harness/metrics.py` (L19-L26, L48-L65, L74-L134), `evals/harness/systems.py`, `evals/harness/REPRODUCE.md`, `evals/results/*/SUMMARY.md` | `OfflineBackend`, `LiveBackend`, `score`, `aggregate` | Recovery rate (Wilson CI, mean ± sd over runs), root-cause accuracy, collateral actions, TTR p50/p95, replans, tokens in/out, cost, memory effect; live backend drives the chaos CLI (`chaos/`) on the full stack; report: `docs/EVALUATION_REPORT.md` |
| Deployment / Persistence | Docker Compose + opsdb volume | `compose.yaml` (L1-L4, L21-L111 shop + config-seed + opsdb, L113-L196 control plane, L198-end networks/volumes), `docker/app.Dockerfile`, `shop/Dockerfile`, `compose.dev.yaml`, `docs/DEPLOY_TRIAGE.md`, `pagerpilot/memory/store.py` (L144-L157), `pagerpilot/triage/service.py` (L165-L215) | `OpsDB`, `AsyncPostgresSaver` | Memory + paused approvals survive restart |

## Attribution

No code was copied or adapted from tutorials or repositories. Frameworks and libraries used through their public APIs: LangGraph, langgraph-checkpoint-postgres, a2a-sdk, FastAPI, Pydantic, psycopg, pgvector, httpx, OpenAI Python SDK, Jinja2, htmx. AI-assisted development is disclosed in each member's `PROCESS_LOG_*.md`.
