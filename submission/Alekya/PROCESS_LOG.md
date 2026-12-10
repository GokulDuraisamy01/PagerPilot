# Process Log: Alekya Ramani Nalagandla

I used Claude Code in VS Code for planning, implementation, debugging, and test generation. I also used Codex to review the assignment requirements, audit the branches, and identify and repair submission-readiness gaps. Most of my implementation was AI-assisted, including the Triage graph, retrieval, memory, approval interface, and evaluation harness. No external tutorial code was copied into these components.

My work focused on the part of PagerPilot that investigates an incident and decides what to do next. I worked on the shared contracts, A2A client, LangGraph workflow, runbook retrieval, persistent memory, and approval page. I also worked on the observer, poller, evaluation harness, and Triage-side attacks. Building against a simulator and a reference Remediation server made it possible to test that workflow before the complete shop was integrated.

The design choice I focused on was separating diagnosis from execution. Triage reads untrusted information and proposes actions, while Remediation validates and executes typed requests. Human approval connects the two through a token bound to the exact action and parameters.

Verification included unit tests, Postgres persistence tests, container integration checks, and inspection of saved incident and attack traces. These checks exposed issues that passing unit tests had missed, including stale health being treated as recovery, unscanned runbook metadata, and permissions that were broader than the architecture intended.

My main takeaway is that a safety claim needs evidence at each boundary. A convincing demo is useful, but checking the actual credentials, failure paths, and restart behavior gives a much clearer picture of whether the system is dependable.
