"""Oracle planner for harness *mechanics* tests only (CI). It knows each fault's correct fix, so any
non-recovery means a harness/plumbing bug, not a model mistake. Never used for reported results."""
from __future__ import annotations

import json

from pagerpilot.llm import ScriptedLLM
from pagerpilot.sim import make_fault

# fault -> per-stage list of (action, params, citation)
CITES = {"F01": ["rb-redis-001"], "F02": ["rb-db-001"], "F03": ["rb-worker-001"] * 2, "F04": ["rb-api-001"],
         "F05": ["rb-db-002"], "F06": ["rb-db-003"], "F07": ["rb-worker-004"] * 2, "F08": ["rb-api-002"],
         "F09": ["rb-api-003"] * 2, "F10": ["rb-api-004"], "F11": ["rb-redis-001", "rb-redis-003"],
         "F12": ["rb-db-004"] * 2}


def oracle_llm(fault: str, variant: int = 0) -> ScriptedLLM:
    spec = make_fault(fault, variant)
    steps = [(opts[0][0], opts[0][1], CITES[fault][i]) for i, opts in enumerate(spec.fix)]

    def plan(system, user):
        # F11 is a cascade: the second step's runbook is only retrieved after redis is back
        todo = steps[:1] if fault == "F11" and "PREVIOUS ATTEMPTS" not in user else \
            (steps[1:] if fault == "F11" else steps)
        return {"root_cause": spec.expected_root_cause, "service": spec.root_cause_service, "confidence": 0.9,
                "evidence": ["oracle"],
                "steps": [{"action": a, "params_json": json.dumps(p), "citation_chunk_id": c,
                           "expected_effect": f"{a} {p}", "verify_check": "health"} for a, p, c in todo]}
    return ScriptedLLM({"plan": plan})
