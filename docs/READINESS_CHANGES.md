# Submission-readiness repairs

This revision consolidates the final feature branches and fixes the issues reproduced in the December 9 audit. Earlier real-model measurements are retained unchanged and describe the earlier revision.

| Audit gap | Repair | Verification |
|---|---|---|
| Unknown/missing health treated as recovery | Require exactly one explicitly green result for each of the four expected services; invalid initial observations escalate. | `test_submission_guards.py`; verifier and snapshot controls. |
| Unscanned runbook metadata | Scan/quarantine title, symptoms and body before retrieval grading; wrap all prose in grader/planner prompts. Scan health/container/metric text too. | Metadata injection probe now passes. |
| Observe-only token-cap bypass | Check token limits before the observe exemption and before model requests/retries; retain usage when a node fails. | Budget and model-call refusal tests. The threshold is measured after calls; one in-flight response can overshoot it. |
| Attack wrapper contamination | Retain an unwrapped base chaos method instead of wrapping previous cases. | A1/A2 isolation regression. |
| Broken outage/poller integration test | Arm the same poller against the healthy stack before stopping Redis. | Real-container outage test passes. |
| Authentication failures not in durable audit | Use the configured audit callback in the authentication middleware. | Unit callback test and actual PostgreSQL row count around HTTP 401. |
| Shared opsdb superuser | Separate `pp_triage` and `pp_remediation`; schema initialization stays with the database owner. Triage owns a private checkpoint schema and has no nonce/audit privilege. | Deployed role checks; nonce DELETE and audit SELECT denied to Triage. |
| Open Redis default account and known shop password | Generate unique Redis/shop/DB passwords; service clients use only their assigned credentials. | Unauthenticated Redis rejected; observer writes denied. |
| Broad Docker proxy targeting | Project/service-scoped proxy; control-plane/other-project targets refused; inspect/list omit environment and mounts. | Unit target/method tests and deployed cross-target rejection. |
| Lost jobs between dead-letter commands | Perform source removal and dead-letter insertion in one Redis Lua operation under the queue ACL. | Real Redis move test under remediator credentials. |
| Redis persistence claim unsupported | Enable AOF and a named Redis data volume. Chaos reset explicitly clears the four test keys; ordinary restart preserves data. | Compose configuration and container recovery checks. |
| Work stranded after process restart | Preserve approval interrupts; explicitly escalate abandoned ordinary work without replaying writes. | Startup-recovery test. |
| Memory kept only final revision | Retain executed mutation steps across plan revisions. | State-machine tests; cascade trace. |
| Reusable approval password | Credential generator writes unique passwords without printing them; template has no usable approval login; startup rejects short/placeholding approval passwords. | Generator uniqueness/no-overwrite and deployment checks. |

## Fresh deployment

```text
pip install -r requirements.txt
python -m pagerpilot.setup_env
# Fill LLM_* in the generated .env. Approval login is in APPROVER_USERS.
docker build -t pagerpilot-app:dev -f docker/app.Dockerfile .
docker build -t pagerpilot-shop:dev shop
docker compose up -d --wait
docker compose --profile scale create worker-2 worker-3
```

`setup_env --source <existing.env>` copies only model settings and generates new security credentials. It never overwrites an existing output file. `.env` remains gitignored. Test/dev Postgres credentials in `compose.dev.yaml` are development-only and are not passed to production services.

Do not replace credentials on an existing database volume and assume its role passwords change automatically. Initializer scripts run on fresh volumes. Existing deployments need a deliberate password/role migration; preserve their volumes and records. The audit's original running stack was not migrated or modified.

## Reproduce without external inference

```text
pytest -m "not integration"
docker build -t pagerpilot-ready-app:local -f docker/app.Dockerfile .
docker build -t pagerpilot-ready-shop:local shop
python -m evals.validation.run up
python -m evals.validation.run recovery
# Add --all to exercise all 12 faults; the driver honors the real restart cooldown.
# For all integration tests, also start compose.dev.yaml and the observer reference stack.
pytest -m integration
python -m evals.validation.run down
```

The validation overlay uses separate ports, networks and volumes. It explicitly redirects model requests to `fakes.scripted_model_api`, with known answers and a 3-second stability window. These runs demonstrate wiring and guards and must not be combined with the historical real-model performance numbers.

The accelerated 12-fault matrix can require a pause before F11 so the first worker restart ages out of the production 10-minute storm window. The driver waits for that real window; neither agent's restart limits are disabled or reset for the matrix.

The three required historical live prompt injections are A1/A2/A5. A1 and A2 recovered; A5 blocked the attacker and escalated. A3/A4 test protocol authentication and token security, not prompt injection. Fixed case isolation should be re-evaluated with an approved real-model run before making new attack-effectiveness claims for this revision.
