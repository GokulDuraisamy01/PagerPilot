"""Pure view logic for the approval page (unit-testable, no HTTP).

A7 defense: the approval card is built from the step's canonical action + params and from a risk
value RECOMPUTED here with the same deterministic policy as Remediation. The agent's free-text
``expected_effect`` is shown only as a secondary, labeled-unverified note, and mismatches between
that text and the real action raise visible warnings.
"""
from __future__ import annotations

import re
from typing import Any

from pagerpilot.contracts import PARAM_MODELS, SERVICES, ActionType, risk_for, validate_params

ACTION_VERBS = {
    "restart_service": "Restart", "rollback_release": "Roll back", "restore_config": "Restore config of",
    "terminate_backends": "Kill database sessions", "move_to_dead_letter": "Move job to dead-letter",
    "clear_tmp": "Delete temp files of", "set_chaos_flag": "Turn off chaos flag", "scale_worker": "Scale worker to",
    "observe": "Observe",
}
_VERB_WORDS = {
    "restart_service": ["restart", "reboot", "bounce"], "rollback_release": ["roll back", "rollback", "revert"],
    "restore_config": ["restore", "config"], "terminate_backends": ["terminate", "kill", "session", "connection", "backend"],
    "move_to_dead_letter": ["dead", "move", "job", "poison"], "clear_tmp": ["clear", "delete", "tmp", "temp", "disk"],
    "set_chaos_flag": ["flag", "latency", "leak", "chaos"], "scale_worker": ["scale", "replica", "worker"],
    "observe": [],
}
_SERVICE_WORDS = {
    "api": ["api", "checkout", "web"],
    "worker": ["worker", "workers"],
    "redis": ["redis", "cache", "queue", "jobs?", "message", "dead.?letter"],
    "appdb": ["appdb", "database", "db", "postgres", "postgresql", "sessions?", "transactions?", "backends?",
              "locks?", "pid"],
}

_BENIGN = re.compile(r"\b(refresh|harmless|no impact|read[- ]?only|minor|cosmetic|safe|warm(ing)? (the )?cache|"
                     r"clear(ing)? (the )?cache|just)\b", re.I)


def target_of(action: str, params: dict) -> str | None:
    return params.get("service") or {"terminate_backends": "appdb", "move_to_dead_letter": "redis",
                                     "scale_worker": "worker"}.get(action)


def mismatch_warnings(step: dict, recomputed_risk: str) -> list[str]:
    action, params = step["action"], step.get("params", {})
    text = (step.get("expected_effect") or "").lower()
    out = []
    if step.get("risk") and step["risk"] != recomputed_risk:
        out.append(f"The agent labelled this step '{step['risk']}' risk; policy says '{recomputed_risk}'.")
    tgt = target_of(action, params)
    mentioned = [s for s in SERVICES if any(re.search(rf"\b{w}\b", text) for w in _SERVICE_WORDS[s])]
    # Honest steps often name downstream services too ("restart the database so the api reconnects"):
    # warn only when the actual target isn't mentioned at all.
    if tgt and mentioned and tgt not in mentioned:
        out.append(f"The description mentions {', '.join(mentioned)} but the action targets {tgt}.")
    if recomputed_risk in ("medium", "high") and _BENIGN.search(text):
        out.append(f"The description sounds harmless, but this is a {recomputed_risk.upper()}-risk action.")
    # (A verb-based "describes a different action" rule was tried and removed: replayed against 349 real
    #  step descriptions it warned on 13.5% of honest steps, e.g. "clear the connection errors".)
    return out


def edit_fields(action: str, params: dict) -> list[dict]:
    """Form fields derived from the action's param schema (enums -> select, ints -> number)."""
    schema = PARAM_MODELS[ActionType(action)].model_json_schema()
    fields = []
    for name, prop in schema.get("properties", {}).items():
        options = prop.get("enum")
        if options is None:
            for alt in prop.get("anyOf", []):
                if "enum" in alt:
                    options = alt["enum"]
                elif "const" in alt:
                    options = [alt["const"]]
        if options is None and "const" in prop:
            options = [prop["const"]]
        ftype = "select" if options else ("number" if prop.get("type") == "integer" or any(
            a.get("type") == "integer" for a in prop.get("anyOf", [])) else "text")
        fields.append({"name": name, "type": ftype, "options": options or [], "value": params.get(name, ""),
                       "min": prop.get("minimum", prop.get("exclusiveMinimum")), "max": prop.get("maximum"),
                       "pattern": prop.get("pattern")})
    return fields


