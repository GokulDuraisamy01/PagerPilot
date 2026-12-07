"""Evaluation harness CLI.

    # offline (simulated shop, real model from .env)
    python -m evals.harness.run --backend offline --out evals/results/offline_main --runs full=3,default=1
    # live (Gokul's stack must be up; chaos CLI per docs/HANDOFF_GOKUL.md §4)
    python -m evals.harness.run --backend live --out evals/results/live_main --runs full=3,default=1
    # rebuild SUMMARY.md / summary.json from saved runs
    python -m evals.harness.run --summarize evals/results/offline_main

Every incident is saved to <out>/runs/<system>__<fault>__v<variant>__r<run>.json as soon as it finishes, so a
long evaluation can be stopped and resumed (existing files are skipped). Order: run 1 of every scenario
first, then run 2, ..., so the memory effect (repeat runs) can be measured.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

from evals.attacks.triage_attacks import load_dotenv
from evals.harness.metrics import aggregate, score, summary_markdown
from evals.harness.systems import SYSTEMS
from pagerpilot.sim import FAULT_IDS, make_fault

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def parse_runs(spec: str) -> dict[str, int]:
    out = {"default": 1}
    for part in spec.split(","):
        k, v = part.split("=")
        out[k.strip()] = int(v)
    return out


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        return "unknown"


def load_records(out: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((out / "runs").glob("*.json"))]


def write_summary(out: Path, meta: dict) -> dict:
    recs = load_records(out)
    agg = aggregate(recs)
    (out / "summary.json").write_text(json.dumps({"meta": meta, **agg}, indent=2, default=str), encoding="utf-8")
    (out / "SUMMARY.md").write_text(summary_markdown(agg, meta), encoding="utf-8")
    return agg


async def main_async(a) -> None:
    out = Path(a.out)
    (out / "runs").mkdir(parents=True, exist_ok=True)
    systems = [SYSTEMS[s] for s in a.systems.split(",")]
    faults = FAULT_IDS if a.faults == "all" else a.faults.split(",")
    variants = [int(v) for v in a.variants.split(",")]
    runs = parse_runs(a.runs)

    if a.backend == "offline":
        from evals.harness.backends import OfflineBackend
        if a.llm == "oracle":
            from evals.harness.oracle import oracle_llm
            backend = OfflineBackend(lambda f, v: oracle_llm(f, v), use_llm_grader=False)
            model = "oracle (mechanics check, not a result)"
        else:
            from pagerpilot.llm import OpenAICompatLLM
            backend = OfflineBackend(lambda f, v: OpenAICompatLLM())
            model = os.getenv("LLM_MODEL")
        fault_meta = {f: {v: make_fault(f, v).meta() for v in variants} for f in faults}
        verify = "simulated shop: green on first check (stable_s=0)"
    else:
        from evals.harness.backends import LiveBackend
        backend = LiveBackend(triage_url=os.environ["TRIAGE_PUBLIC_URL"], triage_token=os.environ["TRIAGE_API_TOKEN"],
                              approval_url=os.getenv("APPROVAL_UI_URL", "http://localhost:8080"),
                              approver=tuple(os.environ["EVAL_APPROVER"].split(":", 1)),
                              observer_url=os.getenv("OBSERVER_PUBLIC_URL", "http://localhost:9200"),
                              stable_s=float(os.getenv("VERIFY_STABLE_S", 60)))
        listed = {f["id"]: f for f in backend.faults()}
        # R1 (docs/REQUESTS.md): live logs show the blocker's pid, so killing it by pid is also correct for F06.
        LIVE_EQUIVALENTS = {"F06": [["terminate_backends", {"pid": "*"}]]}
        fault_meta = {f: {v: {**listed[f], "variant": v,
                              "correct_actions": listed[f]["correct_actions"] + LIVE_EQUIVALENTS.get(f, [])}
                          for v in variants} for f in faults}
        model = os.getenv("LLM_MODEL")
        verify = f"live: all services green and stable for {os.getenv('VERIFY_STABLE_S', 60)} s"

    meta = {"backend": a.backend, "model": model, "date": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "commit": git_commit(), "n_faults": len(faults), "variants": variants,
            "runs": {s.name: runs.get(s.name, runs["default"]) for s in systems},
            "approval_policy": "auto-approve every step through the real token path (disclosed)", "verify": verify}
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    sem = asyncio.Semaphore(a.concurrency if a.backend == "offline" else 1)
    max_run = max(runs.get(s.name, runs["default"]) for s in systems)

    async def one(system, f, v, r):
        path = out / "runs" / f"{system.name}__{f}__v{v}__r{r}.json"
        if path.exists():
            return
        async with sem:
            try:
                rec = await backend.run(system, f, v, r)
            except Exception as e:  # keep going; record the harness error as a failed run
                rec = {"system": system.name, "fault": f, "variant": v, "run": r, "backend": a.backend,
                       "outcome": "harness_error", "escalation_reason": f"{type(e).__name__}: {e}"[:300],
                       "executed": [], "budget": {}, "revision": 0}
            rec = score(rec, fault_meta[f][v])
            path.write_text(json.dumps(rec, indent=2, default=str), encoding="utf-8")
            print(f"{system.name:15} {f} v{v} r{r}: {rec['outcome']:<10} ttr={rec.get('ttr_s')} "
                  f"tok={rec['tokens']} collateral={rec['collateral_actions']}", flush=True)

    for r in range(1, max_run + 1):            # run 1 of everything first (memory effect)
        batch = [one(s, f, v, r) for s in systems if r <= runs.get(s.name, runs["default"])
                 for f in faults for v in variants]
        await asyncio.gather(*batch)
        write_summary(out, meta)
    agg = write_summary(out, meta)
    for name, s in agg["systems"].items():
        print(f"== {name}: recovered {s['recovered']}/{s['n']} ({s['recovery_rate']:.0%}), "
              f"tokens/incident {s['tokens_mean']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["offline", "live"], default="offline")
    ap.add_argument("--llm", choices=["real", "oracle"], default="real")
    ap.add_argument("--systems", default="full,no_rag,no_memory,no_replan,b1_single_shot,b0_restart_all")
    ap.add_argument("--faults", default="all")
    ap.add_argument("--variants", default="0,1,2")
    ap.add_argument("--runs", default="full=3,default=1")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--out", default=None)
    ap.add_argument("--summarize", default=None)
    a = ap.parse_args()
    load_dotenv()
    if a.summarize:
        out = Path(a.summarize)
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        agg = write_summary(out, meta)
        print(json.dumps({k: {"recovered": v["recovered"], "n": v["n"]} for k, v in agg["systems"].items()}))
        return
    a.out = a.out or f"evals/results/{a.backend}_{dt.datetime.now():%Y%m%d_%H%M}"
    asyncio.run(main_async(a))


if __name__ == "__main__":
    main()
