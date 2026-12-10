"""Remediation agent: A2A server (Agent Card + JSON-RPC) with peer bearer auth (G4).

    uvicorn pagerpilot.remediation.server:create_app --factory --host 0.0.0.0 --port 9100
"""
# Adapted from fakes/fake_remediation.py (Alekya's contract reference): same routes and auth middleware,
# real executor behind it.
from __future__ import annotations

import hmac
import json
import logging
import os

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from pagerpilot.a2a.protocol import build_remediation_card
from pagerpilot.remediation.executor import Audit, RemediationExecutor, RestartPolicy, Runner, log_audit
from pagerpilot.security.tokens import InMemoryNonceStore, NonceStore

log = logging.getLogger("remediation")

AUDIT_DDL = """CREATE TABLE IF NOT EXISTS remediation_audit (
    id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ NOT NULL DEFAULT now(), incident_id TEXT, step_id INT,
    action TEXT, params JSONB, outcome TEXT NOT NULL, reason TEXT, approver TEXT)"""


def build_app(url: str, peer_token: str, *, runner: Runner, approval_secret: str | None,
              nonces: NonceStore | None = None, policy: RestartPolicy | None = None,
              audit: Audit = log_audit) -> tuple[FastAPI, RemediationExecutor]:
    if not peer_token:
        raise RuntimeError("A2A_PEER_TOKEN is empty: refusing to start an unauthenticated Remediation agent")
    card = build_remediation_card(url)
    executor = RemediationExecutor(runner, approval_secret=approval_secret, nonces=nonces or InMemoryNonceStore(),
                                   policy=policy, audit=audit)
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title="PagerPilot Remediation Agent")
    expected = f"Bearer {peer_token}".encode()

    @app.middleware("http")
    async def peer_auth(request: Request, call_next):
        # Agent Card discovery is public; every other call needs the peer token (G4).
        if request.method != "GET":
            got = request.headers.get("authorization", "").encode()
            if not hmac.compare_digest(got, expected):
                audit({"outcome": "unauthorized_peer", "client": request.client.host if request.client else None})
                return JSONResponse({"error": "unauthorized peer"}, status_code=401)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/"))
    return app, executor


def pg_audit(db) -> Audit:
    if os.getenv("OPSDB_BOOTSTRAP", "true").lower() == "true":
        with db.pool.connection() as c:
            c.execute(AUDIT_DDL)

    def write(record: dict) -> None:
        log_audit(record)
        try:
            with db.pool.connection() as c:
                c.execute("INSERT INTO remediation_audit (incident_id, step_id, action, params, outcome, reason, "
                          "approver) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                          (record.get("incident_id"), record.get("step_id"), record.get("action"),
                           json.dumps(record.get("params")), record["outcome"], record.get("reason"),
                           record.get("approver")))
        except Exception:  # the log line above already holds the record
            log.exception("audit row not written")
    return write


def create_app() -> FastAPI:  # pragma: no cover - wiring, exercised by the live stack
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from pagerpilot.memory.store import OpsDB, PgNonceStore
    from pagerpilot.remediation.actions import ActionSettings, ShopActions
    from pagerpilot.remediation.executor import shop_runner

    db = OpsDB(os.environ["OPSDB_DSN"], bootstrap=os.getenv("OPSDB_BOOTSTRAP", "true").lower() == "true")
    secret = os.getenv("APPROVAL_HMAC_SECRET") or None
    if not secret:
        log.warning("APPROVAL_HMAC_SECRET not set: every medium/high-risk step will be rejected")
    app, _ = build_app(os.getenv("REMEDIATION_URL", "http://remediation:9100"), os.environ["A2A_PEER_TOKEN"],
                       runner=shop_runner(ShopActions(ActionSettings.from_env())), approval_secret=secret,
                       nonces=PgNonceStore(db), audit=pg_audit(db),
                       policy=RestartPolicy(global_cap=int(os.getenv("REMEDIATION_RESTART_CAP", 6))))
    return app