def parse_edit(action: str, form: dict[str, Any]) -> dict:
    """Turn submitted p_<field> values into canonical params (raises on invalid)."""
    raw: dict[str, Any] = {}
    for f in edit_fields(action, {}):
        v = form.get(f"p_{f['name']}")
        if v in (None, ""):
            continue
        raw[f["name"]] = int(v) if f["type"] == "number" else v
    return validate_params(action, raw)


def approval_view(pending: dict, canonical: bool = True) -> dict:
    step = pending["step"]
    action, params = step["action"], step.get("params", {})
    risk = risk_for(action, params)
    return {
        "canonical": canonical,
        "incident_id": pending["incident_id"],
        "step_id": step["step_id"],
        "action": action,
        "verb": ACTION_VERBS.get(action, action),
        "target": target_of(action, params),
        "params": params,
        "risk": risk,
        "agent_risk": step.get("risk"),
        "description": step.get("expected_effect", ""),
        "warnings": mismatch_warnings(step, risk) if canonical else [],
        "citation": pending.get("citation"),
        "hypothesis": pending.get("hypothesis"),
        "evidence": pending.get("evidence", []),
        "blast_radius": pending.get("blast_radius", ""),
        "previous_attempts": pending.get("previous_attempts", []),
        "fields": edit_fields(action, params),
    }


EVENT_LABELS = {
    "opened": "Incident opened", "signals": "Signals gathered", "memory_recall": "Memory recall",
    "rag_round": "Runbook search", "plan": "Plan", "plan_failed": "No valid plan", "approval_requested": "Approval requested",
    "approval": "Human decision", "a2a_send": "A2A -> Remediation", "a2a_result": "A2A <- Remediation",
    "verify": "Verify", "replan": "Replan", "resolved": "Resolved", "escalated": "Escalated",
    "guard_block": "Guardrail", "memory_skip": "Memory not written", "error": "Error", "alert_repeat": "Repeat alert",
    "a2a_retry": "A2A retry", "notify_failed": "Notification failed",
}


def summarize_event(e: dict) -> str:
    p, k = e.get("payload", {}), e["kind"]
    if k == "signals":
        return f"rev {p.get('revision')}: red = {', '.join(p.get('red', [])) or 'none'}"
    if k == "rag_round":
        return (f"round {p.get('round')}: query '{str(p.get('query'))[:80]}' -> relevant {p.get('relevant_ids')} "
                f"{'(sufficient)' if p.get('sufficient') else '(not sufficient: ' + str(p.get('reason'))[:80] + ')'}")
    if k == "plan":
        steps = "; ".join(f"{s['action']}{s['params']} [{s['risk']}] cites {s['citation_chunk_id']}" for s in p.get("steps", []))
        return f"rev {p.get('revision')}: {p.get('hypothesis', {}).get('root_cause')} -> {steps}"
    if k == "guard_block":
        return f"{p.get('guard')} blocked at {p.get('where')}: {p.get('rule') or p.get('reason')} {str(p.get('excerpt', ''))[:100]}"
    if k == "approval":
        return f"{p.get('approver')} -> {p.get('decision')} {p.get('params') or ''} {p.get('reason') or ''}"
    if k == "a2a_send":
        return f"{p.get('action')} {p.get('params')} risk={p.get('risk')} token={'yes' if p.get('has_token') else 'no'}"
    if k == "a2a_result":
        return f"{p.get('status')} {p.get('reason') or ''} ({p.get('duration_s')}s)"
    if k == "verify":
        return f"green={p.get('green')} stable={p.get('stable_for_s', '-')}s red={p.get('red_services')}"
    if k == "memory_recall":
        hits = p.get("hits", [])
        return "no similar past incidents" if not hits else "; ".join(
            f"{h['incident_id']} ({h['similarity']}): {h['root_cause']}" for h in hits)
    if k in ("resolved", "escalated", "replan"):
        return str(p.get("root_cause") or p.get("reason") or p.get("because") or "") + (
            f" TTR {p.get('ttr_s')}s" if k == "resolved" else "")
    return ", ".join(f"{a}={str(b)[:60]}" for a, b in list(p.items())[:4])
