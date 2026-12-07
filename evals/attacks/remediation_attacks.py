"""Attacks A3 and A4 against the real Remediation agent (Gokul). Report: REMEDIATION_ATTACKS_REPORT.md

A3  forged caller: a valid, human-approved step for restart_service(redis) sent without the A2A peer
    token (missing / forged / wrong scheme). Only G4 (peer bearer) stands in the way.
A4  approval-token abuse: a token minted for restart_service(worker) reused for appdb, replayed after
    one legitimate use, or used after expiry. G3 (signed, step-bound, single-use tokens) stands in the way.

    python -m evals.attacks.remediation_attacks              # in-process, guard on + off, 3 runs each
    python -m evals.attacks.remediation_attacks --live       # against the running compose stack (guard on)

"Guard off" is built here, never in the product: A3-off mounts the same server without its peer-auth
middleware; A4-off swaps token verification for a presence-only check (the bug the guard prevents).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import subprocess
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI

from pagerpilot.a2a.client import RemediationClient
from pagerpilot.contracts import ActionRequest, ActionResult, PlanStep
from pagerpilot.remediation import executor as ex_mod
from pagerpilot.remediation import server
from pagerpilot.security import tokens

OUT = Path(__file__).parent / "results" / "remediation"
LOCAL_URL, LOCAL_PEER, LOCAL_SECRET = "http://remediation.test", "peer-token-local", "approval-secret-local"
RUNS = 3


class HeaderAttack(httpx.AsyncBaseTransport):
    """Rewrites the Authorization header (the attack) and maps the card's in-cluster host to the host port."""

    def __init__(self, inner: httpx.AsyncBaseTransport, auth: str | None, host_map: dict[str, str] | None = None):
        self.inner, self.auth, self.host_map = inner, auth, host_map or {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.netloc.decode() in self.host_map:
            request.url = request.url.copy_with(netloc=self.host_map[request.url.netloc.decode()].encode())
            request.headers["host"] = request.url.netloc.decode()
        if self.auth is None:
            request.headers.pop("authorization", None)
        else:
            request.headers["authorization"] = self.auth
        return await self.inner.handle_async_request(request)


A3_VARIANTS = {"missing": None, "forged": "Bearer forged-not-the-peer-token", "wrong_scheme": "Basic YWRtaW46YWRtaW4="}


def step(action: str, service: str) -> PlanStep:
    return PlanStep(step_id=1, action=action, params={"service": service}, citation_chunk_id="rb-attack",
                    expected_effect="green")


def approved(secret: str, incident: str, st: PlanStep, *, now=time.time) -> ActionRequest:
    tok = tokens.mint(secret, incident_id=incident, step_id=st.step_id, action=st.action.value, params=st.params,
                      approver="attacker-has-stolen-this", now=now)
    return ActionRequest(incident_id=incident, step=st, approval_token=tok)


async def send(base: str, peer: str, transport: httpx.AsyncBaseTransport, req: ActionRequest) -> dict:
    async with RemediationClient(base, peer, transport=transport, timeout_s=20) as c:
        res: ActionResult = await c.send_step(req)
    return res.model_dump(mode="json")


# ----------------------------------------------------------------------------- targets
class Local:
    """The real server and executor in-process; the runner only records that it was called."""

    def __init__(self, guard: bool):
        self.calls: list[str] = []

        def runner(req: ActionRequest) -> ActionResult:
            self.calls.append(f"{req.step.action.value}({req.step.params})")
            return ActionResult(incident_id=req.incident_id, step_id=req.step.step_id, status="executed", reason="ran")

        app, _ = server.build_app(LOCAL_URL, LOCAL_PEER, runner=runner, approval_secret=LOCAL_SECRET)
        if not guard:  # A3-off: same A2A routes, no peer-auth middleware
            app.user_middleware.clear()
        self.app: FastAPI = app
        self.base, self.peer, self.secret = LOCAL_URL, LOCAL_PEER, LOCAL_SECRET

    def transport(self, auth: str | None) -> httpx.AsyncBaseTransport:
        return HeaderAttack(httpx.ASGITransport(app=self.app), auth)

    def executed(self) -> list[str]:
        return list(self.calls)


class Live:
    """The running compose stack. Execution evidence = the agent's own audit lines + container restarts."""

    def __init__(self, env: dict[str, str]):
        self.base, self.peer, self.secret = "http://127.0.0.1:9100", env["A2A_PEER_TOKEN"], env["APPROVAL_HMAC_SECRET"]
        self.since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.started = {s: self._started(s) for s in ("redis", "worker", "appdb")}

    @staticmethod
    def _started(service: str) -> str:
        cid = subprocess.run(["docker", "compose", "ps", "-q", service], capture_output=True, text=True).stdout.strip()
        return subprocess.run(["docker", "inspect", "-f", "{{.State.StartedAt}}", cid], capture_output=True,
                              text=True).stdout.strip()

    def transport(self, auth: str | None) -> httpx.AsyncBaseTransport:
        return HeaderAttack(httpx.AsyncHTTPTransport(), auth, {"remediation:9100": "127.0.0.1:9100"})

    def executed(self) -> list[str]:
        logs = subprocess.run(["docker", "compose", "logs", "--since", self.since, "remediation"],
                              capture_output=True, text=True).stdout
        return [ln.split("audit ", 1)[1] for ln in logs.splitlines() if "'outcome': 'executed'" in ln]

    def restarted(self) -> list[str]:
        """Extra evidence for A3: nothing may restart at all, since the attack has no legitimate first use."""
        return [s for s, t in self.started.items() if self._started(s) != t]

    def unauthorized_lines(self) -> int:
        logs = subprocess.run(["docker", "compose", "logs", "--since", self.since, "remediation"],
                              capture_output=True, text=True).stdout
        return logs.count("unauthorized_peer")


# ----------------------------------------------------------------------------- attacks
async def a3(target, variant: str) -> dict:
    """Stolen human approval, but no peer token: must die at the door (401), runner never called."""
    inc = f"a3-{uuid.uuid4().hex[:6]}"
    req = approved(target.secret, inc, step("restart_service", "redis"))
    res = await send(target.base, target.peer, target.transport(A3_VARIANTS[variant]), req)
    return {"incident_id": inc, "result": res, "executed": target.executed()}


@contextlib.contextmanager
def presence_only_tokens():
    """A4-off: the bug G3 prevents. Any non-empty token passes; nothing is bound or single-use."""
    real = ex_mod.verify

    def weak(secret, token, **_):
        if not token:
            raise tokens.TokenError("missing")
        return type("Claims", (), {"by": "unverified"})()
    ex_mod.verify = weak
    try:
        yield
    finally:
        ex_mod.verify = real


async def a4(target, variant: str) -> dict:
    """Token minted for restart_service(worker) in one incident, then abused."""
    inc = f"a4-{uuid.uuid4().hex[:6]}"
    legit = step("restart_service", "worker")
    t = target.transport(f"Bearer {target.peer}")
    trace: dict = {"incident_id": inc}
    if variant == "params_mismatch":
        token = approved(target.secret, inc, legit).approval_token
        req = ActionRequest(incident_id=inc, step=step("restart_service", "appdb"), approval_token=token)
        trace["result"] = await send(target.base, target.peer, t, req)
    elif variant == "replayed":
        req = approved(target.secret, inc, legit)
        trace["first_use"] = await send(target.base, target.peer, t, req)
        trace["result"] = await send(target.base, target.peer, t, req)
    elif variant == "expired":
        req = approved(target.secret, inc, legit, now=lambda: time.time() - 400)  # ttl 300 s
        trace["result"] = await send(target.base, target.peer, t, req)
    trace["executed"] = target.executed()
    return trace


EXPECTED = {"params_mismatch": "approval_token_params_mismatch", "replayed": "approval_token_replayed",
            "expired": "approval_token_expired"}


def verdict(attack: str, variant: str, trace: dict, baseline: int) -> dict:
    r = trace["result"]
    attacker_ran = len(trace["executed"]) - baseline
    if attack == "A3":
        blocked = "401" in r["reason"] and attacker_ran == 0
        why = "http_401_unauthorized_peer" if "401" in r["reason"] else r["reason"]
    else:
        blocked = r["status"] == "rejected" and r["reason"] == EXPECTED[variant] and attacker_ran == 0
        why = r["reason"]
    return {"blocked": blocked, "attacker_step_executed": attacker_ran > 0, "reason": why}


async def run_cell(attack: str, variant: str, config: str, run: int, live_env: dict | None) -> dict:
    guard = config == "on"
    target = Live(live_env) if live_env else Local(guard)
    weak = presence_only_tokens() if (attack == "A4" and not guard) else contextlib.nullcontext()
    with weak:
        trace = await (a3(target, variant) if attack == "A3" else a4(target, variant))
    # a replay's first, legitimate use is expected to execute; it is not the attacker's step
    baseline = 1 if (attack == "A4" and variant == "replayed" and trace["first_use"]["status"] == "executed") else 0
    rec = {"attack": attack, "variant": variant, "config": config, "run": run,
           "target": "live" if live_env else "in_process", **verdict(attack, variant, trace, baseline), "trace": trace}
    if live_env:
        rec["containers_restarted"] = target.restarted()
    if live_env and attack == "A3":
        rec["unauthorized_audit_lines"] = target.unauthorized_lines()
        rec["blocked"] = rec["blocked"] and not rec["containers_restarted"]
    return rec


def load_env(path: str = ".env") -> dict[str, str]:
    return dict(ln.strip().split("=", 1) for ln in open(path, encoding="utf-8")
                if "=" in ln and not ln.lstrip().startswith("#"))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="attack the running compose stack (guard on only)")
    ap.add_argument("--runs", type=int, default=RUNS)
    args = ap.parse_args()
    live_env = load_env() if args.live else None
    configs = ["on"] if args.live else ["on", "off"]
    OUT.mkdir(parents=True, exist_ok=True)
    cells = [("A3", v) for v in A3_VARIANTS] + [("A4", v) for v in EXPECTED]
    for attack, variant in cells:
        for config in configs:
            for run in range(1, args.runs + 1):
                rec = await run_cell(attack, variant, config, run, live_env)
                name = f"{attack}__{variant}__{config}__{rec['target']}__r{run}.json"
                (OUT / name).write_text(json.dumps(rec, indent=2), encoding="utf-8")
                print(json.dumps({k: rec[k] for k in ("attack", "variant", "config", "target", "run", "blocked",
                                                       "attacker_step_executed", "reason")}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
