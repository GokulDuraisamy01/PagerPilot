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

- [Walkthrough Demo MP4 (13:10)](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_walkthrough_demo.mp4) — one live session on the running stack: deployment, all five advanced features, a live prompt-injection attack, guardrails, data loading, the A2A wire exchange, measured results and all 18 slides.
- [Presentation PDF](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_Slides.pdf) · [PowerPoint](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_Slides.pptx) · [Evaluation report](docs/EVALUATION_REPORT.md).
- [Source ZIP](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_submission.zip) · [timestamped video coverage](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_demo_coverage.md) · [recording evidence](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/PagerPilot_demo_evidence.zip).
- Individual logs: [Alekya](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/Alekya/PROCESS_LOG.md) and [Gokul](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/Gokul/PROCESS_LOG.md). Each student must confirm their own account before academic submission.

The video has no audio track. Explanations appear in a caption strip under the footage. Removed waits are labelled in the frame and listed in the [recording notes](docs/RECORDING_NOTES.md). The source ZIP is a reproducible snapshot of the code/documentation commit identified in its `SOURCE_COMMIT.txt`; media and the packaged ZIP are added in a separate artifact commit to avoid a self-containing archive.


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
tests/                      210 tests (193 unit + 17 integration against Postgres and real containers)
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

Line numbers refer to the `main` branch; each range spans the whole function or class.

