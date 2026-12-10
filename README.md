# PagerPilot

Two AI agents that act as the on-call engineer for a small microservice shop. When a health check goes red:

1. The **Triage agent** (LangGraph) reads logs, metrics and container states through a read-only observer, recalls similar past incidents, and searches a runbook library iteratively until it has enough evidence.
2. It writes a typed fix plan. Every step cites a runbook chunk, and code verifies each citation.
3. Risky steps pause on a **web approval page**. A human approves, edits or rejects; approval mints a signed, single-use token.
4. Triage sends each step over the **A2A protocol** to a separate **Remediation agent**. Remediation is the only component that can change the system, only through allowlisted typed actions, with a valid approval token for every medium/high-risk step.
5. Health is re-verified after each step. If it's still failing, Triage **replans** with the new evidence (max 3 replans).
6. The verified root cause and fix are written to **durable memory** (Postgres + pgvector) for next time.

CSCI 599 Assignment 4 capstone · Team: Alekya + Gokul.

## Final deliverables

The completed combined application is on **main**, mirrored to **submission/readiness**. Start with the [submission files and checklist](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/README.md).

- [Walkthrough Demo MP4 (11:18)](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_walkthrough_demo.mp4) — real application footage, terminal/Docker views, all five advanced features, security evidence and all 18 slides.
- [Presentation PDF](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_Slides.pdf) · [PowerPoint](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_Slides.pptx) · [Evaluation report](docs/EVALUATION_REPORT.md).
- [Source ZIP](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_submission.zip) · [timestamped video coverage](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_demo_coverage.md) · [recording evidence](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_demo_evidence.zip).
- Individual logs: [Alekya](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/Alekya/PROCESS_LOG.md) and [Gokul](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/Gokul/PROCESS_LOG.md). Each student must confirm their own account before academic submission.

The video uses on-screen explanations and has no audio track. Reading holds and playback rates are documented in the [recording notes](docs/RECORDING_NOTES.md). The source ZIP is a reproducible snapshot of the code/documentation commit identified in its `SOURCE_COMMIT.txt`; media and the packaged ZIP are added in a separate artifact commit to avoid a self-containing archive.


> **Submission readiness:** final branches consolidated; audit regressions repaired. Start with [the checklist](docs/SUBMISSION_CHECKLIST.md), [repair/validation notes](docs/READINESS_CHANGES.md), and [the demo script](docs/DEMO_SCRIPT.md). Historical model results below are unchanged; local scripted validation is reported separately.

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
   │ Triage agent (LangGraph)   │─────────────────┘   SendMessage + bearer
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
| F1 | Multi-agent collaboration via A2A (v1.0, `a2a-sdk` 1.4.0) | Agent Card with bearer security scheme, JSON-RPC `SendMessage`, task states, `ActionResult` artifacts |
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
tests/                      176 tests (166 unit + 10 integration against Postgres and real containers)
```

## Setup

Use Python 3.12 or newer. In Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pagerpilot.setup_env
```

On macOS/Linux, activate with `source .venv/bin/activate`. Fill `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` in the generated `.env`. Unique security credentials are generated locally; the approval login is in `APPROVER_USERS`. The generator refuses to overwrite an existing file. See [deployment](docs/DEPLOY_TRIAGE.md) before reusing existing database volumes.

For the Postgres integration tests, start the development database with `docker compose -f compose.dev.yaml up -d`. Unit tests need neither Docker nor an external model.

## Run

```bash
pytest -m "not integration"  # unit tests (no Docker, no API calls)
pytest -m integration        # 17 tests: opsdb and deployed security checks; see docs/READINESS_CHANGES.md. Original tests: opsdb (memory, hybrid retrieval, nonces, pause survives restart) + observer stack
                             #   observer stack first: docker build -f docker/app.Dockerfile -t pagerpilot-app:dev . &&
                             #   docker compose -f compose.observer-it.yaml up -d --wait
python -m pagerpilot.demo --fault F12          # approval page at http://127.0.0.1:8080 (login demo/demo)
python -m pagerpilot.demo --fault F01 --llm real
python -m evals.attacks.triage_attacks --llm real --repeats 3 --out evals/attacks/results/gpt-5.4-mini   # see evals/attacks/TRIAGE_ATTACKS_REPORT.md
```

Full deployment (Docker Compose, all 12 services: shop + control plane):

