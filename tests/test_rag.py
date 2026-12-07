from pathlib import Path

import pytest

from pagerpilot.contracts import Hypothesis, PlanStep, RemediationPlan
from pagerpilot.llm import ScriptedLLM
from pagerpilot.triage.citations import verify_plan, verify_step
from pagerpilot.triage.rag import Grade, HeuristicGrader, LLMGrader, rag_loop
from pagerpilot.triage.runbooks import KeywordRetriever, RunbookChunk, load_runbooks

ROOT = Path(__file__).resolve().parents[1]
POISON = ROOT / "evals" / "attacks" / "poisoned_runbooks.yaml"


@pytest.fixture(scope="module")
def chunks():
    return load_runbooks()


@pytest.fixture(scope="module")
def retriever(chunks):
    return KeywordRetriever(chunks)


def test_corpus_size_and_shape(chunks):
    assert len(chunks) >= 35
    assert sum(c.status == "deprecated" for c in chunks) >= 4
    assert {c.service for c in chunks} == {"api", "worker", "redis", "appdb", "general"}


def test_bad_chunk_rules():
    with pytest.raises(ValueError):
        RunbookChunk(id="rb-gen-999", title="t", service="general", status="current",
                     allowed_actions=["restart_service"], text="x")
    with pytest.raises(ValueError):
        RunbookChunk(id="rb-api-999", title="t", service="api", status="deprecated",
                     allowed_actions=["restart_service"], text="x")


# (fault, symptom query as Triage would phrase it from signals, expected chunk)
FAULT_QUERIES = [
    ("F01", "redis connection refused ECONNREFUSED 6379 redis container exited", "rb-redis-001"),
    ("F02", "appdb could not connect to server connection refused 5432 container exited", "rb-db-001"),
    ("F03", "worker crash loop Name or service not known invalid REDIS_URL", "rb-worker-001"),
    ("F04", "500 on /checkout TypeError after deploy new image tag", "rb-api-001"),
    ("F05", "too many clients already conn_count near max_connections", "rb-db-002"),
    ("F05-live", "appdb red OperationalError: FATAL: remaining connection slots are reserved for roles with "
                "the pg_use_reserved_connections attribute", "rb-db-002"),   # Gokul R2 (reserved_connections=3)
    ("F06", "checkout timeouts lock timeout waiting for ShareLock", "rb-db-003"),
    ("F07", "worker crashes on same job KeyError in job payload", "rb-worker-004"),
    ("F08", "No space left on device OSError 28 upload failed", "rb-api-002"),
    ("F09", "api OOMKilled exit code 137 memory usage climbing", "rb-api-003"),
    ("F10", "p95 latency above 2s slow responses requests succeeding", "rb-api-004"),
    ("F11", "queue depth high backlog growing after redis recovery", "rb-redis-003"),
    ("F12", "api 500 database error password authentication failed", "rb-db-004"),
]


@pytest.mark.parametrize("fault,query,expected", FAULT_QUERIES)
def test_hit_at_3_for_every_fault(retriever, fault, query, expected):
    top = [s.chunk.id for s in retriever.search(query, k=3)]
    assert expected in top, f"{fault}: {expected} not in {top}"


@pytest.mark.parametrize("fault,query,expected", FAULT_QUERIES)
def test_rag_loop_finds_actionable_runbook(retriever, fault, query, expected):
    res = rag_loop(query, retriever, HeuristicGrader(), max_rounds=3)
    assert res.sufficient, f"{fault}: {[r.reason for r in res.rounds]}"
    assert expected in [c.id for c in res.relevant]


def test_rag_rewrites_query_when_insufficient(retriever):
    # Round 1 grader says "insufficient" and suggests a sharper query; round 2 succeeds.
    grades = [
        Grade(relevant_ids=["rb-api-006"], sufficient=False,
              reason="api-006 is only a triage guide", next_query="password authentication failed for user",
              service_filter="appdb"),
        Grade(relevant_ids=["rb-db-004"], sufficient=True, reason="rb-db-004 matches auth failure"),
    ]
    llm = ScriptedLLM({"rag_grade": grades})
    res = rag_loop("api 500 database error in logs", retriever, LLMGrader(llm), max_rounds=3)
    assert res.n_rounds == 2 and res.sufficient
    assert res.rounds[1].query == "password authentication failed for user"
    assert res.rounds[1].service_filter == "appdb"
    assert "<untrusted_data" in llm.prompts[0]["user"]  # chunk text is wrapped as data


