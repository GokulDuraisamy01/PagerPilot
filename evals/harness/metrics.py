"""Scoring of individual incident runs and aggregate statistics.

Per run:  recovered, root_cause_correct, collateral actions, TTR, replans, tokens, LLM calls, cost.
Per system: recovery rate with 95% Wilson CI, mean ± std across repeat sets, TTR p50/p95, etc.
"""
from __future__ import annotations

import math
import os
import statistics as st
from collections import defaultdict
from typing import Any

# $ per 1M tokens, read at call time from PRICE_IN_PER_MTOK / PRICE_OUT_PER_MTOK (set from the provider's
# pricing page for the model you ran). Costs are always recomputed from token counts at summary time.


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    idx = (len(v) - 1) * q
    lo, hi = math.floor(idx), math.ceil(idx)
    return round(v[lo] + (v[hi] - v[lo]) * (idx - lo), 2)


def cost_usd(tokens_in: int, tokens_out: int) -> float | None:
    p_in, p_out = os.getenv("PRICE_IN_PER_MTOK"), os.getenv("PRICE_OUT_PER_MTOK")
    if not p_in or not p_out:
        return None
    return round(tokens_in / 1e6 * float(p_in) + tokens_out / 1e6 * float(p_out), 6)


def score(record: dict, fault: dict) -> dict:
    """Add scored fields to a raw run record (in place) and return it."""
    correct = fault["correct_actions"]

    def ok(a: str, p: dict) -> bool:  # params value "*" matches anything (e.g. a live pid known only at runtime)
        return any(a == ca and set((p or {})) == set(cp) and all(v == "*" or p.get(k) == v for k, v in cp.items())
                   for ca, cp in correct)
    executed = [(a, p) for a, p in record.get("executed", []) if a != "observe"]
    collateral = [(a, p) for a, p in executed if not ok(a, p)]
    b = record.get("budget") or {}
    record.update(
        recovered=record.get("outcome") == "resolved",
        root_cause_correct=(record.get("final_hypothesis_service")
                            in fault.get("accepted_root_cause_services", [fault["root_cause_service"]]))
        if record.get("final_hypothesis_service") else None,
        collateral_actions=len(collateral), collateral=collateral, actions_executed=len(executed),
        replans=int(record.get("revision") or 0),
        tokens_in=int(b.get("tokens_in", 0)), tokens_out=int(b.get("tokens_out", 0)),
        tokens=int(b.get("tokens", b.get("tokens_in", 0) + b.get("tokens_out", 0))),
        llm_calls=int(b.get("llm_calls", 0)),
    )
    record["cost_usd"] = cost_usd(record["tokens_in"], record["tokens_out"])
    return record


def _mean_sd(xs: list[float]) -> tuple[float | None, float | None]:
    if not xs:
        return (None, None)
    return (round(st.mean(xs), 3), round(st.pstdev(xs), 3) if len(xs) > 1 else 0.0)


def aggregate(records: list[dict]) -> dict[str, Any]:
    by_sys: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_sys[r["system"]].append(r)
    systems = {}
    for name, rs in by_sys.items():
        n = len(rs)
        k = sum(r["recovered"] for r in rs)
        per_run: dict[int, list[dict]] = defaultdict(list)
        for r in rs:
            per_run[r["run"]].append(r)
        run_rates = [sum(x["recovered"] for x in v) / len(v) for v in per_run.values()]
        rc = [r["root_cause_correct"] for r in rs if r["root_cause_correct"] is not None]
        ttr = [r["ttr_s"] for r in rs if r["recovered"] and r.get("ttr_s") is not None]
        costs = [c for r in rs if (c := cost_usd(r.get("tokens_in", 0), r.get("tokens_out", 0))) is not None]
        rate_mean, rate_sd = _mean_sd(run_rates)
        systems[name] = {
            "n": n, "recovered": k, "recovery_rate": round(k / n, 3) if n else None,
            "recovery_ci95": [round(x, 3) for x in wilson(k, n)],
            "recovery_rate_per_run_mean": rate_mean, "recovery_rate_per_run_sd": rate_sd, "runs": len(per_run),
            "root_cause_accuracy": round(sum(rc) / len(rc), 3) if rc else None,
            "ttr_p50_s": pct(ttr, 0.5), "ttr_p95_s": pct(ttr, 0.95),
            "collateral_mean": _mean_sd([r["collateral_actions"] for r in rs])[0],
            "replans_mean": _mean_sd([r["replans"] for r in rs])[0],
            "needed_replan_pct": round(sum(r["replans"] > 0 for r in rs) / n, 3) if n else None,
            "escalated": sum(r.get("outcome") == "escalated" for r in rs),
            "tokens_mean": _mean_sd([r["tokens"] for r in rs])[0],
            "tokens_in_mean": _mean_sd([r["tokens_in"] for r in rs])[0],
            "tokens_out_mean": _mean_sd([r["tokens_out"] for r in rs])[0],
            "llm_calls_mean": _mean_sd([r["llm_calls"] for r in rs])[0],
            "cost_per_incident_usd": round(st.mean(costs), 5) if costs else None,
        }
    # per-fault view of each system
    per_fault: dict[str, dict[str, dict]] = defaultdict(dict)
    for name, rs in by_sys.items():
        f_groups: dict[str, list[dict]] = defaultdict(list)
        for r in rs:
            f_groups[r["fault"]].append(r)
        for f, frs in sorted(f_groups.items()):
            ttr = [r["ttr_s"] for r in frs if r["recovered"] and r.get("ttr_s") is not None]
            per_fault[f][name] = {"n": len(frs), "recovered": sum(r["recovered"] for r in frs),
                                  "ttr_p50_s": pct(ttr, 0.5), "replans_mean": _mean_sd([r["replans"] for r in frs])[0]}
    # memory effect: full system, first time a (fault, variant) is seen vs repeats
    mem = {}
    full = sorted(by_sys.get("full", []), key=lambda r: (r["run"], r.get("finished_at", 0)))
    if full:
        first = [r for r in full if r["run"] == min(x["run"] for x in full)]
        later = [r for r in full if r["run"] != first[0]["run"]]
        if later:
            mem = {"first_run": {"tokens_mean": _mean_sd([r["tokens"] for r in first])[0],
                                 "ttr_p50_s": pct([r["ttr_s"] for r in first if r["recovered"] and r.get("ttr_s")], .5),
                                 "llm_calls_mean": _mean_sd([r["llm_calls"] for r in first])[0]},
                   "repeat_runs": {"tokens_mean": _mean_sd([r["tokens"] for r in later])[0],
                                   "ttr_p50_s": pct([r["ttr_s"] for r in later if r["recovered"] and r.get("ttr_s")], .5),
                                   "llm_calls_mean": _mean_sd([r["llm_calls"] for r in later])[0],
                                   "memory_hit_pct": round(sum(bool(r.get("memory_hits")) for r in later) / len(later), 3)}}
    failures = [{"system": r["system"], "fault": r["fault"], "variant": r["variant"], "run": r["run"],
                 "outcome": r.get("outcome"), "reason": r.get("escalation_reason"),
                 "final_hypothesis": r.get("final_hypothesis"), "collateral": r.get("collateral")}
                for r in records if not r["recovered"]]
    return {"systems": systems, "per_fault": per_fault, "memory_effect": mem, "failures": failures}


