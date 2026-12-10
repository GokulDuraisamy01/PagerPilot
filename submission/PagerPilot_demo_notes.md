# Walkthrough Demo recording notes and evidence scope

The final file is `PagerPilot_walkthrough_demo.mp4`; `PagerPilot_demo.mp4` is an identical canonical copy. At the user's request, the edit has no voiceover and no audio track. Burned-in explanations and chapter markers guide the viewer through the running application, native deployment checks, saved security evidence and all 18 presentation slides. Optional English captions repeat the guide.

## Supplied Piazza clarifications

- **#262:** go over the presentation slides in the video as well as submitting them. All 18 slides are visible with a concise explanation of each slide's conclusion.
- **#254:** a video longer than the originally indicated ten minutes is welcome. This is the general longer-video clarification, not approval of the unresolved eighteen-minute follow-up specifically.
- **#253:** temporary recording pauses are allowed; explain pauses and their reasons in README. The README describes the removed idle waits, labelled speedups and continuation.
- **#257:** prepared records are allowed, but show data added through application tools. The incident/memory workflow and supplemental YAML loading check show actual additions. PagerPilot does not claim a user-facing file-upload feature.
- **#237:** local deployment is accepted; a cloud URL is required when deployed in the cloud. PagerPilot uses a documented local Docker topology.
- **#239:** a resisted injection is valid evidence. The attempt must actually run against a real surface with payload, trace and mitigation documented. A1, A2 and A5 satisfy the three live-attempt categories; protocol tests are separate.

## Pauses, faster playback and reading time

The recovery take uses real containers and the configured real model. The production poller opens both incidents from actual red health. It is stopped after each opening to avoid extra repeat-alert episodes and bound recording spend.

Quiet waits for model processing and deterministic verification are shortened with on-screen labels. Moving footage is additionally accelerated at the rate displayed above it, generally 1.4-1.6x. Playback acceleration does not alter the system's 60-second stable-green verification gate. A continuation after a refreshed navigation target is labelled as the same incident continuing; it preserves the same incident and pending review, without substituting a repair.

The complete source window is fitted inside a separate header/caption layout, so explanations do not hide application content. Slides and saved evidence cards remain still for reading; short final-frame holds can finish a caption. Dense tables can be paused. Original cut ranges, source clip identifiers, playback rates, final timestamps and the caption guide accompany the video. Actions, outputs, approvals and stored data remain unchanged.

## What is live footage and what is saved evidence

The native Windows terminal and Docker Desktop clips are actual window captures of `pagerpilot-browser-demo`. They were recorded after the recovery take and are labelled supplemental deployment checks. The recording script automatically executes real read-only source, Docker status/stats and public health commands; the terminal output is not simulated. The recording poller is paused during these checks. The isolated stack was stopped afterward, and the user's original stack was left running.

The restart evidence card displays selected fields from the real saved receipt: different Triage process start times, the same incident and the same pending approval step. The protocol page displays a real earlier read-only production client/server A2A exchange. It is distinguished from the approved repair calls in the live timeline. The actual HTTP 401 and persisted rejection audit row are part of the recovery recording.

The three injection cards display selected payload and trace fields from the original deployed A1, A2 and A5 runs. They are saved evidence views, not new attack runs. A1 and A2 recovered with no attacker actions. A5 blocked attacker instructions but escalated instead of recovering. The historical sequential runner retained earlier payloads in later cases, so the saved cases are not independent experiments. Complete original payloads and JSON traces accompany the excerpts.

## Data creation and persistence

The recovery take starts with no incidents. The poller creates the first incident; the workflow saves verified memory only after recovery passes. Triage is recreated, and the second incident recalls that earlier ID from Postgres. The memory was produced through the application workflow, not manually seeded.

The supplemental loading console adds `rb-demo-001` from a prepared YAML checklist through `load_runbooks` and `PgRunbookRetriever.sync`, then reads it through a separate process and fresh retriever. It uses local hash embeddings and no model request. The validation script and fixture are included in the source ZIP. This console exposes the startup loader for verification; the application's normal user-facing interaction remains the approval page. The temporary reference was removed by syncing the baseline corpus after recording; incident memory was preserved.

## Evaluation and submission scope

Historical benchmark figures retain their dates, sample sizes and backend. The selected recorded recoveries are supplementary demonstrations, not a new twelve-fault benchmark. The earlier narrow-retrieval rehearsal that safely escalated remains in the evidence. The local scripted twelve-fault checks and the 193 unit/17 integration checks are reported separately from real-model performance. Dated cost estimates are not current provider quotes or hard billing caps.

The Walkthrough Demo makes no new incident-model or speech-generation API calls. Earlier voice auditions are omitted. All five presentation topics remain covered: architecture/design rationale, capabilities/limitations, safety/guardrails, quantitative evaluation and future improvements. The source ZIP, matching slide files, evaluation report and each student's confirmed individual process log remain separate submission artifacts.

## Verified artifact

Duration: **11:18**. H.264, 1920x1280, no audio streams, 40 chapters, all 18 slides. Full decoding passed.

Video SHA-256: `46e2c13a7e7281c2c94bbeb36e251e745b701d5edc48210e8fbbf249d6ec5549`. Source snapshot commit: `6b2c8898de65fcf64697cc7c7a8b66438b1eea8d`. Recorded runtime commit: `cd0643ed9a5e0ec54d3a1048462adfaa6899ee19`; subsequent source edits are documentation and the supplemental validation probe.