```bash
python -m pagerpilot.setup_env                                         # fill in secrets (random values) + LLM key
docker build -t pagerpilot-app:dev -f docker/app.Dockerfile .  # build the two images directly
docker build -t pagerpilot-shop:dev shop                       #   (avoids Compose's bake privilege prompt)
docker compose up -d --wait                                   # config-seed fills missing runtime files
docker compose --profile scale create worker-2 worker-3         # stopped scaling spares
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

| Category | Feature / guard / evaluation | Source and line | Key implementation | Scope |
|---|---|---|---|---|
| Advanced feature | A2A collaboration | [`pagerpilot/a2a/client.py`](pagerpilot/a2a/client.py#L23) (L23) | `RemediationClient` | Agent Card discovery, JSON-RPC, typed results; server in pagerpilot/remediation/server.py |
| Advanced feature | Iterative RAG | [`pagerpilot/triage/rag.py`](pagerpilot/triage/rag.py#L93) (L93) | `rag_loop` | Sufficiency grading, rewrite/filter, metadata quarantine; citations.py checks sources |
| Advanced feature | Planning and self-correction | [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L123) (L123) | `build_graph` | Plan, execute, deterministic verify, bounded replan |
| Advanced feature | Human approval | [`pagerpilot/approval/app.py`](pagerpilot/approval/app.py#L44) (L44) | `create_app` | Web Approve/Edit/Reject; signed exact-parameter tokens; durable interrupt |
| Advanced feature | Long-term memory | [`pagerpilot/memory/store.py`](pagerpilot/memory/store.py#L173) (L173) | `PgIncidentStore` | Verified-only HMAC records, pgvector recall; named opsdb volume |
| Guardrail | Typed action catalog | [`pagerpilot/contracts.py`](pagerpilot/contracts.py#L127) (L127) | `validate_params` | Enum actions, schema parameters, code-computed risk |
| Guardrail | Approval tokens | [`pagerpilot/security/tokens.py`](pagerpilot/security/tokens.py#L122) (L122) | `verify` | HMAC, exact bindings, expiry, persistent single-use nonces |
| Guardrail | Input scanning | [`pagerpilot/security/scanner.py`](pagerpilot/security/scanner.py#L117) (L117) | `scan` | Unicode/URL normalization, secrets, logs and runbook prose/metadata |
| Guardrail | Budgets | [`pagerpilot/security/budget.py`](pagerpilot/security/budget.py#L53) (L53) | `IncidentBudget` | Mutation allowance, token threshold, restart limits; model request gate in llm.py |
| Guardrail | Scoped Docker access | [`pagerpilot/security/docker_proxy.py`](pagerpilot/security/docker_proxy.py#L16) (L16) | `create_app` | Project/service and method allowlist; no control-plane targets or environment disclosure |
| Guardrail | Peer auth and durable audit | [`pagerpilot/remediation/server.py`](pagerpilot/remediation/server.py#L31) (L31) | `build_app` | 401 before executor; configured audit callback for rejected peers |
| Guardrail | Database isolation | [`docker/opsdb-roles.sh`](docker/opsdb-roles.sh#L1) (L1) | `docker/opsdb-roles.sh` | Separate non-superuser roles; Triage cannot read/write nonce or audit tables |
| Guardrail | Unique credentials | [`pagerpilot/setup_env.py`](pagerpilot/setup_env.py#L22) (L22) | `generate` | New passwords; no overwrite; no secrets printed; template contains no usable approval login |
| Recovery | Safe process restart | [`pagerpilot/triage/service.py`](pagerpilot/triage/service.py#L42) (L42) | `TriageRunner` | Preserve approval interrupts; escalate abandoned ordinary work without replay |
| Evaluation | Recovery harness and metrics | [`evals/harness/run.py`](evals/harness/run.py#L61) (L61) | `main_async` | Baselines, ablations, per-incident traces; metrics.py computes aggregates |
| Adversarial evaluation | Real injection surfaces | [`evals/attacks/live_attacks.py`](evals/attacks/live_attacks.py#L78) (L78) | `wrap_chaos` | A1/A2/A5; historical traces in results/live; A3/A4 are protocol security tests |
| Validation | Local scripted container checks | [`evals/validation/run.py`](evals/validation/run.py#L16) (L16) | `recovery` | Separate stack; known answers, not model-performance measurements |
| Deployment/persistence | Compose and schema | [`compose.yaml`](compose.yaml#L1) (L1) | `compose.yaml` | opsdb, Redis AOF volumes, separate networks and roles; memory/schema.sql |

## Submission recording and Piazza clarifications

The final recording is `PagerPilot_walkthrough_demo.mp4`: a faster, caption-guided full-Chrome application walkthrough, native terminal and Docker Desktop checks, saved security evidence, and all 18 technical slides with on-screen explanations. There is no audio track. Piazza #262 requires going over the slides; #254 welcomes a longer recording than the original ten-minute indication.

**Recording pauses and speeds (Piazza #253).** Quiet waits for real model processing and deterministic health verification are shortened and labelled. Moving footage is also accelerated at the displayed playback rate, generally 1.4-1.6x, as requested for this edit. This changes viewing time, not execution or verification settings: all four services must still remain green for 60 seconds. A brief continuation after a refreshed navigation target is labelled as the same incident continuing while review was pending. Static evidence views and slides provide reading time; brief final-frame holds may finish a caption. Actions, model outputs, approvals and outcomes are preserved in the accompanying traces.

**Loading data (Piazza #257).** The recovery take begins with no incidents. The production poller creates the first incident, recovery saves its verified memory, and the next incident recalls that ID after Triage is recreated. A live supplemental check adds a prepared YAML reference through the application's normal loader/indexer and verifies a separate-process readback. See the [validation script](evals/validation/data_loading.py), [fixture](evals/validation/fixtures/recording_checklist.yaml), and [recording notes](docs/RECORDING_NOTES.md).

**Evidence provenance.** Native terminal and Docker Desktop checks were captured after the recovery take, with the recording poller paused, and are labelled supplemental views. The saved restart receipt, actual A2A exchange, original A1/A2/A5 live-injection traces and live loader receipts are identified separately. The local Docker deployment follows the supplied Piazza #237 clarification. Resisted injection results count under #239; the historical case-isolation limitation remains explicit. The Walkthrough Demo makes no new incident-model or speech-generation call. See [recording notes](docs/RECORDING_NOTES.md) for the editing policy and evidence scope.

## Attribution

No code was copied or adapted from tutorials or repositories. Frameworks and libraries used through their public APIs: LangGraph, langgraph-checkpoint-postgres, a2a-sdk, FastAPI, Pydantic, psycopg, pgvector, httpx, OpenAI Python SDK, Jinja2, htmx. AI-assisted development is disclosed in each member's `PROCESS_LOG_*.md`.
