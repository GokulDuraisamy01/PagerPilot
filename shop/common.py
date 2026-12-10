"""Shared by the shop api and worker.

Runtime state lives in files under /config (mounted from runtime/config on the host):
  api.json / worker.json   {"REDIS_URL", "DB_DSN"}; read once at startup, like a real service (F03, F12)
  flags.json               chaos flags; read on every request so turning a flag off works live (F09-F11)
  api_release              the api release that is "deployed" (F04 rollback writes it)
"""
from __future__ import annotations

import json
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.parse import urlparse, urlsplit, urlunsplit, quote

CONFIG_DIR = os.getenv("CONFIG_DIR", "/config")
HEARTBEAT_KEY = "worker:heartbeat"
QUEUE = "queue:orders"
PROCESSING = "queue:processing"
BAD_RELEASES = {"v1.4.3-bug"}

_DNS = ThreadPoolExecutor(max_workers=4)


def read_json(name: str) -> dict:
    with open(os.path.join(CONFIG_DIR, name), encoding="utf-8") as f:
        value = json.load(f)
    if value.get("REDIS_URL") and os.getenv("SHOP_REDIS_PASSWORD"):
        url = urlsplit(value["REDIS_URL"])
        if url.username is None:
            value["REDIS_URL"] = urlunsplit((url.scheme,
                f"default:{quote(os.environ['SHOP_REDIS_PASSWORD'], safe='')}@{url.netloc}",
                url.path, url.query, url.fragment))
    if value.get("DB_DSN") and os.getenv("SHOP_DB_PASSWORD"):
        url = urlsplit(value["DB_DSN"])
        if url.password == "shoppw":  # golden placeholder only; deliberately bad F12 passwords stay bad
            host = url.netloc.rsplit("@", 1)[-1]
            value["DB_DSN"] = urlunsplit((url.scheme,
                f"{url.username}:{quote(os.environ['SHOP_DB_PASSWORD'], safe='')}@{host}",
                url.path, url.query, url.fragment))
    return value


def read_text(name: str, default: str = "") -> str:
    try:
        with open(os.path.join(CONFIG_DIR, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def flags() -> dict:
    try:
        return read_json("flags.json")
    except (OSError, ValueError):
        return {}


# Adapted from pagerpilot/observer/probes.py (fast_resolve): on Docker Desktop a stopped container's
# name takes ~8 s to fail DNS, and connect timeouts don't cover DNS.
def fast_resolve(host: str, timeout_s: float = 1.0) -> str | None:
    fut = _DNS.submit(socket.getaddrinfo, host, None)
    try:
        fut.result(timeout=timeout_s)
        return None
    except FutureTimeout:
        return f"{host}: DNS lookup timed out"
    except socket.gaierror as e:
        return f"{host}: {e.strerror or 'Name or service not known'}"


def host_of(url: str) -> str:
    return urlparse(url).hostname or ""
