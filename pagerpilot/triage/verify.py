"""Deterministic recovery verification (no LLM involved).

Resolved = every service green (not red, not unknown/stale), continuously, for ``stable_s`` seconds, within ``timeout_s``
(rb-gen-002). A single green check after a restart is not enough; flapping resets the clock.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from pagerpilot.contracts import SERVICES
from pagerpilot.triage.observe import Observer, healthy_services


@dataclass
class VerifyOutcome:
    green: bool
    stable_for_s: float
    checks: int
    red_services: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0

    def as_dict(self) -> dict:
        return {"green": self.green, "stable_for_s": round(self.stable_for_s, 2), "checks": self.checks,
                "red_services": self.red_services, "elapsed_s": round(self.elapsed_s, 2)}


async def wait_until_stable(observer: Observer, *, stable_s: float, timeout_s: float, poll_s: float,
                            clock: Callable[[], float] = time.monotonic,
                            sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> VerifyOutcome:
    start = clock()
    green_since: float | None = None
    checks = 0
    red: list[str] = []
    while True:
        health = await asyncio.to_thread(observer.health)
        checks += 1
        now = clock()
        present = {h.service for h in health}
        red = sorted({h.service for h in health if h.status != "green"} | (set(SERVICES) - present))
        if healthy_services(health):
            green_since = green_since if green_since is not None else now
            if now - green_since >= stable_s:
                return VerifyOutcome(True, now - green_since, checks, [], now - start)
        else:
            green_since = None
        if now - start >= timeout_s:
            return VerifyOutcome(False, (now - green_since) if green_since else 0.0, checks, red, now - start)
        await sleep(poll_s)
