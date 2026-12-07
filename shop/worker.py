"""The shop worker. Heartbeat + reliable queue (docs/OBSERVER_API.md §2).

Jobs move queue:orders -> queue:processing before they run and are removed only after success,
so a poison job (F07) crashes the worker again on every restart until it is dead-lettered.
"""
from __future__ import annotations

import json
import logging
import sys
import time

import psycopg
import redis

from common import HEARTBEAT_KEY, PROCESSING, QUEUE, fast_resolve, flags, host_of, read_json

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s worker %(message)s")
log = logging.getLogger("worker")


def connect(cfg: dict) -> redis.Redis:
    url = cfg["REDIS_URL"]
    host = host_of(url)
    if err := fast_resolve(host, timeout_s=3):
        log.error("worker exits on start: redis URL invalid: %s (invalid REDIS_URL '%s')", err,
                  url.split("//", 1)[-1].rsplit("/", 1)[0])
        sys.exit(1)
    return redis.Redis.from_url(url, socket_timeout=6, socket_connect_timeout=2)


def process(raw: bytes, db: psycopg.Connection) -> None:
    job = json.loads(raw)
    try:
        sku = job["sku"]
    except KeyError:
        log.error("worker crashed on job %s: KeyError 'sku' in job payload", job.get("id"))
        raise
    db.execute("UPDATE orders SET status='processed' WHERE id=%s", (job["order_id"],))
    log.info("processed %s sku=%s", job.get("id"), sku)


def stuck_forever() -> None:
    """F11 cascade: a known bug where the worker keeps a dead connection after a redis outage."""
    while True:
        log.warning("worker holding stale redis connection; no jobs consumed")
        log.warning("queue depth high: backlog growing after redis recovery")
        time.sleep(10)


def main() -> None:
    cfg = read_json("worker.json")
    r = connect(cfg)
    db = psycopg.connect(cfg["DB_DSN"], connect_timeout=3, autocommit=True, application_name="shop-worker")
    log.info("worker started")
    while True:
        try:
            r.set(HEARTBEAT_KEY, str(time.time()))
            # jobs left in processing by a crash are retried first
            raw = r.lindex(PROCESSING, 0) or r.blmove(QUEUE, PROCESSING, timeout=2, src="LEFT", dest="RIGHT")
            if raw:
                process(raw, db)
                r.lrem(PROCESSING, 1, raw)
        except redis.exceptions.ConnectionError as e:
            log.error("redis.exceptions.ConnectionError: %s (ECONNREFUSED)", e)
            if flags().get("worker_stale_after_redis_loss") == "on":
                stuck_forever()
            time.sleep(2)


if __name__ == "__main__":
    main()
