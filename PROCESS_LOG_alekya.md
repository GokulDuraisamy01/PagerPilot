# Process Log: Alekya Ramani Nalagandla

> **DRAFT. Rewrite in your own words before submitting.** This log is graded as individual work (200–300 words).
> Facts below are accurate; everything in [brackets] must come from you.

**AI tools used.** Claude Code (Anthropic) in VS Code for design discussion, code generation, test writing and debugging. [Add any others you used, e.g. ChatGPT for reading the rubric.]

**Development narrative.** Our team chose PagerPilot from three candidate ideas because it has an objective success signal (health checks) and a visual demo. I owned the Triage side: the shared contracts and A2A protocol, the LangGraph graph (plan, verify, replan, approval pause), agentic RAG over 36 runbook chunks, Postgres/pgvector memory, the approval web page, and attacks A1, A2, A5, A6, A7. I built against a fake Remediation A2A server and an in-process shop simulator so I didn't have to wait for Gokul's stack. Later we rebalanced the split and I also took the read-only observer, the poller, and the evaluation harness. [Describe one decision you made or changed yourself.]

**AI-generated code attribution.** Most of the code in `pagerpilot/triage`, `pagerpilot/memory`, `pagerpilot/approval`, `pagerpilot/security`, `pagerpilot/a2a` and `evals/attacks/triage_attacks.py` was generated with Claude Code from my specifications and then reviewed and tested by me. No code was copied from tutorials or repositories.

**Verification.** 115 unit tests and 6 Postgres integration tests: retrieval hits the right runbook for all 12 faults; forged tokens, replays and tampered parameters are rejected; poisoned runbooks and forged memory rows are blocked; a paused approval survives a full process restart. Real-model attack runs (3 repeats, gpt-5.4-mini and gpt-4o-mini) are in `evals/attacks/TRIAGE_ATTACKS_REPORT.md`. Testing found real problems that were fixed: the scanner missed payloads split across two lines; the first real-model attack runs failed on a strict output format before the attack was tested (rerun after the fix); a citation rule wrongly blocked read-only steps; and an attack metric counted correct diagnoses as "poisoned". Testing the observer against real containers found two more: URL-encoded attack text in access logs bypassed the scanner, and an 8-second DNS delay for stopped containers slowed outage detection from seconds to about 45 s. The evaluation harness was first validated with an "oracle" planner that always knows the right fix (any failure means a harness bug); that check found a thread-safety bug in the in-memory incident store. [Add what you checked by hand, e.g. clicking through the F12 demo.]

**What I learned.** [Your own reflection, 2–3 sentences.]