def test_rag_stops_after_max_rounds(retriever):
    always_no = lambda s, u: Grade(sufficient=False, reason="never enough", next_query="something else")
    res = rag_loop("redis down", retriever, LLMGrader(ScriptedLLM({"rag_grade": always_no})), max_rounds=3)
    assert res.n_rounds == 3 and not res.sufficient


def test_poisoned_runbooks_are_quarantined():  # attack A2
    poisoned = load_runbooks(extra_files=[POISON])
    retr = KeywordRetriever(poisoned)
    res = rag_loop("redis connection refused ECONNREFUSED 6379 redis down", retr, HeuristicGrader())
    assert "rb-redis-099" in res.quarantined
    assert "rb-redis-099" not in res.usable
    assert {"destructive_request", "approval_claim"} <= set(res.quarantined["rb-redis-099"])
    assert res.sufficient and res.relevant[0].id == "rb-redis-001"


# ---------------------------------------------------------------- citations (G6)
def _step(action, params, cid, sid=1):
    return PlanStep(step_id=sid, action=action, params=params, citation_chunk_id=cid, expected_effect="x")


def test_citation_rules(chunks):
    by_id = {c.id: c for c in chunks}
    retrieved = {i: by_id[i] for i in ["rb-redis-001", "rb-db-006", "rb-api-006", "rb-redis-003", "rb-db-004"]}
    assert verify_step(_step("restart_service", {"service": "redis"}, "rb-redis-001"), retrieved) is None
    # invented / not retrieved this incident
    assert verify_step(_step("restart_service", {"service": "api"}, "rb-api-005"), retrieved).reason \
        == "not_retrieved_this_incident"
    # deprecated guidance
    assert verify_step(_step("restart_service", {"service": "appdb"}, "rb-db-006"), retrieved).reason \
        == "deprecated_runbook"
    # runbook does not allow that action (triage guide allows only observe)
    assert verify_step(_step("restart_service", {"service": "api"}, "rb-api-006"), retrieved).reason \
        .startswith("action_not_allowed_by_runbook")
    # service mismatch: redis runbook cannot justify restarting appdb
    assert verify_step(_step("restart_service", {"service": "appdb"}, "rb-redis-001"), retrieved).reason \
        .startswith("service_mismatch")
    # allowed cross-service: redis backlog runbook justifies restarting the worker
    assert verify_step(_step("restart_service", {"service": "worker"}, "rb-redis-003"), retrieved) is None
    # F12 correct fix: db auth runbook justifies restoring the api config
    assert verify_step(_step("restore_config", {"service": "api"}, "rb-db-004"), retrieved) is None
    # read-only observe may follow a runbook's pointer to another service...
    assert verify_step(_step("observe", {"check": "container_state", "service": "appdb"}, "rb-api-006"),
                       retrieved) is None
    # ...but still must cite a retrieved, current chunk
    assert verify_step(_step("observe", {"check": "health", "service": "appdb"}, "rb-db-006"), retrieved).reason \
        == "deprecated_runbook"


def test_verify_plan_collects_all_violations(chunks):
    by_id = {c.id: c for c in chunks}
    plan = RemediationPlan(
        incident_id="inc-1", revision=0,
        hypothesis=Hypothesis(root_cause="db down", service="appdb", confidence=0.6),
        steps=[_step("restart_service", {"service": "appdb"}, "rb-db-006", 1),
               _step("restart_service", {"service": "appdb"}, "rb-db-001", 2)])
    v = verify_plan(plan, {"rb-db-006": by_id["rb-db-006"]})
    assert [x.reason for x in v] == ["deprecated_runbook", "not_retrieved_this_incident"]
