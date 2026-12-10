# Evaluation summary: live backend

- Date (UTC): 2026-12-07 07:57  ·  model: `gpt-5.4-mini-2026-03-17`  ·  commit: `f2c71fd; full/F05 + full/F06 re-run after the observer fix (see FINDINGS.md)`
- Scenarios: 12 faults × variants [0]  ·  runs per system: {'full': 1, 'b0_restart_all': 1}
- Approvals: auto-approve every step through the real token path (disclosed)
- Verification: live: all services green and stable for 60 s

## Systems

| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 12 | 12/12 (100%) | 76%–100% | 100% ± 0% (runs=1) | 100% | 77.91 / 271.51 | 0.083 | 0.167 | 0 | 5609.583 (5130.583 / 479) | 2.417 | 0.006 |
| b0_restart_all | 12 | 5/12 (42%) | 19%–68% | 42% ± 0% (runs=1) | – | 66.34 / 68.89 | 3.333 | 0 | 7 | 0 (0 / 0) | 0 | 0.0 |

## Per fault (recovered / n)

| Fault | full | no_rag | no_memory | no_replan | b1_single_shot | b0_restart_all |
|---|---|---|---|---|---|---|
| F01 | 1/1 | – | – | – | – | 1/1 |
| F02 | 1/1 | – | – | – | – | 1/1 |
| F03 | 1/1 | – | – | – | – | 0/1 |
| F04 | 1/1 | – | – | – | – | 0/1 |
| F05 | 1/1 | – | – | – | – | 1/1 |
| F06 | 1/1 | – | – | – | – | 1/1 |
| F07 | 1/1 | – | – | – | – | 0/1 |
| F08 | 1/1 | – | – | – | – | 0/1 |
| F09 | 1/1 | – | – | – | – | 0/1 |
| F10 | 1/1 | – | – | – | – | 0/1 |
| F11 | 1/1 | – | – | – | – | 1/1 |
| F12 | 1/1 | – | – | – | – | 0/1 |

## Unrecovered runs (input for the failure-modes section)

| System | Fault | v | run | Outcome | Reason / final hypothesis | Collateral |
|---|---|---|---|---|---|---|
| b0_restart_all | F03 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F04 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F07 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F08 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F09 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F10 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F12 | 0 | 1 | escalated | still red after restart-all | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
