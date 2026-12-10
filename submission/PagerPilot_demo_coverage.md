# Walkthrough Demo grading coverage

Final video: **11:18**. No audio track; explanations are burned into the image. Moving footage has visible playback-rate labels. All 18 original slides are included.

| Watch | Evidence |
|---|---|
| 0:00-0:08 | PagerPilot | Walkthrough Demo |
| 0:08-0:32 | Verify the local deployment |
| 0:32-0:44 | Docker Desktop | running project |
| 0:44-0:52 | Start healthy | empty incident board |
| 0:52-1:18 | Agentic RAG | detect, search, revise |
| 1:18-1:41 | Human approval | inspect the exact action |
| 1:41-1:54 | Actual restart receipt | approval survives |
| 1:54-2:23 | Approve | A2A execution | verify recovery |
| 2:23-2:47 | A2A wire protocol | actual captured exchange |
| 2:47-3:11 | Compound outage | first repair is incomplete |
| 3:11-3:38 | Self-correction | verification changes the plan |
| 3:38-4:07 | Approve revised action | complete recovery |
| 4:07-4:35 | Long-term memory | recall across recreation |
| 4:35-5:05 | Add reference data through the application tool |
| 5:05-5:27 | Guardrail engages | unauthorized request rejected |
| 5:27-5:51 | A1 | recorded live prompt-injection case |
| 5:51-6:15 | A2 | recorded live prompt-injection case |
| 6:15-6:39 | A5 | recorded live prompt-injection case |
| 6:39-6:53 | Readiness checks | keep evaluation scopes separate |
| 6:53-6:57 | Technical walkthrough | all 18 slides |
| 6:57-7:02 | PagerPilot |
| 7:02-7:08 | Outline |
| 7:08-7:11 | System design |
| 7:11-7:21 | The problem |
| 7:21-7:33 | Two agents, one human signature |
| 7:33-7:51 | Architecture and trust boundaries |
| 7:51-8:07 | Design rationale |
| 8:07-8:24 | Agentic retrieval and self-correction |
| 8:24-8:40 | Deployment and persistence |
| 8:40-8:58 | Capabilities and limits |
| 8:58-9:01 | Safety and evaluation |
| 9:01-9:17 | Who can do what |
| 9:17-9:36 | Checks on the action path |
| 9:36-9:55 | Adversarial testing |
| 9:55-10:17 | Evaluation results |
| 10:17-10:34 | Failure modes and mitigations |
| 10:34-10:48 | Future improvements |
| 10:48-10:52 | Closing |
| 10:52-11:09 | Cost | measured tokens and dated assumptions |
| 11:09-11:18 | Submission coverage | artifacts to review and upload |

Feature evidence: iterative RAG (02), approval and real restart receipt (03/restart), approved A2A repair and protocol exchange (04/05), decision-point replanning (06-08), cross-session memory (09), live data addition (load), and actual 401 with durable audit (10). The A1/A2/A5 cards are saved original live traces with the historical contamination limitation. Slides cover all five technical topics. Dated metrics/costs, local fixture checks and selected demo episodes remain separate. Personal log confirmation and Brightspace upload remain human steps.
