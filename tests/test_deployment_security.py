"""Requires python -m evals.validation.run up (isolated local-model stack only)."""
import json
import subprocess
import uuid

import httpx
import pytest

pytestmark=pytest.mark.integration
PREFIX="pagerpilot-readiness"


def inside(service, code):
    result=subprocess.run(["docker","exec",f"{PREFIX}-{service}-1","python","-c",code],
                          capture_output=True,text=True,timeout=30)
    assert result.returncode==0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module",autouse=True)
def requires_stack():
    try:
        httpx.get("http://127.0.0.1:19200/healthz",timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("isolated validation stack is not running")


def test_triage_cannot_alter_approval_nonces_or_audit():
    result=inside("triage","""import os,psycopg,json
with psycopg.connect(os.environ['OPSDB_DSN'],autocommit=True) as c:
    role=c.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0]
    denied=[]
    for q in ["DELETE FROM approval_nonces WHERE false", "SELECT * FROM remediation_audit LIMIT 0"]:
        try: c.execute(q); denied.append(False)
        except psycopg.errors.InsufficientPrivilege: denied.append(True)
    print(json.dumps({'superuser':role,'denied':denied}))
""")
    assert result=={"superuser":False,"denied":[True,True]}


def test_remediation_has_insert_audit_privilege_without_ownership():
    result=inside("remediation","""import os,psycopg,json
with psycopg.connect(os.environ['OPSDB_DSN']) as c:
    print(json.dumps(c.execute("SELECT rolsuper, has_table_privilege(current_user,'remediation_audit','INSERT'), has_table_privilege(current_user,'incidents','UPDATE') FROM pg_roles WHERE rolname=current_user").fetchone()))
""")
    assert result==[False,True,False]


def test_redis_requires_auth_and_observer_cannot_write():
    result=inside("observer","""import os,redis,json
unauth=False
try: redis.Redis(host='redis',socket_timeout=2).ping()
except redis.exceptions.AuthenticationError: unauth=True
r=redis.Redis.from_url(os.environ['SHOP_REDIS_URL'])
denied=False
try: r.set('queue:test:forbidden','x')
except redis.exceptions.ResponseError: denied=True
print(json.dumps({'unauth_denied':unauth,'write_denied':denied,'read_ok':r.ping()}))
""")
    assert result=={"unauth_denied":True,"write_denied":True,"read_ok":True}


def test_proxies_reject_control_plane_even_from_privileged_clients():
    result=inside("remediation","""import httpx,json
r=httpx.post('http://socket-proxy-rw:2375/containers/pagerpilot-readiness-triage-1/restart')
print(json.dumps(r.status_code))
""")
    assert result==403
    result=inside("observer","""import httpx,json
r=httpx.get('http://socket-proxy-ro:2375/containers/pagerpilot-readiness-remediation-1/json')
print(json.dumps(r.status_code))
""")
    assert result==403


def test_unauthenticated_request_is_persisted():
    def count():
        out=subprocess.run(["docker","exec",f"{PREFIX}-opsdb-1","psql","-U","pagerpilot","-d","opsdb","-tAc",
            "SELECT count(*) FROM remediation_audit WHERE outcome='unauthorized_peer'"],capture_output=True,text=True,timeout=20)
        assert out.returncode==0,out.stderr
        return int(out.stdout.strip())
    before=count()
    assert httpx.post("http://127.0.0.1:19100/",json={}).status_code==401
    assert count()==before+1


def test_dead_letter_script_moves_one_job_atomically_under_redis_acl():
    result=inside("remediation","""import os,redis,json,uuid
from pagerpilot.remediation.actions import MOVE_JOB_LUA
r=redis.Redis.from_url(os.environ['REMEDIATOR_REDIS_URL'])
prefix='queue:test:'+uuid.uuid4().hex
keys=[prefix+':processing',prefix+':orders',prefix+':dead']
job=json.dumps({'id':'job:00000000-0000-4000-8000-000000000001'})
try:
    r.rpush(keys[0],job)
    moved=r.eval(MOVE_JOB_LUA,3,*keys,'job:00000000-0000-4000-8000-000000000001')
    ok=bool(moved) and r.llen(keys[0])==0 and r.lrange(keys[2],0,-1)==[job.encode()]
    print(json.dumps(ok))
finally:
    for key in keys:
        for raw in r.lrange(key,0,-1): r.lrem(key,0,raw)
""")
    assert result is True


def test_dead_letter_destination_failure_preserves_source_job():
    prefix="queue:test:"+uuid.uuid4().hex
    source,destination=prefix+":source",prefix+":dead"
    def redis_cli(*args):
        result=subprocess.run(["docker","exec",f"{PREFIX}-redis-1","redis-cli",*args],
                              capture_output=True,text=True,timeout=20)
        assert result.returncode==0,result.stderr
    redis_cli("SET",destination,"wrong-type")
    try:
        code=f"""import os,redis,json
from pagerpilot.remediation.actions import MOVE_JOB_LUA
r=redis.Redis.from_url(os.environ['REMEDIATOR_REDIS_URL'])
job=json.dumps({{'id':'job:00000000-0000-4000-8000-000000000002'}})
r.rpush({source!r},job)
failed=False
try: r.eval(MOVE_JOB_LUA,3,{source!r},{(prefix+':other')!r},{destination!r},'job:00000000-0000-4000-8000-000000000002')
except redis.exceptions.ResponseError: failed=True
print(json.dumps(failed and r.lrange({source!r},0,-1)==[job.encode()]))
"""
        assert inside("remediation",code) is True
    finally:
        redis_cli("DEL",source,destination,prefix+":other")
