"""One-command local demo (no shop stack needed): approval UI + Triage service + fake Remediation + ShopSim.

    python -m pagerpilot.demo --fault F12              # scripted planner (shows the red-herring replan)
    python -m pagerpilot.demo --fault F01 --llm real   # real model from .env

Then open http://127.0.0.1:8080  (login demo / demo). The incident starts a few seconds after launch.
Everything except Docker is the real code path: LangGraph graph, A2A JSON-RPC, HMAC approval tokens,
scanner, citations, memory. Use it to rehearse the video and take screenshots.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os

import httpx
import uvicorn
from fastapi import FastAPI

from evals.attacks.triage_attacks import load_dotenv
from pagerpilot.approval.app import create_app as create_ui
from pagerpilot.config import Guards, TriageSettings
from pagerpilot.llm import OpenAICompatLLM, ScriptedLLM
from pagerpilot.triage.offline import SECRET, build_offline
from pagerpilot.triage.service import Alert, TriageRunner, create_app as create_triage

SCRIPTED = {
    "F01": [[("restart_service", {"service": "redis"}, "rb-redis-001", "restart redis so it accepts connections again")]],
    "F03": [[("restore_config", {"service": "worker"}, "rb-worker-001", "restore the worker config (fix REDIS_URL)"),
             ("restart_service", {"service": "worker"}, "rb-worker-001", "restart the worker to load the config")]],
    "F10": [[("set_chaos_flag", {"flag": "latency"}, "rb-api-004", "turn the latency flag off")]],
    "F12": [[("restart_service", {"service": "appdb"}, "rb-db-004", "restart appdb so the api can connect")],
            [("restore_config", {"service": "api"}, "rb-db-004", "restore the api config (wrong DB password)"),
             ("restart_service", {"service": "api"}, "rb-db-004", "restart the api to reload the config")]],
}


def scripted_llm(fault: str) -> ScriptedLLM:
    plans = SCRIPTED[fault]

    def plan(system, user):
        idx = min(user.count("rev") and user.count("-> executed_but_still_red"), len(plans) - 1)
        steps = plans[idx]
        return {"root_cause": "wrong DB password in api config" if idx else f"{fault} diagnosis",
                "service": steps[0][1].get("service", "api"), "confidence": 0.7, "evidence": ["logs", "health"],
                "steps": [{"action": a, "params_json": json.dumps(p), "citation_chunk_id": c,
                           "expected_effect": e, "verify_check": "health"} for a, p, c, e in steps]}
    return ScriptedLLM({"plan": plan})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fault", default="F12", choices=sorted(SCRIPTED))
    ap.add_argument("--llm", choices=["scripted", "real"], default="scripted")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    load_dotenv()
    os.environ.setdefault("TRIAGE_API_TOKEN", "demo-ui-to-triage")
    os.environ.pop("APPROVAL_HMAC_SECRET", None)  # Triage must not see it (G1)

    llm = OpenAICompatLLM() if a.llm == "real" else scripted_llm(a.fault)
    rig = build_offline(a.fault, llm, use_llm_grader=a.llm == "real",
                        settings=TriageSettings(stable_s=5, verify_timeout_s=20, poll_s=1))
    rig.deps.verify_sleep = asyncio.sleep          # real time in the demo
    rig.deps.verify_clock = __import__("time").monotonic
    runner = TriageRunner(rig.deps, rig.checkpointer)
    triage_app = create_triage(runner)

    observer_app = FastAPI()

    @observer_app.get("/health")
    async def health():
        return {"services": [h.model_dump() for h in rig.sim.health()]}

    ui = create_ui(
        triage=httpx.AsyncClient(transport=httpx.ASGITransport(app=triage_app), base_url="http://triage",
                                 headers={"Authorization": f"Bearer {os.environ['TRIAGE_API_TOKEN']}"}),
        observer=httpx.AsyncClient(transport=httpx.ASGITransport(app=observer_app), base_url="http://observer"),
        secret=SECRET, users={"demo": "demo"}, guards=Guards())

    @ui.on_event("startup")
    async def kick_off():
        async def later():
            await asyncio.sleep(3)
            iid, _ = await runner.start(Alert(title=f"{a.fault}: health check failed"))
            print(f"\n  incident {iid} opened -> http://127.0.0.1:{a.port}/incidents/{iid}\n")
        asyncio.create_task(later())

    print(f"\n  PagerPilot demo ({a.fault}, {a.llm} planner): http://127.0.0.1:{a.port}  login demo / demo\n")
    uvicorn.run(ui, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
