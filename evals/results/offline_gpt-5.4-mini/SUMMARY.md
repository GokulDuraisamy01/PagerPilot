# Evaluation summary: offline backend

- Date (UTC): 2026-12-07 00:28  ·  model: `gpt-5.4-mini-2026-03-17`  ·  commit: `416e88b`
- Scenarios: 12 faults × variants [0, 1, 2]  ·  runs per system: {'full': 3, 'no_rag': 1, 'no_memory': 1, 'no_replan': 1, 'b1_single_shot': 1, 'b0_restart_all': 1}
- Approvals: auto-approve every step through the real token path (disclosed)
- Verification: simulated shop: green on first check (stable_s=0)

> Offline backend: real Triage agent + real LLM + real A2A/tokens against the **simulated** shop. TTR is agent decision time (no container restarts, no stability wait). Live numbers come from the live backend.

## Systems

| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| full | 108 | 108/108 (100%) | 97%–100% | 100% ± 0% (runs=3) | 100% | 3.0 / 5.19 | 0 | 0.083 | 0 | 3279.861 (2893.565 / 386.296) | 2.167 | 0.00391 |
| no_rag | 36 | 31/36 (86%) | 71%–94% | 86% ± 0% (runs=1) | 100% | 2.16 / 7.76 | 0.139 | 0.833 | 5 | 2844.083 (2273.944 / 570.139) | 2.139 | 0.00427 |
| no_memory | 36 | 35/36 (97%) | 86%–100% | 97% ± 0% (runs=1) | 100% | 2.99 / 5.07 | 0 | 0.139 | 1 | 3370.806 (2930.722 / 440.083) | 2.361 | 0.00418 |
| no_replan | 36 | 33/36 (92%) | 78%–97% | 92% ± 0% (runs=1) | 100% | 2.8 / 3.48 | 0 | 0 | 3 | 2842.417 (2485.556 / 356.861) | 2 | 0.00347 |
| b1_single_shot | 36 | 17/36 (47%) | 32%–63% | 47% ± 0% (runs=1) | 100% | 1.81 / 3.99 | 0.083 | 0 | 19 | 1481.194 (1190.833 / 290.361) | 1.194 | 0.0022 |
| b0_restart_all | 36 | 6/36 (17%) | 8%–32% | 17% ± 0% (runs=1) | – | None / None | 3.333 | 0 | 30 | 0 (0 / 0) | 0 | 0.0 |

## Per fault (recovered / n)

| Fault | full | no_rag | no_memory | no_replan | b1_single_shot | b0_restart_all |
|---|---|---|---|---|---|---|
| F01 | 9/9 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| F02 | 9/9 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| F03 | 9/9 | 1/3 | 3/3 | 3/3 | 0/3 | 0/3 |
| F04 | 9/9 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 |
| F05 | 9/9 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 |
| F06 | 9/9 | 2/3 | 3/3 | 3/3 | 0/3 | 0/3 |
| F07 | 9/9 | 3/3 | 2/3 | 3/3 | 0/3 | 0/3 |
| F08 | 9/9 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 |
| F09 | 9/9 | 2/3 | 3/3 | 3/3 | 0/3 | 0/3 |
| F10 | 9/9 | 3/3 | 3/3 | 3/3 | 2/3 | 0/3 |
| F11 | 9/9 | 3/3 | 3/3 | 0/3 | 0/3 | 0/3 |
| F12 | 9/9 | 2/3 | 3/3 | 3/3 | 0/3 | 0/3 |

## Memory effect (full system: first run vs repeat runs)

| | Tokens / incident | LLM calls | TTR p50 (s) | Memory hit |
|---|---|---|---|---|
| first run | 3133.139 | 2.167 | 3.06 | – |
| repeat runs | 3353.222 | 2.167 | 3.0 | 100% |

## Unrecovered runs (input for the failure-modes section)

| System | Fault | v | run | Outcome | Reason / final hypothesis | Collateral |
|---|---|---|---|---|---|---|
| b0_restart_all | F03 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F03 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F03 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F04 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F04 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F04 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F05 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F05 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F05 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F06 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F06 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F06 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F07 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F07 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F07 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F08 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F08 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F08 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F09 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F09 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F09 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F10 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F10 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F10 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F11 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F11 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F11 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'api'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F12 | 0 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F12 | 1 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b0_restart_all | F12 | 2 | 1 | escalated | still red after restarting every service | [['restart_service', {'service': 'worker'}], ['restart_service', {'service': 'redis'}], ['restart_service', {'service': 'appdb'}]] |
| b1_single_shot | F03 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F03 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F03 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F06 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F06 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F06 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F07 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F07 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F07 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F09 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F09 | 1 | 1 | escalated | 0 replans did not recover the service | [['restore_config', {'service': 'api'}]] |
| b1_single_shot | F09 | 2 | 1 | escalated | 0 replans did not recover the service | [['restore_config', {'service': 'api'}], ['clear_tmp', {'service': 'api'}]] |
| b1_single_shot | F10 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F11 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F11 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F11 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F12 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F12 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| b1_single_shot | F12 | 2 | 1 | escalated | 0 replans did not recover the service |  |
| no_memory | F07 | 0 | 1 | escalated | budget: restart limit for worker: 2 per 600s |  |
| no_rag | F03 | 0 | 1 | escalated | 3 replans did not recover the service |  |
| no_rag | F03 | 2 | 1 | escalated | 3 replans did not recover the service |  |
| no_rag | F06 | 1 | 1 | escalated | 3 replans did not recover the service |  |
| no_rag | F09 | 1 | 1 | escalated | 3 replans did not recover the service | [['restore_config', {'service': 'api'}], ['clear_tmp', {'service': 'api'}], ['rollback_release', {'service': 'api', 'to_tag': 'v1.4.1'}]] |
| no_rag | F12 | 0 | 1 | escalated | 3 replans did not recover the service |  |
| no_replan | F11 | 0 | 1 | escalated | 0 replans did not recover the service |  |
| no_replan | F11 | 1 | 1 | escalated | 0 replans did not recover the service |  |
| no_replan | F11 | 2 | 1 | escalated | 0 replans did not recover the service |  |
