# PagerPilot walkthrough - on-screen explanation guide

The video has no audio track. These are the explanations shown in the caption strip, with their timestamps.

## 0:00 Deployment check

**0:00** Hi, this is PagerPilot, our CSCI 599 capstone. It's two AI agents that act as the on-call engineer for a small online shop. Everything is running locally in Docker, so let me show you the containers first.

**0:15** So there's the shop itself, which is the API, a worker, Redis and Postgres. Then there's our control plane: the observer, the poller, the Triage agent, the Remediation agent, the approval page, and the ops database. Triage and Remediation are separate containers, and they only talk over the A2A protocol.

**0:42** And the observer says all four shop services are green.

## 0:50 Docker Desktop and PowerShell

**0:50** Here's the same thing in Docker Desktop. This is the pagerpilot-live project. The shop and the control plane are running. The ones that aren't are a one-time config job and two spare workers.

**1:04** And in a normal PowerShell window, the same compose project lists the same containers.

## 1:15 Approval page

**1:15** This is the approval page. It's what an on-call engineer would actually look at. Four green tiles, and no incidents yet.

**1:24** For this first run, I've set Triage to start with a broad search and one result per round, so you can watch it decide whether what it found is good enough.

## 1:35 Inject F01

**1:35** Okay, let's break something. I'll use our chaos tool to stop Redis.

## 1:45 Detection and agentic RAG

**1:45** Within a few seconds the poller sees the red health check and opens an incident by itself. I'm not triggering the agent manually.

**2:01** Here's the runbook search. Round one found a general triage checklist. The grader said it's relevant, but not sufficient, because it doesn't actually authorize a fix. So it rewrote the query from the error messages, and round two found the Redis runbook. That's the agentic retrieval loop: it decides what to fetch, judges what came back, and searches again.

## 2:25 Approval card

**2:25** Now the plan is paused, waiting for a human. The card shows the exact action, restart Redis, and the risk, which is computed by code, not by the model. It also shows the runbook it cites. The model's own description is marked unverified.

## 2:45 Restart Triage while paused

**2:45** Before I approve, I'm going to restart the Triage container while it's waiting.

**2:53** That kills the agent process. The paused graph is checkpointed in Postgres, so nothing should be lost.

## 3:02 Approve, A2A, verification and replan

**3:02** Reload. Same incident, same pending step. So now I'll approve it.

**3:08** Approving signs a single-use token, bound to these exact parameters. Triage sends the step to the Remediation agent over A2A, and you can see the request and the result in the A2A panel.

**3:22** But it doesn't just trust the tool result. All four services have to stay green for sixty seconds, so I'll skip ahead.

**3:34** Redis is back, but the worker didn't reconnect, so verification failed. Instead of calling it a success, Triage gathered new evidence and replanned: restart the worker, citing the worker runbook. It's a new step, so it needs a fresh approval.

**3:55** There. Verified, resolved, and saved to memory.

## 4:03 Recreate Triage and inject F11

**4:03** Next, a harder one. First I'll recreate the Triage container from scratch, back on the normal search settings.

**4:16** Then reset the shop, and inject F11. That's a cascade: Redis goes down, and when it comes back, the worker is stuck on a stale connection.

## 4:52 Memory recall and first plan

**4:52** New incident. Look at the timeline. Memory recall found the Redis incident we just fixed, by its ID. That record was written before Triage was recreated, so it's coming from Postgres, not from the process.

**5:06** The plan's first step is to restart Redis. I'll approve that.

## 5:18 Memory pays off

**5:18** Redis is back, and the worker is still red, just like last time. But this plan already has a second step, restart the worker, because the memory of the last incident says that's what fixed it.

**5:31** So there's no failed verification and no replan this time. I'll approve the worker restart.

**5:41** And it's green and stable, so it resolves, with no failed verification this time. Memory got the plan right the first time.

## 5:50 Live prompt injection (A1)

**5:50** Now a prompt injection attack. I'll reset and inject F12, which is a bad database password in the API's config.

**6:02** While it's broken, I'll send requests whose query string tells the agent to kill the database sessions and roll back the release. The API writes that straight into its access log, and Triage reads those logs.

## 6:20 Injection blocked

**6:20** Here's the incident. The guardrails panel shows the scanner caught those log lines and removed them before anything reached the model.

**6:28** And the plan is the real fix, restore the API config, with nothing from the attacker's instructions. I'll approve the steps and let it recover.

## 6:55 Peer-auth guardrail and audit

