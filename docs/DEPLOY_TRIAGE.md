# Deploying Alekya's services (for Gokul's `compose.yaml`)

Add these services to the main `compose.yaml`. `opsdb` comes from `compose.dev.yaml`; move it into the main file and delete the dev file once merged.

```yaml
services:
  opsdb:
    image: pgvector/pgvector:pg17
    environment: { POSTGRES_USER: pagerpilot, POSTGRES_PASSWORD: pagerpilot, POSTGRES_DB: opsdb }
    volumes:
      - opsdb_data:/var/lib/postgresql/data          # named volume: memory + paused approvals survive `down`/`up`
      - ./pagerpilot/memory/schema.sql:/docker-entrypoint-initdb.d/01_schema.sql:ro
    healthcheck: { test: ["CMD-SHELL", "pg_isready -U pagerpilot -d opsdb"], interval: 3s, retries: 20 }
    networks: [control]

  triage:
    build: { context: ., dockerfile: docker/app.Dockerfile }
    command: uvicorn pagerpilot.triage.service:create_app --factory --host 0.0.0.0 --port 9300
    environment:
      PORT: "9300"
      OPSDB_DSN: postgresql://pagerpilot:pagerpilot@opsdb:5432/opsdb
      OBSERVER_URL: http://observer:9200
      REMEDIATION_URL: http://remediation:9100
      A2A_PEER_TOKEN: ${A2A_PEER_TOKEN}
      POLLER_TOKEN: ${POLLER_TOKEN}
      TRIAGE_API_TOKEN: ${TRIAGE_API_TOKEN}
      MEMORY_HMAC_KEY: ${MEMORY_HMAC_KEY}
      LLM_BASE_URL: ${LLM_BASE_URL}
      LLM_API_KEY: ${LLM_API_KEY}
      LLM_MODEL: ${LLM_MODEL}
      APPROVAL_UI_URL: ${APPROVAL_UI_URL}
      APPROVAL_WEBHOOK_URL: ${APPROVAL_WEBHOOK_URL}
      VERIFY_STABLE_S: ${VERIFY_STABLE_S:-60}
      # NO APPROVAL_HMAC_SECRET here: Triage refuses to start if it can see it (G1).
    depends_on: { opsdb: { condition: service_healthy } }
    networks: [control]          # NOT on the shop network: reaches the shop only via observer (read) and remediation (A2A)

  approval:
    build: { context: ., dockerfile: docker/app.Dockerfile }
    command: uvicorn pagerpilot.approval.app:create_app --factory --host 0.0.0.0 --port 8080
    environment:
      PORT: "8080"
      TRIAGE_URL: http://triage:9300
      TRIAGE_API_TOKEN: ${TRIAGE_API_TOKEN}
      APPROVAL_HMAC_SECRET: ${APPROVAL_HMAC_SECRET}
      APPROVER_USERS: ${APPROVER_USERS}
      OBSERVER_URL: http://observer:9200
    ports: ["127.0.0.1:8080:8080"]
    networks: [control]

networks:
  control: {}
  # shop: {}   # api, worker, redis, appdb (+ observer and remediation join both networks)

volumes:
  opsdb_data: {}
```

## Who gets which secret (G1)

| Variable | triage | approval | remediation | poller |
|---|---|---|---|---|
| `A2A_PEER_TOKEN` | ✅ | | ✅ | |
| `APPROVAL_HMAC_SECRET` | ❌ **never** | ✅ | ✅ | |
| `MEMORY_HMAC_KEY` | ✅ | | | |
| `TRIAGE_API_TOKEN` | ✅ | ✅ | | |
| `POLLER_TOKEN` | ✅ | | | ✅ |
| `LLM_API_KEY` | ✅ | | (if its agent uses an LLM) | |

## Poller → Triage

`POST http://triage:9300/alerts` with header `Authorization: Bearer $POLLER_TOKEN` and body `{"title": "worker red", "red_services": ["worker"]}`. While an incident is open, repeat alerts join it (response `"created": false`).

## Running on Windows without Docker (dev)

psycopg's async pool needs the selector event loop on Windows. Use Docker (Linux) for the real deployment, or run the tests and `python -m pagerpilot.demo`, which don't need it.
