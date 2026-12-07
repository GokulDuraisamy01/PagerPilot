# Reproducing the evaluation

Owner: Alekya. Harness code: [`run.py`](run.py), [`backends.py`](backends.py), [`metrics.py`](metrics.py), [`systems.py`](systems.py).

## What is measured

| Metric | Definition |
|---|---|
| Recovery rate | incident ends `resolved`: every service green (offline: on the next check; live: stable for `VERIFY_STABLE_S`). Reported with a 95% Wilson CI and mean ± sd across repeat runs |
| Root-cause accuracy | final plan's `hypothesis.service` equals the fault's `root_cause_service` |
| Collateral actions | executed actions (except `observe`) not in the fault's `correct_actions` |
| TTR | offline: agent wall time from incident open to resolve. Live: `ttr_s` (open → resolve) plus `detection_s` (inject → incident open) and `end_to_end_ttr_s` (inject → resolve) |
| Replans | final `revision`; % of incidents that needed ≥ 1 |
| Tokens / LLM calls | per incident, input and output separately (Triage side) |
| Cost | tokens × price. Set `PRICE_IN_PER_MTOK` / `PRICE_OUT_PER_MTOK` (USD per 1M tokens) from the provider's pricing page, then re-summarize |
| Memory effect | full system, run 1 (cold memory) vs runs 2–3 (memory of run 1 available) |

## Systems

`full`, `no_rag`, `no_memory`, `no_replan` (ablations), `b1_single_shot` (no RAG/memory/replan), `b0_restart_all` (no LLM: restart all four services). See [`systems.py`](systems.py).

## Scenarios

12 faults × 3 variants (identifiers, values and log noise differ per variant). Offline: [`pagerpilot/sim.py`](../../pagerpilot/sim.py). Live: Gokul's chaos CLI (`python -m chaos list`).

## Commands

```bash
# setup (once)
pip install -r requirements.txt
# .env needs LLM_BASE_URL, LLM_API_KEY, LLM_MODEL (we used gpt-5.4-mini-2026-03-17)

# 1) mechanics check: oracle planner, must recover 100% under `full` (not a result)
python -m evals.harness.run --backend offline --llm oracle --out /tmp/eval_oracle

# 2) offline evaluation (real model, simulated shop)
python -m evals.harness.run --backend offline --runs full=3,default=1 --out evals/results/offline_gpt-5.4-mini

# 3) live evaluation (full Docker stack up, chaos CLI available, triage + observer published on localhost)
export TRIAGE_PUBLIC_URL=http://127.0.0.1:9300 OBSERVER_PUBLIC_URL=http://127.0.0.1:9200
export APPROVAL_UI_URL=http://127.0.0.1:8080 EVAL_APPROVER=alekya:<password> TRIAGE_API_TOKEN=<token>
python -m evals.harness.run --backend live --runs full=3,default=1 --out evals/results/live_gpt-5.4-mini

# add cost after the fact
PRICE_IN_PER_MTOK=<x> PRICE_OUT_PER_MTOK=<y> python -m evals.harness.run --summarize evals/results/offline_gpt-5.4-mini
```

Runs are saved one file per incident in `<out>/runs/` and skipped when re-running, so an interrupted evaluation resumes where it stopped. `SUMMARY.md` and `summary.json` are rebuilt after each batch.

## Live-backend requirements (compose.yaml)

- triage passes through `USE_RAG`, `USE_MEMORY`, `MAX_REPLANS` (the harness recreates triage with these per system)
- triage published on `127.0.0.1:9300`, observer on `127.0.0.1:9200`, approval page on `127.0.0.1:8080`
- B0 stops `triage` and `poller`, then runs `docker compose restart api worker redis appdb`; they are recreated for the next agent system

## Disclosures for the report

- Approvals: the harness approves every step **through the approval web page** (real HMAC token minting). Rejections are tested separately (unit tests, attack suite).
- Offline numbers use the simulated shop. Its observable symptoms mirror the runbooks and the live faults, but container restarts and stability waits are not simulated.
