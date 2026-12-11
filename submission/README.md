# Assignment 4 - final deliverables

The combined working application is on [main](../README.md), mirrored to `submission/readiness`.

| Deliverable | File | Included content |
|---|---|---|
| Working source | [Repository](../README.md) / [source ZIP](PagerPilot_submission.zip) | Setup, Compose deployment, capability-to-code map, guards, evaluation harness and traces |
| Demo video | [Walkthrough Demo MP4](PagerPilot_walkthrough_demo.mp4) | 13:10, one live session: deployment (terminal and Docker Desktop), five capabilities, live A1 injection blocked, 401 with audit row, reference loading, A2A wire exchange, measured results, then 18 slides |
| Presentation | [18-slide PDF](PagerPilot_Slides.pdf) / [PowerPoint](PagerPilot_Slides.pptx) | Architecture, capabilities/limits, safety, evaluation and future work |
| Evaluation report | [Markdown report](EVALUATION_REPORT.md) | Dated quantitative metrics, three live injection cases, actual traces, mitigations, failures and costs |
| Alekya's individual log | [PROCESS_LOG.md](Alekya/PROCESS_LOG.md) | 259 words including heading; personal confirmation required |
| Gokul's individual log | [PROCESS_LOG.md](Gokul/PROCESS_LOG.md) | 299 words including headings; personal confirmation required |

To download the video directly, use [the MP4 download](https://github.com/GokulDuraisamy01/PagerPilot/raw/refs/heads/main/submission/PagerPilot_walkthrough_demo.mp4).
It has no audio track. A caption strip under the footage and 19 chapters guide the walkthrough.

## Package checklist

- [x] Combined source and setup/deployment instructions included.
- [x] Final Walkthrough Demo MP4 included and fully decode-checked.
- [x] All five claimed features and an actual 401 with durable audit represented in the recording.
- [x] Terminal and Docker Desktop views, live data addition, a live prompt injection, and restart/memory evidence included.
- [x] All 18 slides included in the video, with matching PDF/PPTX supplied.
- [x] Evaluation report, A1/A2/A5 traces (A1 also run live in the video), costs and limitations included.
- [x] Both individual process-log files included.
- [x] Configured credentials excluded; `.env` and runtime files excluded.

## Supporting evidence

- [Timestamped grading coverage](PagerPilot_demo_coverage.md)
- [Recording/editing notes and Piazza mappings](PagerPilot_demo_notes.md)
- [Recording evidence ZIP](PagerPilot_demo_evidence.zip): incident records, A2A wire capture and recording scripts
- [Video verification](PagerPilot_demo_verification.json) and [package manifest](MANIFEST.json)
- [Caption guide with timestamps](PagerPilot_demo_transcript.md) and [optional captions](PagerPilot_demo.srt)
- [Readiness validation](VALIDATION.md): 193 unit and 17 integration tests; the 12-fault local scripted fixture is separate from real-model performance.

The source ZIP identifies its source snapshot commit. The packaged video/archive files are added in a following artifact commit, avoiding a recursive ZIP. Application code remains identical to the validated combined snapshot; subsequent changes concern documentation and packaging. Historical model results and selected recording episodes are not a new twelve-fault benchmark. The original attack runner's case-isolation limitation remains disclosed.

## Student steps still required

- [ ] Alekya confirms that her individual log accurately describes her contributions and learning.
- [ ] Gokul confirms that his individual log accurately describes his contributions and learning.
- [ ] Review the final uploaded video and submit the shared artifacts/links and individual logs to Brightspace.
