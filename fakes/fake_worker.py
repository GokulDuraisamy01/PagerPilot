"""Minimal worker implementing the heartbeat part of the shop contract (reference for Gokul's real worker).

Every 5 s: SET worker:heartbeat <unix seconds>. Consumes queue:orders with BLPOP. Logs errors when redis is down.
Run: python -m fakes.fake_worker
"""
from __future__ import annotations

import logging
import os
import time

import redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("shop.worker")


def main() -> None:
    r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_timeout=6, socket_connect_timeout=2)
    while True:
        try:
            r.set("worker:heartbeat", str(time.time()))
            job = r.blpop(["queue:orders"], timeout=5)
            if job:
                log.info("processed %s", job[1][:80])
        except redis.exceptions.ConnectionError as e:
            log.error("redis.exceptions.ConnectionError: %s", e)
            time.sleep(2)


if __name__ == "__main__":
    main()
