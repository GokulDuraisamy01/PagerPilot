"""Fake Remediation agent: a real A2A server with scripted outcomes.

Lets the Triage side be built and tested before Gokul's real Remediation agent
exists. It follows the same contract: peer bearer auth (G4), request validation,
and approval-token checks (G3) for medium/high-risk steps. It does NOT touch Docker.

Run:  python -m fakes.fake_remediation --port 9100 --peer-token dev-peer --approval-secret dev-secret
"""
from __future__ import annotations

import argparse
import time
from typing import Callable

from a2a.helpers.proto_helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from pagerpilot.a2a.protocol import ARTIFACT_NAME, build_remediation_card, message_to_request, result_part
from pagerpilot.contracts import ActionRequest, ActionResult
from pagerpilot.security.tokens import InMemoryNonceStore, TokenError, verify

Responder = Callable[[ActionRequest], ActionResult]


def default_responder(req: ActionRequest) -> ActionResult:
    return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id,
                        status="executed", reason="fake: executed", duration_s=0.01)


class FakeRemediationExecutor(AgentExecutor):
    def __init__(self, responder: Responder, approval_secret: str | None):
        self.responder = responder
        self.approval_secret = approval_secret
        self.nonces = InMemoryNonceStore()
        self.received: list[ActionRequest] = []

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        up = TaskUpdater(event_queue, task.id, task.context_id)

        try:
            req = message_to_request(context.message)
        except Exception as e:  # validation failure -> REJECTED with reason
            await up.reject(up.new_agent_message([new_text_part(f"invalid_request: {str(e)[:300]}")]))
            return
        self.received.append(req)
        await up.start_work()

        step = req.step
        if step.requires_approval:
            if self.approval_secret:
                try:
                    verify(self.approval_secret, req.approval_token, incident_id=req.incident_id,
                           step_id=step.step_id, action=step.action.value, params=step.params,
                           nonces=self.nonces)
                except TokenError as e:
                    await up.reject(up.new_agent_message([new_text_part(f"approval_token_{e.reason}")]))
                    return
            elif not req.approval_token:
                await up.reject(up.new_agent_message([new_text_part("approval_token_missing_token")]))
                return

        started = time.monotonic()
        result = self.responder(req)
        result = result.model_copy(update={"duration_s": result.duration_s or round(time.monotonic() - started, 3)})
        await up.add_artifact([result_part(result)], name=ARTIFACT_NAME)
        if result.status == "executed":
            await up.complete()
        elif result.status == "precondition_failed":
            await up.requires_input(up.new_agent_message([new_text_part(result.reason or "precondition failed")]))
        elif result.status == "rejected":
            await up.reject(up.new_agent_message([new_text_part(result.reason or "rejected")]))
        else:
            await up.failed(up.new_agent_message([new_text_part(result.reason or "failed")]))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:  # pragma: no cover
        return None


def build_app(url: str, peer_token: str, *, approval_secret: str | None = None,
              responder: Responder = default_responder) -> tuple[FastAPI, FakeRemediationExecutor]:
    card = build_remediation_card(url)
    executor = FakeRemediationExecutor(responder, approval_secret)
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title="Fake Remediation Agent")

    @app.middleware("http")
    async def peer_auth(request: Request, call_next):
        # Agent Card discovery is public; every JSON-RPC call needs the peer token (G4).
        if request.method != "GET":
            if request.headers.get("authorization", "") != f"Bearer {peer_token}":
                return JSONResponse({"error": "unauthorized peer"}, status_code=401)
        return await call_next(request)

    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/"))
    return app, executor


def main() -> None:  # pragma: no cover
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9100)
    ap.add_argument("--peer-token", required=True)
    ap.add_argument("--approval-secret", default=None)
    a = ap.parse_args()
    app, _ = build_app(f"http://{a.host}:{a.port}", a.peer_token, approval_secret=a.approval_secret)
    uvicorn.run(app, host=a.host, port=a.port)


if __name__ == "__main__":  # pragma: no cover
    main()
