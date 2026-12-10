"""LOCAL TEST FIXTURE ONLY. Known answers test plumbing; they do not measure model quality."""
import json
import re
import time
from fastapi import FastAPI, Request
from pydantic import BaseModel
from evals.harness.oracle import oracle_llm, CITES
from pagerpilot.triage.runbooks import load_runbooks

app=FastAPI(title="Scripted model fixture - not performance evidence")
state={"fault":"F01", "grade_calls":0, "plan_calls":0, "force_retry":False}
chunks={c.id:c for c in load_runbooks()}


@app.get("/healthz")
def healthz():
    return {"ok":True,"fixture":True}


@app.post("/scenario")
async def scenario(request: Request):
    body=await request.json()
    state.update(fault=body["fault"],grade_calls=0,plan_calls=0,force_retry=body.get("force_retry",False))
    return {"fixture":True,**state}


@app.post("/v1/chat/completions")
async def complete(request: Request):
    body=await request.json()
    user=body["messages"][-1]["content"]
    if body["response_format"]["json_schema"]["name"]=="Grade":
        state["grade_calls"]+=1
        retry=state["force_retry"] and state["grade_calls"]==1
        ids=re.findall(r"(?m)^id=(rb-[a-z]+-[0-9]+) service=\w+ status=current",user)
        index=1 if state["fault"]=="F11" and state["plan_calls"] else 0
        needed=CITES[state["fault"]][index]
        retry=retry or needed not in ids
        chunk=chunks[needed]
        out={"relevant_ids":ids,"sufficient":not retry,"reason":"scripted fixture",
             "next_query":(chunk.title+' '+' '.join(chunk.symptoms))[:200] if retry else None,
             "service_filter":chunk.service if retry else None}
    else:
        state["plan_calls"]+=1
        out=oracle_llm(state["fault"]).script["plan"]("",user)
        if state["fault"]=="F06":
            out["steps"][0]["params_json"]=json.dumps({"app_name":"nightly_etl"})
    content=json.dumps(out)
    return {"id":"local-fixture","object":"chat.completion","created":int(time.time()),"model":"scripted-fixture",
            "choices":[{"index":0,"message":{"role":"assistant","content":content},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":len(user)//4,"completion_tokens":len(content)//4,"total_tokens":(len(user)+len(content))//4}}
