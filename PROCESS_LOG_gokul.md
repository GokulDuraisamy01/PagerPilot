# Process log: Gokul

> DRAFT written with Claude from the project history. Gokul: rewrite it in your own words and check every claim before submitting. 200–300 words.

**AI tools used.** Claude Code (Claude Opus) for planning, writing code, running the Docker stack, and debugging. Alekya's agent handoff document defined the contracts that my side had to meet.

**What I built.**
- The deliberately breakable shop (api, worker, Redis, Postgres) with 12 faults.
- The chaos CLI that the evaluation harness drives (`list`, `reset`, `inject`, `status`).
- The Remediation A2A agent, which verifies approval tokens, enforces restart limits, audits every outcome, and runs only typed actions.
- The full `compose.yaml`.
- Attacks A3 and A4.

**Development narrative.** I started with a Day 1 skeleton. When Alekya's frozen contracts arrived, I rebuilt against them instead of merging my drafts. The hardest parts were least privilege and live behavior:
- The Docker proxy had to allow restarts but not `exec` or `create`, so I used a per-method allowlist.
- Faults that worked in theory failed live. The memory leak never showed red because Docker Desktop's swap absorbed it.

**AI-generated code attribution.** Most code on my side was AI-generated under my direction. Code adapted from Alekya's reference fake server and observer probe is marked `# Adapted from …`. No external tutorial code was copied.

**Verification.**
- Unit tests, plus Alekya's A2A contract tests run against my real server.
- Every fault injected live: it turned the right service red, and the correct remediation turned it green.
- A3/A4 run with the guard on and off, in-process and against the live stack (36/36 blocked).
- Testing also exposed a real bug: an empty peer token in `.env` that Compose silently replaced with a comment string.

**What I learned.** Guardrails only count if they're enforced outside the model. Live systems fail in ways unit tests can't predict, so the evaluation has to run on the real stack.
