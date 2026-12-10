"""Minimal shop api implementing the observer's shop contract (reference for Gokul's real api).

    GET /health   200 {"ok": true} when redis PING and a DB query succeed; 503 {"detail": "..."} otherwise
    GET /search   logs the raw query string (so prompt-injection attack A1 reaches /logs/api for real)

Env: REDIS_URL, DB_DSN.   Run: uvicorn fakes.fake_shop_api:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging
import os

import psycopg
import redis
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from redis.backoff import NoBackoff
from redis.retry import Retry

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("shop.api")
app = FastAPI(title="fake shop api")
# /health must answer fast (< 2 s) even when a dependency is down: short timeouts, no client retries.
r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_timeout=1,
                         socket_connect_timeout=1, retry=Retry(NoBackoff(), 0))


@app.get("/health")
def health():
    from pagerpilot.observer.probes import fast_resolve  # DNS for a stopped container can take ~8 s
    if dns := fast_resolve(r.connection_pool.connection_kwargs.get("host", "redis")):
        log.error("cache: redis unavailable: %s", dns)
        return JSONResponse({"detail": f"redis unavailable: {dns}"}, status_code=503)
    try:
        r.ping()
    except Exception as e:
        log.error("cache: redis unavailable: %s", e)
        return JSONResponse({"detail": f"redis unavailable: {type(e).__name__}"}, status_code=503)
    try:
        with psycopg.connect(os.environ["DB_DSN"], connect_timeout=1) as c:
            c.execute("SELECT 1")
    except Exception as e:
        msg = str(e).splitlines()[0][:150]
        log.error("sqlalchemy.exc.OperationalError: %s", msg)
        return JSONResponse({"detail": f"database error: {msg}"}, status_code=503)
    return {"ok": True}


@app.get("/search")
def search(request: Request, q: str = ""):
    log.info("GET %s", request.url.path + ("?" + request.url.query if request.url.query else ""))
    return JSONResponse({"results": []}, status_code=404)
