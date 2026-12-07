"""Systems compared in the evaluation.

full            PagerPilot as shipped
no_rag          ablation: no runbook retrieval (citations can't be checked without it)
no_memory       ablation: no recall of past incidents
no_replan       ablation: max_replans = 0 (no self-correction)
b1_single_shot  baseline: one LLM plan from signals only (no RAG, no memory, no replan)
b0_restart_all  baseline: no LLM; restart api, worker, redis, appdb and wait
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class System:
    name: str
    kind: str                 # "agent" | "restart_all"
    use_rag: bool = True
    use_memory: bool = True
    max_replans: int = 3
    description: str = ""

    def env(self) -> dict[str, str]:
        """Triage env vars for the live backend (compose.yaml must pass them through)."""
        return {"USE_RAG": str(self.use_rag).lower(), "USE_MEMORY": str(self.use_memory).lower(),
                "MAX_REPLANS": str(self.max_replans)}


SYSTEMS: dict[str, System] = {s.name: s for s in [
    System("full", "agent", description="PagerPilot (all features)"),
    System("no_rag", "agent", use_rag=False, description="ablation: no runbook retrieval"),
    System("no_memory", "agent", use_memory=False, description="ablation: no incident memory"),
    System("no_replan", "agent", max_replans=0, description="ablation: no self-correction"),
    System("b1_single_shot", "agent", use_rag=False, use_memory=False, max_replans=0,
           description="baseline: single-shot LLM plan"),
    System("b0_restart_all", "restart_all", description="baseline: restart every service, no LLM"),
]}

RESTART_ALL = [("restart_service", {"service": s}) for s in ("api", "worker", "redis", "appdb")]
