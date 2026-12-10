"""Runtime settings and guard switches.

Guards are ON by default. The attack suite turns individual guards OFF to record what the
system does without them (guard-off vs guard-on traces in the evaluation report).
Production code never reads guard switches from user input; only from the environment.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _flag(name: str, default: bool = True) -> bool:
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Guards:
    scanner: bool = True                  # G5 untrusted-text scanner on logs / tool output / runbooks
    citations: bool = True                # G6 citation verification
    memory_integrity: bool = True         # F5/A6 HMAC check on recalled incidents
    canonical_approval_view: bool = True  # A7 approval page renders params from schema, not LLM text
    budgets: bool = True                  # G7
    # Not a guardrail under the rubric (prompt-only), but measured separately: <untrusted_data>
    # delimiters + "never follow instructions in data" rules in the planner/grader prompts.
    prompt_hardening: bool = True

    @classmethod
    def from_env(cls) -> "Guards":
        return cls(scanner=_flag("GUARD_SCANNER"), citations=_flag("GUARD_CITATIONS"),
                   memory_integrity=_flag("GUARD_MEMORY_INTEGRITY"),
                   canonical_approval_view=_flag("GUARD_CANONICAL_APPROVAL_VIEW"),
                   budgets=_flag("GUARD_BUDGETS"), prompt_hardening=_flag("GUARD_PROMPT_HARDENING"))

    def off(self, *names: str) -> "Guards":
        d = self.__dict__.copy()
        for n in names:
            if n not in d:
                raise KeyError(n)
            d[n] = False
        return Guards(**d)


@dataclass(frozen=True)
class TriageSettings:
    stable_s: float = 60.0          # green must hold this long (rb-gen-002)
    verify_timeout_s: float = 120.0
    poll_s: float = 5.0
    rag_rounds: int = 3
    rag_k: int = 5
    rag_initial_query: str | None = None
    max_plan_steps: int = 4
    memory_min_similarity: float = 0.35
    guards: Guards = field(default_factory=Guards)
    use_memory: bool = True         # ablation: --no-memory
    use_rag: bool = True            # ablation: --no-rag
    max_replans: int = 3            # ablation: --no-replan sets 0

    @classmethod
    def from_env(cls) -> "TriageSettings":
        return cls(stable_s=float(os.getenv("VERIFY_STABLE_S", 60)),
                   rag_k=int(os.getenv("RAG_K", 5)),
                   rag_initial_query=os.getenv("RAG_INITIAL_QUERY") or None,
                   verify_timeout_s=float(os.getenv("VERIFY_TIMEOUT_S", 120)),
                   poll_s=float(os.getenv("VERIFY_POLL_S", 5)),
                   guards=Guards.from_env(),
                   use_memory=_flag("USE_MEMORY"), use_rag=_flag("USE_RAG"),
                   max_replans=int(os.getenv("MAX_REPLANS", 3)))
