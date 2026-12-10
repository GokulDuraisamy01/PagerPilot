"""Chaos CLI for the live stack. Contract: docs/HANDOFF_GOKUL.md §4. Prints ONE JSON object on stdout.

    python -m chaos list
    python -m chaos reset
    python -m chaos inject F03 --variant 2
    python -m chaos status
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

import httpx

from chaos.faults import CHAOS_LABEL, GOLDEN, INJECT, LIVE_CORRECT_ACTIONS, RUNTIME, compose, sh
from pagerpilot.sim import make_fault

SHOP = ["api", "worker", "redis", "appdb"]  # never the control plane (G9)
OBSERVER = os.getenv("OBSERVER_PUBLIC_URL", "http://127.0.0.1:9200")
GREENS_NEEDED = 3
RESET_TIMEOUT_S = 180


def observer_health() -> dict:
    return httpx.get(f"{OBSERVER}/health", timeout=10).json()


def cmd_list(_: argparse.Namespace) -> dict:
    faults = []
    for fid in INJECT:
        meta = make_fault(fid).meta()
        actions = LIVE_CORRECT_ACTIONS.get(fid, meta["correct_actions"])
        faults.append({"id": fid, "name": meta["name"], "variants": 3,
                       "expected_root_cause": meta["expected_root_cause"],
                       "root_cause_service": meta["root_cause_service"],
                       "accepted_root_cause_services": meta["accepted_root_cause_services"],
                       "correct_actions": actions, "max_ttr_s": meta["max_ttr_s"]})
    return {"faults": faults}


def _wait_green() -> bool:
    """3 consecutive all-green observer polls (distinct `ts`, so we never count one poll twice)."""
    streak, last_ts, deadline = 0, None, time.monotonic() + RESET_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            h = observer_health()
        except httpx.HTTPError:
            h = {}
        if h.get("ts") != last_ts:
            last_ts = h.get("ts")
            green = bool(h.get("services")) and all(s["status"] == "green" for s in h["services"])
            streak = streak + 1 if green else 0
            if streak >= GREENS_NEEDED:
                return True
        time.sleep(1)
    return False


def cmd_reset(_: argparse.Namespace) -> dict:
    # R6: the poller would open an incident for the reset itself (everything red while recreated)
    compose("stop", "poller", check=False)
    try:
        return _reset()
    finally:
        compose("start", "poller", check=False)


def _reset() -> dict:
    t0 = time.monotonic()
    helpers = sh("docker", "ps", "-aq", "--filter", f"label={CHAOS_LABEL}").stdout.split()
    if helpers:
        sh("docker", "rm", "-f", *helpers)
    compose("exec", "-T", "api", "sh", "-c", "rm -f /tmp/shop/*", check=False)  # F08 leftovers
    RUNTIME.mkdir(parents=True, exist_ok=True)
    for f in GOLDEN.iterdir():
        shutil.copyfile(f, RUNTIME / f.name)
    compose("--profile", "scale", "rm", "-sf", "worker-2", "worker-3", check=False)
    compose("up", "-d", "--force-recreate", "--renew-anon-volumes", *SHOP)
    # Redis now has durable AOF storage. A deliberate test reset must explicitly clear
    # only the shop's test queues; ordinary restarts must preserve them.
    for _ in range(15):
        ping = compose("exec", "-T", "redis", "redis-cli", "--raw", "PING", check=False)
        if ping.returncode == 0 and "PONG" in ping.stdout:
            break
        time.sleep(1)
    else:
        raise RuntimeError("Redis did not become ready during reset")
    compose("exec", "-T", "redis", "redis-cli", "DEL", "queue:orders", "queue:processing", "queue:dead", "worker:heartbeat")
    compose("restart", "worker")
    compose("--profile", "scale", "create", "worker-2", "worker-3")  # stopped spares for scale_worker
    if not _wait_green():
        raise RuntimeError(f"shop not green {GREENS_NEEDED}x in a row within {RESET_TIMEOUT_S}s: "
                           f"{json.dumps(observer_health())[:300]}")
    return {"ok": True, "seconds": round(time.monotonic() - t0, 1)}


def cmd_inject(a: argparse.Namespace) -> dict:
    fid = a.fault.upper()
    if fid not in INJECT:
        raise ValueError(f"unknown fault {a.fault}; known: {', '.join(INJECT)}")
    if not 0 <= a.variant <= 2:
        raise ValueError("variant must be 0, 1 or 2")
    injected_at = time.time()
    INJECT[fid](a.variant)
    return {"ok": True, "fault": fid, "variant": a.variant, "injected_at": injected_at}


def cmd_status(_: argparse.Namespace) -> dict:
    return observer_health()


def main() -> int:
    p = argparse.ArgumentParser(prog="chaos")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("reset").set_defaults(fn=cmd_reset)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    i = sub.add_parser("inject")
    i.add_argument("fault")
    i.add_argument("--variant", type=int, default=0)
    i.set_defaults(fn=cmd_inject)
    a = p.parse_args()
    try:
        out, rc = a.fn(a), 0
    except Exception as e:
        out, rc = {"error": f"{type(e).__name__}: {e}"}, 1
    print(json.dumps(out))
    return rc


if __name__ == "__main__":
    sys.exit(main())