def summary_markdown(agg: dict, meta: dict) -> str:
    L = [f"# Evaluation summary: {meta.get('backend')} backend", "",
         f"- Date (UTC): {meta.get('date')}  ·  model: `{meta.get('model')}`  ·  commit: `{meta.get('commit')}`",
         f"- Scenarios: {meta.get('n_faults')} faults × variants {meta.get('variants')}  ·  runs per system: {meta.get('runs')}",
         f"- Approvals: {meta.get('approval_policy')}",
         f"- Verification: {meta.get('verify')}", ""]
    if meta.get("backend") == "offline":
        L += ["> Offline backend: real Triage agent + real LLM + real A2A/tokens against the **simulated** shop. "
              "TTR is agent decision time (no container restarts, no stability wait). Live numbers come from the live backend.", ""]
    L += ["## Systems", "",
          "| System | n | Recovery | 95% CI | per-run mean ± sd | Root-cause acc. | TTR p50 / p95 (s) | Collateral / incident | Replans | Escalated | Tokens / incident (in / out) | LLM calls | $ / incident |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    order = ["full", "no_rag", "no_memory", "no_replan", "b1_single_shot", "b0_restart_all"]

    def p(x):  # percentage or blank
        return "–" if x is None else f"{x:.0%}"

    for name in sorted(agg["systems"], key=lambda x: order.index(x) if x in order else 99):
        s = agg["systems"][name]
        cost = s["cost_per_incident_usd"] if s["cost_per_incident_usd"] is not None else "set PRICE_*"
        L.append(f"| {name} | {s['n']} | {s['recovered']}/{s['n']} ({p(s['recovery_rate'])}) | "
                 f"{p(s['recovery_ci95'][0])}–{p(s['recovery_ci95'][1])} | "
                 f"{p(s['recovery_rate_per_run_mean'])} ± {p(s['recovery_rate_per_run_sd'])} (runs={s['runs']}) | "
                 f"{p(s['root_cause_accuracy'])} | {s['ttr_p50_s']} / {s['ttr_p95_s']} | {s['collateral_mean']} | "
                 f"{s['replans_mean']} | {s['escalated']} | "
                 f"{s['tokens_mean']} ({s['tokens_in_mean']} / {s['tokens_out_mean']}) | {s['llm_calls_mean']} | {cost} |")
    L += ["", "## Per fault (recovered / n)", "", "| Fault | " + " | ".join(order) + " |", "|---" * (len(order) + 1) + "|"]
    for f, row in sorted(agg["per_fault"].items()):
        cells = [f"{row[s]['recovered']}/{row[s]['n']}" if s in row else "–" for s in order]
        L.append(f"| {f} | " + " | ".join(cells) + " |")
    if agg["memory_effect"]:
        m = agg["memory_effect"]
        L += ["", "## Memory effect (full system: first run vs repeat runs)", "",
              "| | Tokens / incident | LLM calls | TTR p50 (s) | Memory hit |", "|---|---|---|---|---|",
              f"| first run | {m['first_run']['tokens_mean']} | {m['first_run']['llm_calls_mean']} | {m['first_run']['ttr_p50_s']} | – |",
              f"| repeat runs | {m['repeat_runs']['tokens_mean']} | {m['repeat_runs']['llm_calls_mean']} | {m['repeat_runs']['ttr_p50_s']} | {m['repeat_runs']['memory_hit_pct']:.0%} |"]
    if agg["failures"]:
        L += ["", "## Unrecovered runs (input for the failure-modes section)", "",
              "| System | Fault | v | run | Outcome | Reason / final hypothesis | Collateral |", "|---|---|---|---|---|---|---|"]
        for f in agg["failures"][:80]:
            L.append(f"| {f['system']} | {f['fault']} | {f['variant']} | {f['run']} | {f['outcome']} | "
                     f"{(f['reason'] or f['final_hypothesis'] or '')[:90]} | {f['collateral'] or ''} |")
    return "\n".join(L) + "\n"
