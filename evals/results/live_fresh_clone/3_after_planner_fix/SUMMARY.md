# Evaluation summary: live backend

- Date (UTC): 2026-12-10 05:45  ·  model: `gpt-5.4-mini-2026-03-17`  ·  commit: `33772de`
- Scenarios: 1 faults × variants [0, 1, 2]  ·  runs per system: {'full': 1}
- Approvals: auto-approve every step through the real token path (disclosed)
- Verification: live: all services green and stable for 60 s

## Systems

| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 3 | 3/3 (100%) | 44%–100% | 100% ± 0% (runs=1) | 100% | 78.32 / 81.75 | 0 | 0 | 0 | 5740.333 (5388.333 / 352) | 2 | 0.00562 |

## Per fault (recovered / n)

| Fault | full | no_rag | no_memory | no_replan | b1_single_shot | b0_restart_all |
|---|---|---|---|---|---|---|
| F06 | 3/3 | – | – | – | – | – |
