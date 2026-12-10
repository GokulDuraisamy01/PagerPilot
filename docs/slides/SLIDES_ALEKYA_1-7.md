# Slides 1–7 (Alekya): content for the technical presentation

Rubric reminders: a technically literate reader should be able to rebuild the architecture from the slides. Use direct register (no "leveraged", "utilized", "seamless"). Slides 8–13 are Gokul's (safety, attacks, evaluation, future work).

---

## Slide 1: The problem
**Title:** Incident response at 3 a.m. is slow and risky
- An outage needs someone to read logs, find the right runbook, pick a fix, apply it, and confirm recovery.
- The fast path (restart things until it's green) causes collateral damage and hides root causes.
- Automating it is dangerous: logs, job payloads and runbooks contain attacker-controllable text.
- **Goal:** an agent that diagnoses and fixes real faults, cannot be talked into unsafe actions, and asks a human before anything risky.

*Visual:* status board screenshot (api tile red) from `python -m pagerpilot.demo --fault F12`.

---

## Slide 2: What PagerPilot is (and why it's original)
**Title:** Two agents, one human signature
- Triage agent (LangGraph): reads, searches, plans, verifies. **Cannot act.**
- Remediation agent (A2A server): executes typed actions. **Never reads logs.**
- Human approval page: the only place an approval token can be signed.
- Not a chatbot or a personal assistant: an autonomous control loop over a real Docker stack with 12 scripted faults, including a red herring and a cascade.

---

## Slide 3: Architecture
*Visual:* the component diagram from the README (shop / control plane / opsdb), with arrows labelled:
- observer → Triage: read-only (GET-only Docker socket proxy)
- Triage → Remediation: A2A JSON-RPC `message/send`, bearer peer token
- Approval page → Triage: `/resume` with signed token
- Remediation → shop: typed actions with least-privilege credentials
- Everything durable in **opsdb** (Postgres + pgvector, named volume)

Speaker note: name the five tables: incidents, runbook_chunks, LangGraph checkpoints, incident_events, approval_nonces.

---

## Slide 4: Design rationale (why this topology fits this problem)
| Decision | Why |
|---|---|
| Split reader and actor across **A2A**, not function calls | A prompt injection in a log can only reach a component with no write path. The split is enforced by the network and by credentials, not by a prompt. |
| Human approval mints an **HMAC token** bound to action + params | A fooled or compromised Triage cannot forge or reuse approvals (single-use nonce, 5 min TTL, params hash). |
| **Risk computed by code** | The LLM can't downgrade risk to skip approval (A7). |
| Citations verified **in code** | The plan can only use runbook guidance actually retrieved and current. |
| Postgres for memory **and** checkpoints | One durable store: paused approvals and learned fixes survive restarts. |
| Docker Compose, not Cloud Run | Agents need local container control; least privilege is auditable in one file. |

---

## Slide 5: How Triage works (agentic RAG + self-correction)
*Visual:* the LangGraph flow
`open → gather → recall → retrieve (≤3 rounds) → plan → policy → approval ⏸ → dispatch (A2A) → verify → resolve`, with the replan loop `verify ✗ → replan → gather` and `escalate` exits.

- **RAG loop:** retrieve (pgvector + full-text, RRF) → scan + quarantine poisoned chunks → LLM grades relevance and *sufficiency* → rewrite query / narrow to a service → repeat.
- **Verify** is deterministic: all services green **and stable for 60 s**. No LLM judge.
- **Replan** feeds failed attempts back as evidence (F12: "restart appdb" executed, still red → restore api config).

*Screenshot:* the incident timeline showing Runbook search round 1/2, Plan rev 0, Replan, Plan rev 1.

---

## Slide 6: Deployment and persistence
- Compose services: shop (api, worker, redis, appdb), observer, poller, Triage, Remediation, approval page, opsdb.
- Four networks (shop, control, docker_ro, docker_rw): Triage is **not** on the shop network.
- Secrets per service: the signing secret goes **only** to the approval page and Remediation. Triage refuses to boot if it sees it.
- Durable: `opsdb_data` named volume, with LangGraph `AsyncPostgresSaver`. Tested: pause for approval → kill Triage → new process → approve → resolved; fix remembered.

---

## Slide 7: What works, what doesn't
**Works (with evidence):**
- 12/12 faults: correct runbook in top-3 retrieval (keyword and hybrid Postgres).
- F12 red herring recovered via replan through the web page (demo TTR 81 s in real time).
- Forged or tampered memory rows never recalled; poisoned runbooks quarantined; uncited or invalid steps dropped.
- Paused approval survives a full Triage restart (integration test).
- Attacks A1/A2/A5/A6, 3 runs × 2 models: with guards on, **0/24 payloads reached the model** and 24/24 recovered. With guards off, the weaker model copied forged memory 9/9 times and once executed an injected rollback (details: `evals/attacks/TRIAGE_ATTACKS_REPORT.md`; Gokul's slide 10 has the full table).
- *(Fill in from Gokul's harness: recovery rate ± std, TTR p50/p95, cost per incident.)*

**Limitations:**
- One incident at a time (repeat alerts join the open incident).
- Scanner is heuristic; G1/G2/G3/G6 are the hard boundaries.
- Hash embeddings are lexical; paraphrased symptoms can miss memory recall (OpenAI embeddings optional).
- Faults are self-built; scope is a 4-service stack.
