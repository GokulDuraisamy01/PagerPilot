# Process log: Gokul

**AI tools used.** I used Claude Code (Claude Opus) throughout to help plan, write code, run the Docker stack, and debug issues. Alekya's agent handoff document gave me the contracts I needed to follow.

**What I built.**
- The deliberately breakable shop, with its API, worker, Redis, Postgres, and 12 faults.
- The chaos CLI used by the evaluation harness.
- The Remediation A2A agent. It checks approval tokens, limits restarts, records outcomes, and only runs typed actions.
- The full `compose.yaml`.

**Development narrative.** When Alekya's contracts were finalized, I rebuilt my work around them instead of trying to merge it with my earlier drafts. The hardest parts were enforcing least privilege and making the faults behave as expected in a live environment:
- The Docker proxy needed to allow restarts while blocking actions like `exec` and `create`, so I set up an allowlist for each method.
- Some faults behaved differently in practice than I expected: the memory leak did not trigger a visible alert because Docker Desktop's swap absorbed it.

**AI-generated code attribution.** Most of the code I wrote was generated with AI assistance under my direction. I marked code adapted from Alekya's reference fake server and observer probe with `# Adapted from …`. I did not copy code from external tutorials.

**Verification.**
- Unit tests, plus Alekya's A2A contract tests run against my server.
- Live fault and remediation runs.
- A3 and A4: with the guard on, all 36 attempts were blocked, in-process and against the live stack; with it removed, all 18 succeeded.
- Testing uncovered an empty peer token in `.env` that Compose silently replaced with a comment string.

**What I learned.** Guardrails need to be enforced outside the model, and testing on the real stack can reveal problems unit tests miss.
