"""The shop api. Implements the shop contract in docs/OBSERVER_API.md §2.

GET /health   200 when checkout can be served; otherwise non-2xx {"detail": "<cause>"}, always within ~2 s
POST /checkout  create an order and enqueue a job
GET /search   logs the raw path + query string (attack A1 reaches /logs/api through this)
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid

import psycopg
import redis
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.backoff import NoBackoff
from redis.retry import Retry

from common import BAD_RELEASES, QUEUE, fast_resolve, flags, host_of, read_json, read_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s api %(message)s")
log = logging.getLogger("api")

CFG = read_json("api.json")
RELEASE = read_text("api_release", "v1.4.2")
TMP_DIR = os.getenv("SHOP_TMP", "/tmp/shop")
r = redis.Redis.from_url(CFG["REDIS_URL"], socket_timeout=1, socket_connect_timeout=1,
                         retry=Retry(NoBackoff(), 0))
log.info("running release %s", RELEASE)
app = FastAPI(title="shop-api")


class Unhealthy(Exception):
    def __init__(self, status: int, detail: str, log_line: str):
        super().__init__(detail)
        self.status, self.detail, self.log_line = status, detail, log_line


@app.middleware("http")
async def access_log(request: Request, call_next):
    resp = await call_next(request)
    q = request.url.query
    log.info("%s %s%s %s", request.method, request.url.path, f"?{q}" if q else "", resp.status_code)
    return resp


LEAK_MB_PER_S = 32  # fast enough that the api is OOMKilled within ~4 s of each start and stays red


def _leak() -> None:
    """F09: while the leak flag is on, grow memory until the container's mem_limit kills it."""
    hoard = []
    while True:
        if flags().get("leak") == "on":
            hoard.append(bytearray(LEAK_MB_PER_S * 1024 * 1024))
            log.warning("memory usage climbing rss=%dMB (leak flag set)", LEAK_MB_PER_S * len(hoard) + 60)
        time.sleep(1)


threading.Thread(target=_leak, daemon=True).start()


def _check_release() -> None:
    if RELEASE in BAD_RELEASES:
        raise Unhealthy(500, "checkout handler error after deploy",
                        "500 on /checkout: TypeError: unsupported operand type(s) for *: 'NoneType' and "
                        f"'Decimal' (traceback in checkout handler); errors started after release {RELEASE}")


def _check_tmp() -> None:
    try:
        with open(os.path.join(TMP_DIR, f"upload-{uuid.uuid4().hex[:4]}.part"), "wb") as f:
            f.write(b"x" * 4096)
            f.flush()
            os.fsync(f.fileno())
            name = f.name
        os.remove(name)
    except OSError as e:
        if e.errno == 28:
            raise Unhealthy(503, "OSError 28 No space left on device",
                            f"OSError: [Errno 28] No space left on device: '{TMP_DIR}/upload-81f2.part'; "
                            "upload failed: tmp full") from None
        raise


def _check_redis() -> None:
    dns = fast_resolve(host_of(CFG["REDIS_URL"]))
    try:
        if dns:
            raise redis.exceptions.ConnectionError(dns)
        r.ping()
    except redis.exceptions.RedisError as e:
        raise Unhealthy(503, f"redis unavailable: {type(e).__name__}",
                        f"cache: redis unavailable: ECONNREFUSED 6379 ({type(e).__name__}: {e})") from None


def _db() -> psycopg.Connection:
    dns = fast_resolve(host_of(CFG["DB_DSN"]))
    if dns:
        raise psycopg.OperationalError(f"could not connect to server: Connection refused ({dns})")
    return psycopg.connect(CFG["DB_DSN"], connect_timeout=1, application_name="shop-api", autocommit=True)


def _db_error(e: Exception) -> Unhealthy:
    msg = str(e).strip().splitlines()[0][:150]
    if "lock timeout" in msg:
        return Unhealthy(503, "checkout timeouts (lock wait)",
                         f"canceling statement due to lock timeout: checkout timeouts on orders ({msg})")
    return Unhealthy(503, f"database error: {msg}", f"sqlalchemy.exc.OperationalError: {msg}")


def _check_db() -> None:
    try:
        with _db() as c:
            c.execute("SET lock_timeout = '500ms'")
            c.execute("SELECT 1 FROM orders LIMIT 1")
    except psycopg.Error as e:
        raise _db_error(e) from None


def _latency() -> None:
    f = flags()
    if f.get("latency") == "on":  # F10: slow but succeeding
        time.sleep(float(f.get("latency_ms", 3100)) / 1000)


def _all_checks() -> None:
    _check_release()
    _check_tmp()
    _check_redis()
    _check_db()


def _fail(e: Unhealthy) -> JSONResponse:
    log.error(e.log_line)
    return JSONResponse({"detail": e.detail}, status_code=e.status)


@app.get("/health")
def health():
    _latency()
    try:
        _all_checks()
    except Unhealthy as e:
        return _fail(e)
    return {"ok": True, "release": RELEASE}


@app.post("/checkout")
def checkout(sku: str = "widget"):
    _latency()
    try:
        _all_checks()
        with _db() as c:
            c.execute("SET lock_timeout = '500ms'")
            order_id = c.execute("INSERT INTO orders (sku) VALUES (%s) RETURNING id", (sku,)).fetchone()[0]
        r.rpush(QUEUE, json.dumps({"id": f"job:{uuid.uuid4()}", "order_id": order_id, "sku": sku}))
    except Unhealthy as e:
        return _fail(e)
    except psycopg.Error as e:
        return _fail(_db_error(e))
    return {"order_id": order_id, "release": RELEASE}


@app.get("/search")
def search(q: str = ""):
    return JSONResponse({"results": []}, status_code=404)


@app.get("/healthz")
def healthz():
    return {"ok": True}
