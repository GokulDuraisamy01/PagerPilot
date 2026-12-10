# Evaluation summary: live backend

- Date (UTC): 2026-12-10 05:17  ·  model: `gpt-5.4-mini-2026-03-17`  ·  commit: `6cc23d8`
- Scenarios: 3 faults × variants [0]  ·  runs per system: {'full': 1}
- Approvals: auto-approve every step through the real token path (disclosed)
- Verification: live: all services green and stable for 60 s

## Systems

| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 3 | 3/3 (100%) | 44%–100% | 100% ± 0% (runs=1) | 100% | 74.21 / 81.76 | 0 | 0 | 0 | 4770.333 (4373.333 / 397) | 2 | 0.00507 |

## Per fault (recovered / n)

| Fault | full | no_rag | no_memory | no_replan | b1_single_shot | b0_restart_all |
|---|---|---|---|---|---|---|
| F01 | 1/1 | – | – | – | – | – |
| F05 | 1/1 | – | – | – | – | – |
| F12 | 1/1 | – | – | – | – | – |
