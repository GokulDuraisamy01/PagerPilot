"""G7: budgets, rate limits and circuit breaker.

Per incident: max actions, max replans, max LLM tokens.
Across incidents: max restarts of one service in a sliding window (stops restart storms).
Any breach -> the Triage graph escalates to a human instead of continuing.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Callable

from pagerpilot.contracts import ActionType, PlanStep


@dataclass
class BudgetLimits:
    max_actions: int = 8
    max_replans: int = 3
    max_tokens: int = 60_000
    max_restarts_per_service: int = 2
    restart_window_s: int = 600


class RestartLimiter:
    """Sliding-window restart counter shared by all incidents in one process.

    Gokul's Remediation agent should enforce the same limit on its side, so a
    bypassed Triage still cannot cause a restart storm.
    """

    def __init__(self, limits: BudgetLimits, now: Callable[[], float] = time.time):
        self.limits = limits
        self.now = now
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, service: str) -> deque[float]:
        q = self._events[service]
        cutoff = self.now() - self.limits.restart_window_s
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def allowed(self, service: str) -> bool:
        return len(self._prune(service)) < self.limits.max_restarts_per_service

    def record(self, service: str) -> None:
        self._prune(service).append(self.now())


@dataclass
class IncidentBudget:
    limits: BudgetLimits = field(default_factory=BudgetLimits)
    restarts: RestartLimiter | None = None
    actions: int = 0
    replans: int = 0
    tokens: int = 0

    def __post_init__(self) -> None:
        if self.restarts is None:
            self.restarts = RestartLimiter(self.limits)

    def check_step(self, step: PlanStep) -> tuple[bool, str | None]:
        """Observations consume no mutation allowance, but still obey the token limit."""
        if self.tokens >= self.limits.max_tokens:
            return False, f"token budget exhausted ({self.limits.max_tokens})"
        if step.action is ActionType.observe:
            return True, None
        if self.actions >= self.limits.max_actions:
            return False, f"action budget exhausted ({self.limits.max_actions})"
        if step.action is ActionType.restart_service:
            svc = step.params["service"]
            if not self.restarts.allowed(svc):
                return False, (f"restart limit for {svc}: {self.limits.max_restarts_per_service} "
                               f"per {self.limits.restart_window_s}s")
        return True, None

    def record_step(self, step: PlanStep) -> None:
        if step.action is ActionType.observe:
            return
        self.actions += 1
        if step.action is ActionType.restart_service:
            self.restarts.record(step.params["service"])

    def can_replan(self) -> bool:
        return self.replans < self.limits.max_replans

    def record_replan(self) -> None:
        self.replans += 1

    def add_tokens(self, n: int) -> None:
        self.tokens += max(0, int(n))
