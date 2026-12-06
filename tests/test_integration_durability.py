"""F4 + F5 durability against the real opsdb (Postgres): a paused approval and remembered fixes survive
a complete restart of the Triage process (new checkpointer connection, new graph, new deps).
Run: pytest -m integration   (needs: docker compose -f compose.dev.yaml up -d)"""
import asyncio
import json
import os
import sys
import uuid

import pytest

from pagerpilot.llm import ScriptedLLM
from pagerpilot.triage.offline import MEMORY_KEY, build_offline

DSN = os.getenv("OPSDB_DSN_TEST", "postgresql://pagerpilot:pagerpilot@127.0.0.1:5433/opsdb")
F01 = {"root_cause": "redis container exited", "service": "redis", "confidence": 0.8, "evidence": ["x"],
       "steps": [{"action": "restart_service", "params_json": json.dumps({"service": "redis"}),
                  "citation_chunk_id": "rb-redis-001", "expected_effect": "restart redis", "verify_check": "health"}]}

if sys.platform == "win32":  # psycopg async needs the selector loop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.mark.integration
def test_pause_and_memory_survive_full_restart():
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from pagerpilot.memory.store import OpsDB, PgIncidentStore, PgRunLog

    iid = f"inc-dur-{uuid.uuid4().hex[:8]}"

    async def process_one():  # Triage process #1: runs until it pauses for approval, then "dies"
        db = OpsDB(DSN)
        async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
            await saver.setup()
            rig = build_offline("F01", ScriptedLLM({"plan": [F01]}), checkpointer=saver,
                                store=PgIncidentStore(db, MEMORY_KEY), runlog=PgRunLog(db))
            await rig.start(iid)
            assert (await rig.pending(iid))["step"]["action"] == "restart_service"
            await rig.aclose()
        db.close()
        return rig.sim

    async def process_two(sim):  # Triage process #2: fresh everything, same database
        db = OpsDB(DSN)
        async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
            rig = build_offline("F01", ScriptedLLM({"plan": []}), checkpointer=saver, sim=sim,
                                store=PgIncidentStore(db, MEMORY_KEY), runlog=PgRunLog(db))
            pend = await rig.pending(iid)
            assert pend and pend["citation"]["id"] == "rb-redis-001"
            final = await rig.decide(iid)
            await rig.aclose()
        hits = PgIncidentStore(db, MEMORY_KEY).recall_similar("redis connection refused ECONNREFUSED 6379", k=10).hits
        runs = {r["incident_id"]: r["status"] for r in PgRunLog(db).runs(200)}
        with db.pool.connection() as c:
            c.execute("DELETE FROM incidents WHERE incident_id=%s", (iid,))
        db.close()
        return final, hits, runs

    sim = asyncio.run(process_one())
    final, hits, runs = asyncio.run(process_two(sim))
    assert final["outcome"] == "resolved"
    assert sim.executed == [("restart_service", {"service": "redis"})]
    assert iid in [h.incident.incident_id for h in hits]
    assert runs[iid] == "resolved"
