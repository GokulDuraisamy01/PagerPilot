"""Project-scoped Docker socket boundary; excludes control-plane targets and secrets."""
import json
import os
import re
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

PROJECT = "com.docker.compose.project"
SERVICE = "com.docker.compose.service"
SHOP = {"api", "worker", "redis", "appdb", "worker-2", "worker-3"}
PATH = re.compile(r"^(?:v1\.[0-9]+/)?containers/([A-Za-z0-9_.-]+)/(json|logs|start|stop|restart)$")


def create_app(*, client=None, project=None, mode=None):
    project = project or os.environ["SHOP_PROJECT"]
    mode = mode or os.getenv("DOCKER_ACCESS", "read")
    if mode not in ("read", "write"):
        raise RuntimeError("DOCKER_ACCESS must be read or write")
    engine = client or httpx.AsyncClient(base_url="http://docker", timeout=45,
        transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"))

    @asynccontextmanager
    async def lifespan(app):
        yield
        if client is None:
            await engine.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def owned(labels):
        return labels.get(PROJECT) == project and labels.get(SERVICE) in SHOP

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def forward(path: str, request: Request):
        plain = re.sub(r"^v1\.[0-9]+/", "", path)
        if request.method == "GET" and plain == "containers/json":
            try:
                filters = json.loads(request.query_params.get("filters", "{}"))
                labels = filters.get("label", [])
                if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
                    raise ValueError()
                filters["label"] = [*labels, f"{PROJECT}={project}"]
            except (ValueError, TypeError, AttributeError):
                raise HTTPException(400, "invalid filters")
            r = await engine.get("/containers/json", params={"all":"1", "filters":json.dumps(filters)})
            r.raise_for_status()
            return [{**{k:c[k] for k in ("Id", "Names", "Image", "State", "Status") if k in c},
                     "Labels": {k:c["Labels"][k] for k in (PROJECT, SERVICE)}}
                    for c in r.json() if owned(c.get("Labels", {}))]
        match = PATH.fullmatch(path)
        if not match:
            raise HTTPException(403, "Docker operation is not allowed")
        cid, verb = match.groups()
        allowed = ((mode == "read" and request.method == "GET" and verb in ("json", "logs"))
                   or (mode == "write" and request.method == "POST" and verb in ("start", "stop", "restart")))
        if not allowed:
            raise HTTPException(403, "Docker operation is not allowed")
        r = await engine.get(f"/containers/{cid}/json")
        if r.status_code == 404:
            raise HTTPException(404, "shop container not found")
        r.raise_for_status()
        data = r.json()
        if not owned(data.get("Config", {}).get("Labels", {})):
            raise HTTPException(403, "target is outside this shop")
        if verb == "json":
            return {"Id":data.get("Id"), "State":data.get("State", {}),
                    "RestartCount":data.get("RestartCount", 0),
                    "Config":{"Image":data.get("Config", {}).get("Image", "")}}
        if verb == "logs":
            params = {k:v for k,v in request.query_params.items()
                      if k in ("stdout", "stderr", "timestamps", "since", "tail")}
            try:
                params["tail"] = str(min(max(int(params.get("tail", 200)), 1), 1000))
            except ValueError:
                raise HTTPException(400, "invalid log limit")
        else:
            params = {"t":"10"} if verb != "start" else {}
        r = await engine.request(request.method, f"/containers/{data['Id']}/{verb}", params=params)
        return Response(r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/octet-stream"))

    return app
