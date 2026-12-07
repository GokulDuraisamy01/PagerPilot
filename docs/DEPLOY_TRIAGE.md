# Deploying Alekya's services (for Gokul's `compose.yaml`)

Services here: opsdb, triage, approval, observer, poller, socket-proxy-ro. Working reference: `compose.observer-it.yaml` (observer + poller + reference shop), `compose.dev.yaml` (opsdb).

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
    image: pagerpilot-app:dev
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
      USE_RAG: ${USE_RAG:-true}            # ablation switches set by the eval harness (evals/harness/REPRODUCE.md)
      USE_MEMORY: ${USE_MEMORY:-true}
      MAX_REPLANS: ${MAX_REPLANS:-3}
      # NO APPROVAL_HMAC_SECRET here: Triage refuses to start if it can see it (G1).
    ports: ["127.0.0.1:9300:9300"]       # host access for the eval harness only
    depends_on: { opsdb: { condition: service_healthy } }
    networks: [control]          # NOT on the shop network: reaches the shop only via observer (read) and remediation (A2A)

  approval:
    image: pagerpilot-app:dev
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

  socket-proxy-ro:                 # observer's Docker access: GET-only
    image: tecnativa/docker-socket-proxy:v0.5.0
    environment: { CONTAINERS: "1", POST: "0" }
    volumes: ["/var/run/docker.sock:/var/run/docker.sock:ro"]
    networks: [shop]

  observer:
    image: pagerpilot-app:dev      # build once: docker build -f docker/app.Dockerfile -t pagerpilot-app:dev .
    command: uvicorn pagerpilot.observer.app:create_app --factory --host 0.0.0.0 --port 9200
    environment:
      PORT: "9200"
      DOCKER_URL: http://socket-proxy-ro:2375
      COMPOSE_PROJECT: ${COMPOSE_PROJECT_NAME:-pagerpilot}
      SHOP_API_URL: http://api:8000
      SHOP_REDIS_URL: redis://observer:${REDIS_OBSERVER_PW}@redis:6379/0     # read-only ACL user
      SHOP_DB_DSN: postgresql://observer:${PG_OBSERVER_PW}@appdb:5432/shop   # role with pg_monitor only
    ports: ["127.0.0.1:9200:9200"]       # host access for the eval harness only
    networks: [shop, control]

  poller:
    image: pagerpilot-app:dev
    command: python -m pagerpilot.poller.main
    environment:
      OBSERVER_URL: http://observer:9200
      TRIAGE_URL: http://triage:9300
      POLLER_TOKEN: ${POLLER_TOKEN}
    healthcheck: { disable: true }
    networks: [control]

networks:
  control: {}
  shop: {}      # api, worker, redis, appdb, socket proxies; observer and remediation join both networks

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
| `REDIS_OBSERVER_PW`, `PG_OBSERVER_PW` (observer only; read-only roles) | | | | |

## Poller → Triage

`POST http://triage:9300/alerts` with header `Authorization: Bearer $POLLER_TOKEN` and body `{"title": "worker red", "red_services": ["worker"]}`. While an incident is open, repeat alerts join it (response `"created": false`).

## Running on Windows without Docker (dev)

psycopg's async pool needs the selector event loop on Windows. Use Docker (Linux) for the real deployment, or run the tests and `python -m pagerpilot.demo`, which don't need it.
