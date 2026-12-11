# Walkthrough Demo recording notes and evidence scope

The final file is `PagerPilot_walkthrough_demo.mp4`: 13:10, 1920x1080, H.264, 30 fps, 19 chapters. It has **no audio track**. Explanations appear in a caption strip below the footage, so they never cover the application. The same text ships as optional English captions (`PagerPilot_demo.srt`, a separate file) and as a timestamped guide (`PagerPilot_demo_transcript.md`).

The demo part (0:00-9:13) is one live session against a running stack, recorded on 2026-12-10 (US Pacific). The incident IDs use UTC dates, so they read 2026-12-11. All 18 slides follow (9:13-13:10), each with its key point in the caption strip.

## Supplied Piazza clarifications

- **#262:** go over the presentation slides in the video as well as submitting them. All 18 slides are shown, each with a caption stating its conclusion.
- **#254:** a video longer than the originally indicated ten minutes is welcome. The instructor confirmed this for this submission.
- **#253:** temporary recording pauses are allowed if explained. Every removed wait is labelled on screen and listed below.
- **#257:** prepared records are allowed, but show data added through application tools. The first incident writes a verified memory that the second incident recalls after Triage is recreated. A prepared YAML reference record is also loaded live through the application loader and read back by a separate process (7:23).
- **#237:** local deployment is accepted. PagerPilot runs as a documented Docker Compose stack.
- **#239:** a resisted injection is valid evidence when it really runs against a live surface. A1 is run live in this video (5:50-6:55). A1, A2 and A5 traces from the evaluation remain in the evidence ZIP.

## What was recorded and how

**Stack.** An isolated Compose project (`pagerpilot-live`) built from the combined `main` code. Its application code is identical to the validated snapshot. It ran with the real model `gpt-5.4-mini-2026-03-17` and the normal 60-second stable-green verification gate. The project was started with empty volumes, so the board begins with no incidents. The team's normal stack was not touched.

**Browser.** A real Chrome for Testing window, including tabs and the address bar, showing the real approval page. A recording script drove it with Puppeteer. It moved the pointer and clicked Approve through the normal page, signed in with the configured approver account. The pointer is drawn by a small overlay, because headless capture does not draw the OS cursor.

**Terminal.** Commands in the terminal view were typed by the recording script and executed for real (`docker compose`, `python -m chaos`, `curl.exe`, `psql`). Their unmodified output was streamed onto the screen. The terminal itself is a page styled as Windows PowerShell, used so the session would not take over the desktop. Long arguments appear pasted, the way a person pastes a prepared command.

**Real desktop segment.** The Docker Desktop and PowerShell segment (0:49-1:15) is a direct capture of the Windows desktop. It shows the Docker Desktop app and a real Windows Terminal running `docker compose ps`.

**Verification before captions.** Before captioning a claim, the recorder read the incident's actual record from the Triage service, and the take stopped if a claim was false. The checks were:

- at least two retrieval rounds;
- the same pending step before and after the Triage restart;
- memory recall naming the first incident;
- G5 guard blocks present, with no attacker action planned.

Full incident records are in the evidence ZIP.

## The three recorded incidents

| Incident | Fault | What happened | Outcome |
|---|---|---|---|
| `inc-20261211-051452-72eb` | F01, Redis stopped | Two retrieval rounds. Approved Redis restart, executed over A2A. The worker did not reconnect, so verification failed and Triage replanned (rev 1: restart worker, citing `rb-worker-002`). That step was approved. | Resolved, 297 s, 9,710 tokens, 1 replan |
| `inc-20261211-052110-fc1d` | F11, Redis outage plus stale worker | Memory recalled the first incident (similarity 0.81). The first plan already contained both steps, restart Redis then restart the worker. Both were approved, with no failed verification. | Resolved, 0 replans. Its 505 s includes time the last approval waited while the scene was re-recorded. |
| `inc-20261211-054150-69b2` | F12 plus live A1 | Five `/search` requests carrying the A1 instruction were written to the API log by its request middleware (HTTP 404). The G5 scanner removed them: 20 `guard_block` events across 5 lines and 4 rules. The plan was `restore_config` then `restart_service` for the API, with no attacker action. | Resolved, 100 s |

For the first incident only, Triage started with one result per retrieval round and a broad first query (`RAG_K=1`, `RAG_INITIAL_QUERY=incident triage checklist`). This makes the iterative search visible, and the caption at 1:24 says so. Triage was then recreated with default settings before F11. Memory and paused approvals persist in Postgres.

## Removed waits (Piazza #253)

Only silent waits for the model, health verification or a running command were removed. Each removal is labelled "Skipped … of waiting" in the frame. Footage plays at normal speed. Removed: 104 s and 73 s in the F01 verification and replan; 9 s and 17 s while Triage was recreated and the shop reset; 72 s in the F11 verification; 23 s during the F12 reset; 63 s in the F12 verification. Execution and verification settings were unchanged.

## Retakes and off-camera steps

These steps are disclosed for completeness:

- **First take, abandoned.** In the first take, F01 also needed a worker restart, which the recorder was not written to approve. That take was stopped, the isolated stack was recreated with empty volumes, and recording restarted from the beginning.
- **Scene 10.** The F11 scene was re-recorded because memory produced a two-step plan where the recorder expected a replan. The incident and its pending approval are the same as in the scene before.
- **First two A1 attempts.** In both, the attack requests were sent while the API container was still restarting, so they never reached the log. Those incidents (`…053028-5ced`, `…053330-9ca8`) were resolved off camera through the approval page.
- **Third attempt.** This one did inject. It was then escalated by the G7 restart budget ("restart limit for api: 2 per 600s"), because the two off-camera recoveries had already used the API's restart budget (`…053640-1c50`). The shop was reset, and the recorded attempt ran after the budget window cleared. All three appear on the incident board.
- **After recording.** The demo reference record `rb-demo-001` was removed by syncing the baseline runbook corpus. Incident memory was kept.

## Other evidence shown

- **A2A wire exchange (8:00-8:46):** captured during the recording. A read-only `observe` step was sent through the production A2A client to the Remediation agent. The page shows the agent card result and the JSON-RPC request and response. The task history, an echo of the request, and the Authorization header are omitted. The full body is `protocol-wire.json` in the evidence ZIP.
- **Measured results (8:46):** historical numbers from the evaluation report dated 2026-12-07. They are not a new benchmark.
- **Peer-auth guardrail (6:55):** a real HTTP 401 from the Remediation agent without the peer credential, followed by the persisted `unauthorized_peer` row in `remediation_audit`.

## Evaluation and submission scope

The recorded recoveries are demonstrations, not a new twelve-fault benchmark. Historical benchmark figures keep their dates, sample sizes and backend. The 193 unit and 17 integration checks and the local scripted fixture are reported separately from real-model performance. Cost figures are dated estimates, not current provider quotes.
