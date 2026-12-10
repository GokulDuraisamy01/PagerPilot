"""Triage-side A2A client (Alekya).

Sends one ActionRequest per remediation step to the Remediation agent over A2A
JSON-RPC (message/send) and always returns an ActionResult, never raises for
protocol outcomes. Every request/response is reported through ``on_event`` so the
approval UI can show the A2A traffic log and the audit log can record it.
"""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable

import httpx
from a2a.client import A2AClientError, Client, ClientConfig, ClientFactory
from a2a.types import SendMessageConfiguration, SendMessageRequest, TaskState

from pagerpilot.a2a.protocol import request_to_message, task_to_result
from pagerpilot.contracts import ActionRequest, ActionResult

EventHook = Callable[[dict[str, Any]], Awaitable[None] | None]


class RemediationClient:
    def __init__(self, base_url: str, peer_token: str, *, timeout_s: float = 60.0,
                 on_event: EventHook | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(
            base_url=self.base_url, timeout=timeout_s, transport=transport,
            headers={"Authorization": f"Bearer {peer_token}"})
        self._client: Client | None = None
        self._on_event = on_event

    async def __aenter__(self) -> "RemediationClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _emit(self, **event: Any) -> None:
        if self._on_event is None:
            return
        out = self._on_event({"ts": time.time(), **event})
        if hasattr(out, "__await__"):
            await out

    async def _get_client(self) -> Client:
        if self._client is None:
            factory = ClientFactory(ClientConfig(httpx_client=self._http, streaming=False))
            self._client = await factory.create_from_url(self.base_url)
            await self._emit(kind="a2a_card_resolved", url=self.base_url)
        return self._client

    async def send_step(self, req: ActionRequest) -> ActionResult:
        """Dispatch one step. Retries once on transport errors, never on a protocol outcome."""
        step = req.step
        await self._emit(kind="a2a_send", incident_id=req.incident_id, step_id=step.step_id,
                         action=step.action.value, params=step.params, risk=step.risk,
                         has_token=bool(req.approval_token))
        started = time.monotonic()
        last_err: str | None = None
        for attempt in (1, 2):
            try:
                result = await self._send_once(req)
                await self._emit(kind="a2a_result", incident_id=req.incident_id, step_id=step.step_id,
                                 status=result.status, reason=result.reason,
                                 seconds=round(time.monotonic() - started, 3))
                return result
            except (httpx.TransportError, A2AClientError) as e:
                last_err = f"{type(e).__name__}: {e}"[:300]
                if _is_auth_error(e):
                    break  # wrong peer token: retrying will not help
                await self._emit(kind="a2a_retry", incident_id=req.incident_id,
                                 step_id=step.step_id, attempt=attempt, error=last_err)
        result = ActionResult(incident_id=req.incident_id, step_id=step.step_id,
                              status="failed", reason=f"a2a_transport_error: {last_err}",
                              duration_s=round(time.monotonic() - started, 3))
        await self._emit(kind="a2a_result", incident_id=req.incident_id, step_id=step.step_id,
                         status=result.status, reason=result.reason)
        return result

    async def _send_once(self, req: ActionRequest) -> ActionResult:
        client = await self._get_client()
        request = SendMessageRequest(
            message=request_to_message(req),
            configuration=SendMessageConfiguration(accepted_output_modes=["application/json"]))
        last_task = None
        async for resp in client.send_message(request):
            if resp.HasField("task"):
                last_task = resp.task
            elif resp.HasField("message"):
                # A2A allows a direct message reply; we treat it as a rejection with its text.
                from a2a.helpers.proto_helpers import get_message_text
                return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id,
                                    status="rejected", reason=get_message_text(resp.message)[:500])
        if last_task is None:
            return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id,
                                status="failed", reason="no task returned")
        if last_task.status.state == TaskState.TASK_STATE_WORKING:
            return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id,
                                status="failed", reason="task still working at response time")
        return task_to_result(last_task, req.incident_id, req.step.step_id)


def _is_auth_error(e: Exception) -> bool:
    text = str(e)
    return "401" in text or "403" in text or "nauthorized" in text or "orbidden" in text
