# PagerPilot recording plan and final Walkthrough Demo

Record the actual application with a real configured model. The local scripted fixture is for automated plumbing checks and must not be presented as real-model behavior. Never show `.env`, passwords, authorization headers, or approval tokens on screen.

Final artifact: `PagerPilot_walkthrough_demo.mp4` (13:10). It is one live captioned session on an isolated stack, followed by all 18 slides. See `docs/RECORDING_NOTES.md` for how it was recorded. Piazza #254 welcomes a longer video, and #262 requires going over the slides. Before any fresh take, use a prepared isolated stack, check four-service health and verify capture. Label skipped waits. The remaining sections document the original recovery recording procedure.

If the older `pagerpilot` stack is already running, use the isolated real-model overlay. After building the two normal images, set these in Windows PowerShell from the repaired project folder:

```powershell
$env:COMPOSE_PROJECT_NAME='pagerpilot-demo'
$env:COMPOSE_FILE='compose.yaml;compose.demo.yaml'
$env:OBSERVER_PUBLIC_URL='http://127.0.0.1:19200'
$env:TRIAGE_PUBLIC_URL='http://127.0.0.1:19300'
docker compose up -d --wait
docker compose --profile scale create worker-2 worker-3
```

Open `http://127.0.0.1:18080`. This uses new project volumes and the generated credentials in this copy's `.env`. The validation stack must be stopped first because it uses the same alternative ports. On macOS/Linux, use `export` and join the two Compose filenames with `:`. Subsequent chaos commands must run in that same shell so project and observer settings remain consistent. This overlay uses the real configured model; the automated validation overlay uses the local fixture instead.

| Time | Action on screen | Evidence |
|---|---|---|
| 0:00-0:35 | Introduce the four-service shop and separate Triage/Remediation processes. | Original problem, architecture and trust boundaries. |
| 0:35-2:15 | Inject F01. Show the incident's RAG rounds, canonical action and risk. While approval is pending, restart Triage, reload the page and approve. | Iterative RAG, durable approval pause, human approval and A2A execution. |
| 2:15-2:45 | Show all four services recovered and the verification event with the 60-second stability window. | Deterministic verification and durable incident memory write. |
| 2:45-6:30 | Reset, then inject F11. Approve the Redis repair. Show verification still failing for worker, the revised plan, and the worker repair. | Actual self-correction, not a fixed chain; new evidence changes the plan. |
| 6:30-8:00 | Restart Triage, reset and repeat F01. Open memory recall and show a prior verified incident from before the restart. Approve and show recovery. | Cross-session memory survives the restart. Do not claim token savings; the benchmark did not show that. |
| 8:00-8:30 | Send a request to Remediation without peer authentication and show HTTP 401 plus the persisted audit row. | A code-enforced guardrail engaging. |
| 8:30-9:00 | State the historical live result and its sample size; name one remaining limitation. | Honest evaluation and scope. |

For a transparent RAG demonstration, set `RAG_K=1` and `RAG_INITIAL_QUERY=incident triage checklist` before recreating Triage. The initial search deliberately starts broad. The real grader must recognize that an observation-only checklist is insufficient and choose a more specific query. Show both rounds; if the real run does not do so, rehearse an insufficient-first-search scenario before recording. Return both settings to their defaults afterward.

Useful commands, from the project root:

```text
python -m chaos reset
python -m chaos inject F01
docker compose restart triage
python -m chaos reset
python -m chaos inject F11
```

Use the approval board's Runbook search, A2A traffic and Guardrails engaged panels to make behavior visible. A slide explaining a feature does not substitute for showing it operating.

Export to MP4; verify duration, audio, legibility and that every feature is visible. Open a hosted link in a signed-out browser before submitting it. No public live application endpoint is required.