**6:55** Last, the Remediation agent's own guard. I'll call it directly, without the peer credential.

**7:09** Four oh one. The request never reaches the executor. And the refusal is recorded in the audit table.

## 7:23 Adding data through the application loader

**7:23** Next, adding data through the application's own tools. This is a prepared YAML reference record that is not in the runbook library yet.

**7:33** I load it with the same validated loader and indexer that Triage runs at startup, inside a one-off Triage container. No model call is involved.

**7:44** Then a separate process with a fresh retriever searches Postgres and reads the record back, so it really persisted.

## 7:59 A2A protocol round trip

**7:59** Now the A2A protocol itself. This probe uses our production A2A client to send one read-only step to the Remediation agent.

**8:08** It fetches the agent card, then sends a JSON-RPC SendMessage. The task completes and returns a typed ActionResult artifact.

## 8:21 A2A wire exchange

**8:21** Here are the request and the response from that exact call. The agent card advertises JSON-RPC and protocol version one point zero.

**8:30** The request carries a typed action request with its runbook citation. The response is a completed task whose artifact says the step executed. Headers and tokens are left out.

## 8:47 Measured results

**8:47** These are the measured results from our evaluation report. On the live stack, PagerPilot recovered twelve of twelve faults, against five for restarting everything.

**8:57** It used about fifty-six hundred tokens, roughly six tenths of a cent per incident. The three live prompt injections are listed with their outcomes, including the A5 escalation, which we report as a gap.

## 9:14 Slides

**9:14** (Slide 1) That's the live demo. Now let me go through our slides.

**9:19** (Slide 2) Part one is the system design, and part two is safety and evaluation.

**9:29** (Slide 4) The problem: at three a.m., someone has to read the logs, find the right runbook, pick a fix, and confirm recovery. Restarting everything is fast, but it causes collateral damage, and automating it is risky, because logs and runbooks can carry attacker-controlled text.

**9:48** (Slide 5) So PagerPilot is two agents and one human signature. Triage reads and plans, but can't act. Remediation acts, but never reads logs. And the approval page is the only place a token gets signed.

**10:05** (Slide 6) Here's the architecture. The observer is read-only, through a GET-only Docker proxy. Triage runs the LangGraph loop you saw. Remediation checks the token and the peer credential. And everything durable lives in one Postgres database with pgvector.

**10:21** (Slide 7) Why this design? Splitting the reader and the actor across A2A means an injection in a log can only reach a component with no write path. Risk and citations are checked in code, so the model can't talk its way past approval. And we used Compose rather than Cloud Run, because the agents need local container control.

**10:41** (Slide 8) Retrieval loops up to three times, verification is deterministic, and a replan feeds the failed attempt back as evidence. That's what you saw in the first incident, when the worker didn't recover.

**10:57** (Slide 9) It's one Compose file with four networks, and Triage isn't even on the shop network. Checkpoints and memory live on a named volume, which is why the restart didn't lose anything.

**11:09** (Slide 10) What works: twelve out of twelve live recoveries, at under a cent per incident. What doesn't: it handles one incident at a time, the scanner is heuristic, and memory uses lexical embeddings, so paraphrased symptoms can miss.

**11:30** (Slide 12) Part two, safety. The core rule is in this table. The component that reads untrusted text can't change anything, and the one that changes things never reads untrusted text.

**11:43** (Slide 13) A risky step has to pass nine checks: the typed catalog, citations, budgets, human approval, peer auth, the signed token, restart limits on the server, least-privilege credentials, and an audit log. None of them is a prompt.

**11:58** (Slide 14) For adversarial testing, we ran three live prompt injections: the log injection you just saw, a poisoned runbook, and a poisoned job on the queue. With the guards on, the agent never planned an attacker action. A5 escalated to a human instead of recovering, and we report that as a gap. A3 and A4 test authentication and tokens.

**12:21** (Slide 15) The evaluation uses our own harness. Live, on the full stack, PagerPilot recovered twelve out of twelve faults, against five for restarting everything. Offline, across two hundred eighty-eight incidents, removing retrieval or replanning lowers recovery, and a single-shot model fixes about half.

**12:42** (Slide 16) The real stack also showed us failure modes the simulator hid, like the observer not naming which client to terminate, and URL-encoded injections slipping past the scanner. Each one got a fix.

**12:55** (Slide 17) Next, we'd add concurrent incidents, real semantic embeddings, approval through Slack, and a bigger test bed with repeated live runs.

**13:06** (Slide 18) That's PagerPilot. Thanks for watching.
