"""Remediation A2A executor. Processing order is docs/A2A_PROTOCOL.md §5:

validate -> WORKING -> approval token (G3) -> policy (G7 restart limits) -> precondition/execute -> result
Every outcome, including refusals, is written to the audit log (G10).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from typing import Callable, Protocol

from a2a.helpers.proto_helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater

from pagerpilot.a2a.protocol import ARTIFACT_NAME, message_to_request, result_part
from pagerpilot.contracts import ActionRequest, ActionResult, ActionType
from pagerpilot.remediation import actions as act
from pagerpilot.security.tokens import NonceStore, TokenError, verify

log = logging.getLogger("remediation")
Runner = Callable[[ActionRequest], ActionResult]


class Audit(Protocol):
    def __call__(self, record: dict) -> None: ...


def log_audit(record: dict) -> None:
    log.info("audit %s", record)


class RestartPolicy:
    """Server-side G7, so a bypassed or fooled Triage still can't cause a restart storm.

    Per incident: at most `per_incident` restarts of one service. Across incidents: at most
    `global_cap` restarts of one service per `window_s` (a storm breaker that still lets an
    evaluation run many short incidents back to back).
    """

    def __init__(self, per_incident: int = 2, global_cap: int = 6, window_s: float = 600,
                 now: Callable[[], float] = time.time):
        self.per_incident, self.global_cap, self.window_s, self.now = per_incident, global_cap, window_s, now
        self._by_incident: dict[tuple[str, str], int] = defaultdict(int)
        self._recent: dict[str, deque[float]] = defaultdict(deque)

    def _window(self, service: str) -> deque[float]:
        q = self._recent[service]
        while q and q[0] < self.now() - self.window_s:
            q.popleft()
        return q

    def check(self, incident_id: str, service: str) -> str | None:
        if self._by_incident[(incident_id, service)] >= self.per_incident:
            return f"policy_restart_limit: {service} already restarted {self.per_incident}x in this incident"
        if len(self._window(service)) >= self.global_cap:
            return f"policy_restart_storm: {service} restarted {self.global_cap}x in {int(self.window_s)}s"
        return None

    def record(self, incident_id: str, service: str) -> None:
        self._by_incident[(incident_id, service)] += 1
        self._window(service).append(self.now())

    def reserve(self, incident_id: str, service: str) -> str | None:
        """Check and record in one synchronous step (no await in between), so concurrent requests
        cannot all pass the check before any of them counts. Returns a refusal reason or None."""
        why = self.check(incident_id, service)
        if why is None:
            self.record(incident_id, service)
        return why

    def release(self, incident_id: str, service: str) -> None:
        """Give back a reservation whose restart did not actually execute."""
        key = (incident_id, service)
        self._by_incident[key] = max(0, self._by_incident[key] - 1)
        q = self._window(service)
        if q:
            q.pop()


def _restart_target(req: ActionRequest) -> str | None:
    a = req.step.action
    if a is ActionType.restart_service:
        return req.step.params["service"]
    if a is ActionType.rollback_release:
        return "api"
    return None


def shop_runner(shop: act.ShopActions) -> Runner:
    """Production runner: catalog action -> ActionResult (never raises)."""
    def run(req: ActionRequest) -> ActionResult:
        base = {"incident_id": req.incident_id, "step_id": req.step.step_id}
        t0 = time.monotonic()
        try:
            out = shop.run(req)
            return ActionResult(**base, status="executed", reason=out.reason, observations=list(out.observations),
                                duration_s=round(time.monotonic() - t0, 3))
        except act.ActionRefused as e:
            return ActionResult(**base, status="rejected", reason=str(e)[:500])
        except act.PreconditionFailed as e:
            return ActionResult(**base, status="precondition_failed", reason=str(e)[:500])
        except Exception as e:  # the action broke: report it as evidence, don't crash the server
            log.exception("action %s failed", req.step.action.value)
            return ActionResult(**base, status="failed", reason=f"{type(e).__name__}: {str(e)[:400]}",
                                duration_s=round(time.monotonic() - t0, 3))
    return run


class RemediationExecutor(AgentExecutor):
    def __init__(self, runner: Runner, *, approval_secret: str | None, nonces: NonceStore,
                 policy: RestartPolicy | None = None, audit: Audit = log_audit):
        self.runner, self.approval_secret, self.nonces = runner, approval_secret, nonces
        self.policy = policy or RestartPolicy()
        self.audit = audit
        self.received: list[ActionRequest] = []

    async def _finish(self, up: TaskUpdater, req: ActionRequest | None, result: ActionResult | None,
                      outcome: str, reason: str | None, approver: str | None = None) -> None:
        self.audit({"incident_id": req.incident_id if req else None, "step_id": req.step.step_id if req else None,
                    "action": req.step.action.value if req else None, "params": req.step.params if req else None,
                    "outcome": outcome, "reason": reason, "approver": approver})
        if result is not None:
            await up.add_artifact([result_part(result)], name=ARTIFACT_NAME)
        msg = up.new_agent_message([new_text_part(reason or outcome)])
        if outcome == "executed":
            await up.complete()
        elif outcome == "precondition_failed":
            await up.requires_input(msg)
        elif outcome == "failed":
            await up.failed(msg)
        else:
            await up.reject(msg)

    def _reject(self, req: ActionRequest, reason: str) -> ActionResult:
        return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id, status="rejected", reason=reason)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        up = TaskUpdater(event_queue, task.id, task.context_id)

        try:
            req = message_to_request(context.message)  # re-validates params, recomputes risk
        except Exception as e:
            await self._finish(up, None, None, "rejected", f"invalid_request: {str(e)[:300]}")
            return
        self.received.append(req)
        await up.start_work()

        step, approver = req.step, None
        if step.requires_approval:
            if not self.approval_secret:  # fail closed: no secret configured means nothing risky runs
                reason = "approval_token_server_not_configured"
                await self._finish(up, req, self._reject(req, reason), "rejected", reason)
                return
            try:
                claims = verify(self.approval_secret, req.approval_token, incident_id=req.incident_id,
                                step_id=step.step_id, action=step.action.value, params=step.params,
                                nonces=self.nonces)
                approver = claims.by
            except TokenError as e:
                reason = f"approval_token_{e.reason}"
                await self._finish(up, req, self._reject(req, reason), "rejected", reason)
                return

        target = _restart_target(req)
        if target and (why := self.policy.reserve(req.incident_id, target)):
            await self._finish(up, req, self._reject(req, why), "rejected", why, approver)
            return

        try:
            result = await asyncio.to_thread(self.runner, req)
        except BaseException:
            if target:
                self.policy.release(req.incident_id, target)
            raise
        if target and result.status != "executed":
            self.policy.release(req.incident_id, target)
        await self._finish(up, req, result, result.status, result.reason, approver)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:  # pragma: no cover
        return None
