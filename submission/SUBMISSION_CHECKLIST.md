# Final submission checklist

The final application and deliverables are published on `main`, mirrored to `submission/readiness`. Use the [deliverable index](https://github.com/GokulDuraisamy01/PagerPilot/blob/main/submission/README.md), or submit the packaged source ZIP with its recorded source commit.

## Shared deliverables

- [x] Source, setup/run/deployment instructions and README Capability-to-Code Map.
- [x] Five implemented capabilities with code and tests: A2A, iterative RAG, planning/replanning, web approval, durable memory.
- [x] Enforceable safety boundaries, adversarial traces, quantitative evaluation report and cost analysis.
- [x] Technical presentation: 18 slides covering all five required topics. See `docs/slides/`.
- [x] Update the presentation against `READINESS_CHANGES.md`; regenerate matching PDF and PowerPoint exports and inspect the PDF rendering.
- [x] Record the live full-Chrome demonstration and a caption-guided walkthrough of all 18 slides. Piazza #262 requires discussing the slides; #254 welcomes a longer video.
- [x] Show all five claimed features actually triggering and one guardrail rejection in the recording.
- [x] Show new data added through the application loader and read back through a separate process; explain recording pauses in README as required by Piazza #253/#257.
- [ ] Confirm the final artifact/branch and video link in the Brightspace submission.

## Individual deliverables

- [ ] Alekya: read and confirm the 200-300 word `PROCESS_LOG_alekya.md` accurately reflects personal contributions and learning. It includes AI-tool disclosure and has no placeholders.
- [ ] Gokul: confirm and submit `PROCESS_LOG_gokul.md` as the individual process log.

## Verification gates

- [x] All five original audit regressions repaired and covered by tests.
- [x] Unit suite passes.
- [x] All 17 integration tests pass, including deployed least privilege and durable audit checks.
- [x] All 12 real-container faults recover with a LOCAL SCRIPTED model fixture. F11 replans; F01 exercises retrieval round two. These are plumbing checks, not model-performance measurements.
- [x] Historical real-model results, selected recording episodes and local scripted validation are labelled as separate datasets. Fresh independently isolated benchmarks are not claimed.
- [x] Verify the exact final ZIP/commit after the last change. Never include `.env`, runtime data, virtual environments, or test credentials.

## What remains intentionally limited

One incident is processed at a time. Scanner rules are heuristic. Memory embeddings are lexical. Interrupted ordinary work escalates after a restart rather than replaying possibly executed actions. A5's malformed-job case can still require a human. A model request already in flight can exceed the measured token threshold; additional requests and observations are then refused. None of the tests establishes arbitrary production reliability.

## Final recording

Submit `PagerPilot_walkthrough_demo.mp4` (13:10, no audio track; explanations in a caption strip under the footage). It is one live session on the running stack, followed by all 18 slides. It covers deployment (terminal and Docker Desktop), three real-model recoveries with replanning and memory recall, a live A1 prompt injection blocked by the G5 scanner, a 401 with its durable audit row, live reference loading, the A2A wire exchange and the measured results. Removed waits are labelled in the frame. Recording notes, a timestamped coverage map, captions and complete trace evidence accompany it. Each student must still confirm their personal process log, and the artifacts must be uploaded to Brightspace.
