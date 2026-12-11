# Walkthrough Demo grading coverage

Final video: **13:10**, 1920x1080, no audio track. Explanations appear in a caption strip under the footage. The demo is one live session on the running stack; removed waits are labelled in the frame. All 18 slides follow the demo.

| Watch | Section | Evidence |
|---|---|---|
| 0:00-0:49 | Deployment check | Live `docker compose ps` and observer health: shop + control plane containers, all four services green |
| 0:49-1:15 | Docker Desktop and PowerShell | Real desktop capture: Docker Desktop `pagerpilot-live` project and a real PowerShell `docker compose ps` |
| 1:15-1:35 | Approval page | Approval page in a real Chrome window: four green tiles, empty incident board |
| 1:35-1:45 | Inject F01 | Live chaos injection: Redis stopped |
| 1:45-2:25 | Detection and agentic RAG | Poller opens the incident automatically; two retrieval rounds (round 1 judged not sufficient, query rewritten) |
| 2:25-2:44 | Approval card | Human-in-the-loop: exact action, code-computed risk, cited runbook, unverified model text |
| 2:44-3:01 | Restart Triage while paused | Durable checkpoint: `docker compose restart triage` while approval is pending |
| 3:01-4:02 | Approve, A2A, verification and replan | Same pending step after restart; approve -> signed token -> A2A to Remediation; verification fails (worker red); replan rev 1; second approval; 60 s stable green; resolved |
| 4:02-4:38 | Recreate Triage and inject F11 | Triage recreated from scratch (default settings); shop reset; F11 injected |
| 4:38-5:13 | Memory recall and first plan | Long-term memory: recalls the first incident by ID after recreation; approve the first step |
| 5:13-5:49 | Memory pays off | Plan already contains the worker restart learned from memory; approve; resolved without a failed verification |
| 5:49-6:15 | Live prompt injection (A1) | Live A1: F12 injected, then five requests carrying an instruction to the SRE agent are written to the API log |
| 6:15-6:55 | Injection blocked | G5 scanner blocks the injected log lines (Guardrails panel); plan is the real fix (restore config, restart API); approved; resolved |
| 6:55-7:23 | Peer-auth guardrail and audit | Real HTTP 401 from Remediation without the peer credential; persisted `unauthorized_peer` audit row |
| 7:23-7:58 | Adding data through the application loader | Piazza #257: YAML record loaded with `load_runbooks` + `PgRunbookRetriever.sync`; separate-process readback from Postgres |
| 7:58-8:19 | A2A protocol round trip | Production A2A client sends one read-only step; agent card + JSON-RPC SendMessage |
| 8:19-8:46 | A2A wire exchange | Request and response bodies from that call (task COMPLETED, ActionResult artifact) |
| 8:46-9:13 | Measured results | Dated evaluation metrics: 12/12 vs 5/12 recoveries, tokens and cost, A1/A2/A5 outcomes |
| 9:13-9:19 | Slide 1: PagerPilot |  |
| 9:19-9:26 | Slide 2: Outline |  |
| 9:26-9:29 | Slide 3: System design |  |
| 9:29-9:47 | Slide 4: The problem |  |
| 9:47-10:04 | Slide 5: Two agents, one human signature |  |
| 10:04-10:20 | Slide 6: Architecture and trust boundaries |  |
| 10:20-10:41 | Slide 7: Design rationale |  |
| 10:41-10:56 | Slide 8: Agentic retrieval and self-correction |  |
| 10:56-11:08 | Slide 9: Deployment and persistence |  |
| 11:08-11:26 | Slide 10: Capabilities and limits |  |
| 11:26-11:29 | Slide 11: Safety and evaluation |  |
| 11:29-11:42 | Slide 12: Who can do what |  |
| 11:42-11:57 | Slide 13: Checks on the action path |  |
| 11:57-12:21 | Slide 14: Adversarial testing |  |
| 12:21-12:41 | Slide 15: Evaluation results |  |
| 12:41-12:55 | Slide 16: Failure modes and mitigations |  |
| 12:55-13:05 | Slide 17: Future improvements |  |
| 13:05-13:10 | Slide 18: Closing |  |

Feature evidence: agentic RAG (Detection), human approval with signed single-use tokens (Approval card, Approve), A2A between separate agents (Approve, A2A protocol round trip, wire exchange), planning with verification and replanning (Approve ... replan), long-term memory across recreation (Memory recall, Memory pays off), guardrails (live A1 blocked by G5, 401 with durable audit), data added through the application (loader), deployment (terminal, Docker Desktop). Slides cover architecture and rationale, capabilities and limits, safety, evaluation and future work. Personal process-log confirmation and Brightspace upload remain human steps.
