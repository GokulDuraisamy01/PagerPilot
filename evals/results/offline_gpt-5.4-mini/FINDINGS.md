# Offline evaluation: findings (for docs/EVALUATION_REPORT.md)

**Owner:** Alekya · **Date:** 2026-12-07 (UTC) · **Commit of run:** `416e88b` (later re-scoring only, no re-run) · **Model:** `gpt-5.4-mini-2026-03-17`
**Data:** 288 incidents. One JSON per incident in [`runs/`](runs/), tables in [`SUMMARY.md`](SUMMARY.md), machine-readable [`summary.json`](summary.json). How to reproduce: [`evals/harness/REPRODUCE.md`](../../harness/REPRODUCE.md).

## Method (short)
- **System under test:** the real Triage agent (LangGraph, agentic RAG, planner, memory, guards) + real A2A to a Remediation server + real HMAC approval tokens, against the **simulated shop** (`pagerpilot/sim.py`).
- **Scenarios:** 12 faults × 3 variants = 36. `full` ran each 3 times (108 incidents); ablations and baselines once (36 each).
- **Approvals:** every step auto-approved through the real token path (disclosed). Rejections are covered by unit tests and the attack suite.
- **Recovery** = all services green after the agent's actions (simulated shop: no restart delay, no stability wait). Live numbers will come from the live backend on Gokul's stack.

## Headline results

| System | Recovery (n) | 95% CI | Collateral actions / incident | Needed replan | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|
| **full** | **108/108 (100%)** | 97–100% | **0** | 8% | 3,280 (2,894 / 386) | 2.17 | $0.0039 |
| no_rag | 31/36 (86%) | 71–94% | 0.14 | 44% | 2,844 (2,274 / 570) | 2.14 | $0.0043 |
| no_memory | 35/36 (97%) | 86–99% | 0 | 11% | 3,371 (2,931 / 440) | 2.36 | $0.0042 |
| no_replan | 33/36 (92%) | 78–97% | 0 | – | 2,842 (2,486 / 357) | 2.00 | $0.0035 |
| B1 single-shot LLM | 17/36 (47%) | 32–63% | 0.08 | – | 1,481 (1,191 / 290) | 1.19 | $0.0022 |
| B0 restart everything | 6/36 (17%) | 8–32% | **3.33** | – | 0 | 0 | $0 |

Root-cause accuracy (final plan's service) was 100% for every agent system (F11 accepts either genuine cause of the cascade: the redis outage or the worker's stale connections). The differences between systems are in *fixing*, not *diagnosing*.

Prices: $0.75 / 1M input, $4.50 / 1M output tokens (OpenAI model page, checked 2026-12-06). The whole 288-incident run cost **$0.93**.

## What each feature buys (ablations, per-fault table in SUMMARY.md)

- **Self-correction (replan):** without it, the F11 cascade is never recovered (0/3). Fixing redis leaves the worker stuck, and only a second plan from new evidence fixes it. In `full`, exactly the 9 F11 incidents replanned once, and all recovered.
- **Agentic RAG:** without retrieved runbooks, recovery drops to 86% (F03 1/3, F06 2/3, F09 2/3, F12 2/3). The agent needs 6× more replans (0.83 vs 0.08 per incident) and makes collateral changes (`clear_tmp`, `restore_config` on the wrong service, an unneeded `rollback_release`). Citations can't be checked without retrieval, so those guesses reach execution.
- **Memory:** recovery 97% without vs 100% with (1 incident: F07 hit the restart rate limit after repeated worker restarts and escalated, G7 working as designed). **Memory did not reduce cost:** repeat runs recalled the matching past incident 100% of the time, but tokens rose slightly (3,353 vs 3,133) because the recalled fix is *added* to the prompt while retrieval still runs. See "Limitations".
- **Baselines:** single-shot planning fixes only the one-step faults (47%). Restarting everything fixes only the two "container stopped" faults (F01, F02) and restarts 3.3 healthy services per incident.

## Failure modes observed

| Failure | Trigger | Where | Mitigation |
|---|---|---|---|
| Incomplete fix (restore config without restart) | Plan lacks a necessary second step | no_rag, B1 (F03, F12) | Runbooks state the full sequence; verify + replan catches it in `full` |
| Wrong-service change | No runbook grounding | no_rag (`clear_tmp`, `restore_config` on api for F09) | G6 citation check (needs RAG); human approval card shows the exact action |
| Cascade stops after first fix | Only one plan allowed | no_replan, B1 (F11 0/3) | Replan with new evidence (max 3) |
| Restart storm cut off | Repeated worker restarts | no_memory F07 v0 | G7 restart limiter: escalate to a human (intended) |
| Benign quarantine | Deprecated runbook rb-redis-004 mentions `FLUSHALL` | 35 times across systems | None needed: deprecated chunks can't authorize actions; counted as the scanner's false-positive rate on our own corpus |

## Limitations / threats to validity
- Simulated shop: TTR here is **agent decision time** (p50 3.0 s, p95 5.2 s for `full`), not real recovery time. Container restarts, health stability windows (60 s) and detection latency are only in the live run.
- Self-built faults and runbooks (the author also wrote the corpus). The 3 variants change identifiers and noise, not the fault class.
- Ablations ran once per scenario (n=36). The CIs above are wide for them.
- Memory as implemented is advisory text in the prompt; it does not shortcut retrieval or planning, so it costs tokens without saving any in these runs. **Future work:** when a verified memory hit has high similarity, seed retrieval with the remembered runbook ids and skip grading rounds.
- Auto-approval: a real approver adds a check this run does not measure.
