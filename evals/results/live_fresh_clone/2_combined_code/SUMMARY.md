# Evaluation summary: live backend

- Date (UTC): 2026-12-10 05:25  ·  model: `gpt-5.4-mini-2026-03-17`  ·  commit: `33772de`
- Scenarios: 3 faults × variants [0]  ·  runs per system: {'full': 1}
- Approvals: auto-approve every step through the real token path (disclosed)
- Verification: live: all services green and stable for 60 s

## Systems

| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 3 | 2/3 (67%) | 21%–94% | 67% ± 0% (runs=1) | 100% | 143.69 / 202.69 | 0 | 1 | 1 | 20394.333 (18823.333 / 1571) | 6 | 0.02119 |

## Per fault (recovered / n)

| Fault | full | no_rag | no_memory | no_replan | b1_single_shot | b0_restart_all |
|---|---|---|---|---|---|---|
| F05 | 1/1 | – | – | – | – | – |
| F06 | 0/1 | – | – | – | – | – |
| F09 | 1/1 | – | – | – | – | – |

## Unrecovered runs (input for the failure-modes section)

| System | Fault | v | run | Outcome | Reason / final hypothesis | Collateral |
|---|---|---|---|---|---|---|
| full | F06 | 0 | 1 | escalated | 3 replans did not recover the service |  |
