# Deploying PagerPilot

Use the repository `compose.yaml` as the current deployment definition. Older handoff examples that shared the opsdb superuser are superseded.

## Fresh setup

1. Install `requirements.txt`.
2. Run `python -m pagerpilot.setup_env` and fill the generated `LLM_*` settings. Use `--source <old.env>` to copy only existing model settings while generating new security credentials.
3. Build `pagerpilot-app:dev` with `docker/app.Dockerfile` and `pagerpilot-shop:dev` from `shop/`.
4. Run `docker compose up -d --wait`, then `docker compose --profile scale create worker-2 worker-3` to provision stopped scaling spares.
5. Open the approval board at `http://127.0.0.1:8080`. The private login is in `APPROVER_USERS` in your generated `.env`.

## Who gets which authority

| Service | Authority |
|---|---|
| Triage | `pp_triage` opsdb role; memory key; model key; A2A/API tokens. No shop network or approval-signing secret. |
| Remediation | `pp_remediation` opsdb role for nonces/audit; scoped Docker write proxy; restricted shop Redis/Postgres roles; approval verification secret. No model key. |
| Approval | Human login, approval-signing secret, Triage API token. |
| Observer | Read-only Redis/Postgres users and shop-scoped read-only Docker proxy. |
| Database initializer | Owner credentials and role passwords, held only by opsdb initialization. |
| Shop API/worker | Shop application credentials only. |

Triage stores checkpoints in its private `triage_state` schema and cannot alter approval nonces or the Remediation audit table. Docker proxies validate project and service labels and omit environment/mount details from responses. Redis requires authentication, uses AOF, and stores data on a named volume. Ordinary restart preserves queues; the deliberate chaos reset clears only shop test keys.

## Persistence and restarts

Keep `opsdb_data` and `redis_data` when restarting. Paused approvals survive a new Triage process. Other interrupted work is explicitly escalated, preserving its audit trail, so potentially executed actions are not automatically replayed.

Initializer scripts run on an empty database volume. Existing deployments require deliberate role/password migration; changing `.env` alone does not migrate database credentials. Do not delete existing volumes as an upgrade shortcut. Test changes on a separate Compose project first. The validation overlay does this without calling an external model.

## Tests and evidence

See [READINESS_CHANGES.md](READINESS_CHANGES.md) for the repaired boundaries and local scripted validation commands. The full integration suite needs the validation stack, `compose.dev.yaml`, and `compose.observer-it.yaml`. The last is a reference shop used for observer outage/read-only checks, not the deployed product.

See [SUBMISSION_CHECKLIST.md](SUBMISSION_CHECKLIST.md) and [DEMO_SCRIPT.md](DEMO_SCRIPT.md) for the remaining human deliverables.
