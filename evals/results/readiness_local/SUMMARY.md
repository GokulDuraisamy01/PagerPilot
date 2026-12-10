# Local container validation

Real shop containers and the production Triage, approval, A2A, Remediation, PostgreSQL and Redis paths were exercised. The model was a LOCAL SCRIPTED fixture with known answers and the stability window was 3 seconds. These results validate wiring and safety controls; they do not measure model reasoning, billing, or production recovery reliability.

The final fault-specific checks recovered 12/12 scripted faults. They were collected across a full-matrix attempt and a resumed F09-F12 run, not a single uninterrupted benchmark. Two initial F09 attempts are retained in `fixture_initial/`: one fixture/citation mismatch and one stale-episode detection failure. Both are explained there. No production guard was disabled.

| Fault | Final outcome | Mutations executed | Replans |
|---|---|---|---|
| F01 | resolved | `restart_service {"service": "redis"}` | 0 |
| F02 | resolved | `restart_service {"service": "appdb"}` | 0 |
| F03 | resolved | `restore_config {"service": "worker"}; restart_service {"service": "worker"}` | 0 |
| F04 | resolved | `rollback_release {"service": "api", "to_tag": "v1.4.2"}` | 0 |
| F05 | resolved | `terminate_backends {"app_name": "rogue_report"}` | 0 |
| F06 | resolved | `terminate_backends {"app_name": "nightly_etl"}` | 0 |
| F07 | resolved | `move_to_dead_letter {"job_id": "job:6f1c2a0e-1111-4c3b-9d2e-0a0b0c0d0e0f"}; restart_service {"service": "worker"}` | 0 |
| F08 | resolved | `clear_tmp {"service": "api"}` | 0 |
| F09 | resolved | `set_chaos_flag {"flag": "leak", "value": "off"}` | 0 |
| F10 | resolved | `set_chaos_flag {"flag": "latency", "value": "off"}` | 0 |
| F11 | resolved | `restart_service {"service": "redis"}; restart_service {"service": "worker"}` | 1 |
| F12 | resolved | `restore_config {"service": "api"}; restart_service {"service": "api"}` | 0 |

F01 exercises a second retrieval round. F11 requires a new plan after Redis recovery. The driver honors the real restart-storm window and rejects any superseded test approval through the real UI after a clean reset. Historical real-model results remain in the separately dated result directories.