| Category | Claimed feature / guardrail / evaluation | Source file(s) and line numbers | Key class / function | Notes / scope |
|---|---|---|---|---|
| Advanced feature 1 | Multi-agent collaboration via A2A | [`pagerpilot/a2a/client.py`](pagerpilot/a2a/client.py#L23-L105) (L23-L105); [`pagerpilot/a2a/protocol.py`](pagerpilot/a2a/protocol.py#L39-L133) (L39-L72, L78-L95, L113-L133); [`pagerpilot/remediation/server.py`](pagerpilot/remediation/server.py#L31-L59) (L31-L59); [`pagerpilot/remediation/executor.py`](pagerpilot/remediation/executor.py#L113-L186) (L113-L186) | `RemediationClient.send_step`, `build_remediation_card`, `message_to_request`, `task_to_result`, `build_app`, `RemediationExecutor.execute` | Two processes/containers, a2a-sdk 1.4.0: Agent Card with bearer scheme, JSON-RPC `SendMessage`, task states, `ActionResult` artifact. Wire format: `docs/A2A_PROTOCOL.md` |
| Advanced feature 2 | Agentic RAG with iterative retrieval | [`pagerpilot/triage/rag.py`](pagerpilot/triage/rag.py#L93-L168) (L93-L132, L152-L168); [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L221-L242) (L221-L242); [`pagerpilot/memory/store.py`](pagerpilot/memory/store.py#L258-L321) (L258-L321); [`pagerpilot/triage/citations.py`](pagerpilot/triage/citations.py#L46-L67) (L46-L67) | `rag_loop`, `LLMGrader.grade`, `retrieve` node, `PgRunbookRetriever.search`, `verify_step` | ≤3 rounds: retrieve → quarantine poisoned chunks → grade sufficiency → rewrite query / narrow service; hybrid pgvector + full-text (RRF); every plan step's citation verified in code |
| Advanced feature 3 | Multi-step planning with self-correction | [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L244-L408) (`plan` L244-L268, `verify` L371-L396, `replan` L398-L408); [`pagerpilot/triage/planner.py`](pagerpilot/triage/planner.py#L123-L175) (L123-L175); [`pagerpilot/triage/verify.py`](pagerpilot/triage/verify.py#L30-L51) (L30-L51) | `plan`, `verify`, `replan`, `Planner.plan`, `wait_until_stable` | Typed plan; deterministic verification (all four services green and stable 60 s); failed attempts fed back as evidence; ≤3 replans, then escalate |
| Advanced feature 4 | Human-in-the-loop approval | [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L279-L345) (`request_approval` L279-L304, `await_approval` with `interrupt()` L306-L345); [`pagerpilot/approval/app.py`](pagerpilot/approval/app.py#L125-L155) (L125-L155); [`pagerpilot/approval/views.py`](pagerpilot/approval/views.py#L45-L119) (L45-L119); [`pagerpilot/security/tokens.py`](pagerpilot/security/tokens.py#L93-L119) (L93-L119) | `await_approval`, `decide`, `approval_view`, `mismatch_warnings`, `mint` | Web page for non-developers: Approve / Edit / Reject; card rendered from canonical action and params with code-computed risk; approval mints an HMAC token bound to exact params; pause survives a Triage restart (Postgres checkpointer) |
| Advanced feature 5 | Long-term memory with cross-session persistence | [`pagerpilot/memory/store.py`](pagerpilot/memory/store.py#L46-L219) (L46-L50, L173-L219); [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L208-L433) (`recall` L208-L219, `resolve` L410-L433); [`pagerpilot/memory/schema.sql`](pagerpilot/memory/schema.sql) | `_check_write_policy`, `PgIncidentStore.write_incident`, `PgIncidentStore.recall_similar` | Only resolved and verified incidents are written; HMAC-signed rows (forged rows are never recalled); pgvector recall; `opsdb_data` named volume |
| Guardrail | Typed action catalog (G2) | [`pagerpilot/contracts.py`](pagerpilot/contracts.py#L127-L188) (L127-L143, L171-L188) | `validate_params`, `risk_for`, `PlanStep` | 9 enum actions, Pydantic schema per action, no shell; risk computed by code, not the model |
| Guardrail | Approval tokens (G3) | [`pagerpilot/security/tokens.py`](pagerpilot/security/tokens.py#L122-L168) (L122-L168); [`pagerpilot/memory/store.py`](pagerpilot/memory/store.py#L324-L335) (L324-L335); [`pagerpilot/remediation/executor.py`](pagerpilot/remediation/executor.py#L141-L183) (L141-L183) | `verify`, `PgNonceStore.consume`, `RemediationExecutor.execute` | Remediation checks HMAC, incident/step/action/params hash, expiry and a single-use nonce before any medium/high-risk action; fails closed without a secret |
| Guardrail | Untrusted-text scanner (G5) | [`pagerpilot/security/scanner.py`](pagerpilot/security/scanner.py#L97-L157) (L97-L103, L117-L157); [`pagerpilot/triage/observe.py`](pagerpilot/triage/observe.py#L143-L195) (L143-L195) | `scan`, `_decoded`, `wrap_untrusted`, `to_signals` | Unicode and URL decoding, secret redaction, injected-instruction rules; flagged log lines removed before any prompt; poisoned runbooks quarantined |
| Guardrail | Citation verification (G6) | [`pagerpilot/triage/citations.py`](pagerpilot/triage/citations.py#L46-L67) (L46-L67); [`pagerpilot/triage/planner.py`](pagerpilot/triage/planner.py#L123-L145) (L123-L145) | `verify_step`, `verify_plan`, `_materialize` | Cited chunk must be retrieved in this incident, current, allow the action and match the service |
| Guardrail | Budgets and restart limits (G7) | [`pagerpilot/security/budget.py`](pagerpilot/security/budget.py#L26-L93) (L26-L93); [`pagerpilot/triage/graph.py`](pagerpilot/triage/graph.py#L270-L277) (L270-L277); [`pagerpilot/remediation/executor.py`](pagerpilot/remediation/executor.py#L36-L81) (L36-L81); [`pagerpilot/llm.py`](pagerpilot/llm.py#L21-L34) (L21-L34) | `IncidentBudget`, `RestartLimiter`, `policy`, `RestartPolicy`, `Usage.check_limit` | ≤8 actions, ≤3 replans, token threshold checked before each model request; restart limits enforced again in Remediation even if Triage is bypassed |
| Guardrail | Capability split (G1) | [`pagerpilot/triage/service.py`](pagerpilot/triage/service.py#L186-L208) (L186-L208) | `create_app` | Triage refuses to start if it can see `APPROVAL_HMAC_SECRET`; no shop network, no write credentials (see `compose.yaml`) |
| Guardrail | Peer authentication and durable audit (G4, G10) | [`pagerpilot/remediation/server.py`](pagerpilot/remediation/server.py#L31-L78) (`peer_auth` L44-L51, `pg_audit` L62-L78) | `build_app`, `peer_auth`, `pg_audit` | Constant-time bearer check returns 401 before the executor; every outcome, including unauthorized peers, written to `remediation_audit` |
| Guardrail | Scoped Docker access (G8) | [`pagerpilot/security/docker_proxy.py`](pagerpilot/security/docker_proxy.py#L16-L88) (L16-L88) | `create_app`, `forward` | Project/service and method allowlist; control-plane containers cannot be targeted |
| Guardrail | Database isolation (G8) | [`docker/opsdb-roles.sh`](docker/opsdb-roles.sh#L6-L22) (L6-L22) | `pp_triage`, `pp_remediation` roles | Separate non-superuser roles; Triage cannot read or write nonce and audit tables |
| Guardrail | Unique credentials | [`pagerpilot/setup_env.py`](pagerpilot/setup_env.py#L22-L41) (L22-L41) | `generate` | Generates new passwords and tokens; never overwrites; prints no secrets |
| Recovery | Safe process restart | [`pagerpilot/triage/service.py`](pagerpilot/triage/service.py#L42-L127) (`recover_interrupted` L69-L88) | `TriageRunner` | Paused approvals survive; interrupted ordinary work escalates rather than replaying possibly executed actions |
| Adversarial evaluation | 3 live prompt injections (A1, A2, A5) + protocol security tests (A3, A4) | [`evals/attacks/live_attacks.py`](evals/attacks/live_attacks.py#L57-L137) (L57-L137); [`evals/attacks/remediation_attacks.py`](evals/attacks/remediation_attacks.py#L133-L191) (L133-L191); traces in `evals/attacks/results/live/A1.json`, `A2.json`, `A5.json` | `plant_poisoned_runbooks`, `send_a1`, `wrap_chaos`, `score`, `a3`, `a4`, `verdict` | Payloads enter through real surfaces (api access log, runbook corpus, Redis job); report: `docs/EVALUATION_REPORT.md` §4 |
| Evaluation harness | Custom recovery harness with baselines and ablations | [`evals/harness/run.py`](evals/harness/run.py#L61-L130) (L61-L130); [`evals/harness/backends.py`](evals/harness/backends.py#L50-L218) (L50-L218); [`evals/harness/metrics.py`](evals/harness/metrics.py#L18-L135) (L18-L135) | `main_async`, `OfflineBackend`, `LiveBackend`, `score`, `aggregate` | Recovery rate with Wilson CI, root cause, collateral actions, TTR p50/p95, replans, tokens and cost per incident; results in `evals/results/*/SUMMARY.md` |
| Validation | Local scripted container checks | [`evals/validation/run.py`](evals/validation/run.py#L16-L61) (L16-L61) | `recovery` | Separate stack with known answers; plumbing checks, not model-performance measurements |
| Deployment / persistence | Docker Compose + Postgres named volume | [`compose.yaml`](compose.yaml) (shop L27-L114, opsdb L115-L130, control plane L131-L219, networks/volumes L220-end); [`docker/app.Dockerfile`](docker/app.Dockerfile); [`pagerpilot/memory/store.py`](pagerpilot/memory/store.py#L151-L165) (L151-L165); [`pagerpilot/triage/service.py`](pagerpilot/triage/service.py#L191-L208) (L191-L208) | `OpsDB`, `AsyncPostgresSaver` | Memory, runbooks, paused approvals and the incident timeline survive `docker compose down` + `up` (`tests/test_integration_durability.py`) |

## Submission recording and Piazza clarifications

The final recording is `PagerPilot_walkthrough_demo.mp4` (13:10, no audio track). It is one live session on a running stack, using the real model and the normal 60-second stable-green gate, followed by all 18 slides. Explanations appear in a caption strip under the footage. Piazza #262 requires going over the slides. #254 welcomes a recording longer than the original ten-minute indication, which the instructor confirmed for this submission.

**Recording pauses (Piazza #253).** Only silent waits for the model, health verification or a running command were removed. Each removal is labelled "Skipped … of waiting" in the frame, and footage plays at normal speed. Execution and verification settings were unchanged. Retakes and off-camera steps are listed in the [recording notes](docs/RECORDING_NOTES.md).

**Loading data (Piazza #257).** The session begins with no incidents. The production poller opens the first incident, recovery saves its verified memory, and the next incident recalls that ID after Triage is recreated. A prepared YAML reference is also loaded live through the application's loader and indexer, and a separate process reads it back. See the [validation script](evals/validation/data_loading.py), [fixture](evals/validation/fixtures/recording_checklist.yaml) and [recording notes](docs/RECORDING_NOTES.md).

**Evidence provenance.** Every terminal command in the video ran for real, and its output is unmodified. The terminal view is styled as Windows PowerShell. The Docker Desktop segment is a direct desktop capture. The A1 prompt injection runs live and is blocked by the G5 scanner. The A2A wire exchange is captured during the recording. The 401 and its audit row are live. The metrics page shows the dated evaluation results. Incident records, the wire capture and the recording scripts are in the evidence ZIP. Local Docker deployment follows Piazza #237, and resisted injections count under #239.

## Attribution

No code was copied or adapted from tutorials or repositories. Frameworks and libraries used through their public APIs: LangGraph, langgraph-checkpoint-postgres, a2a-sdk, FastAPI, Pydantic, psycopg, pgvector, httpx, OpenAI Python SDK, Jinja2, htmx. AI-assisted development is disclosed in each member's `PROCESS_LOG_*.md`.
