"""How each live fault is injected into the Docker stack. Symptoms and correct fixes come from
pagerpilot/sim.py (shared with the offline evaluation), so the two can't drift apart."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "shop" / "config" / "golden"
RUNTIME = ROOT / "runtime" / "config"
PROJECT = os.getenv("COMPOSE_PROJECT_NAME", "pagerpilot")
SHOP_NET = f"{PROJECT}_shop"
CHAOS_LABEL = f"pagerpilot.chaos.project={PROJECT}"

# Variant values. F05/F07/F10 reuse the simulator's lists so live and offline scenarios match.
from pagerpilot.sim import JOBS, LAT, ROGUE  # noqa: E402

REDIS_TYPOS = ["redis-typo:6379", "rediss:6379", "redis-cache:6379"]
DB_PASSWORDS = ["rotated-2026-12", "shoppw-new", "Sh0pPW!"]
LOCK_APPS = ["nightly_etl", "orders_backfill", "adhoc_migration"]


def sh(*cmd: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run a command; its output goes to stderr so stdout stays one JSON object."""
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300,
                       env={**os.environ, **(env or {})})
    if p.stdout:
        print(p.stdout, end="", file=__import__("sys").stderr)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])}... failed: {p.stderr.strip()[-300:]}")
    return p


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return sh("docker", "compose", *args, check=check)


def read_runtime(name: str) -> dict:
    return json.loads((RUNTIME / name).read_text(encoding="utf-8"))


def write_runtime(name: str, data: dict | str) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    (RUNTIME / name).write_text(text, encoding="utf-8")


def set_flags(**kv) -> None:
    write_runtime("flags.json", {**read_runtime("flags.json"), **kv})


def helper(name: str, script: str, password: str | None = None) -> None:
    """A throwaway chaos client on the shop network (removed by reset)."""
    auth = ["--env", "PGPASSWORD"] if password else []
    sh("docker", "run", "-d", "--rm", "--name", f"{PROJECT}-chaos-{name}", "--label", CHAOS_LABEL,
       "--network", SHOP_NET, *auth, "postgres:17-alpine", "sh", "-c", script,
       env={"PGPASSWORD":password} if password else None)


# --------------------------------------------------------------------------- faults
def f01(v: int) -> None:
    compose("kill" if v == 1 else "stop", "redis")


def f02(v: int) -> None:
    compose("kill" if v == 1 else "stop", "appdb")


def f03(v: int) -> None:
    write_runtime("worker.json", {**read_runtime("worker.json"), "REDIS_URL": f"redis://{REDIS_TYPOS[v]}/0"})
    compose("restart", "worker")


def f04(v: int) -> None:
    write_runtime("api_release", "v1.4.3-bug\n")
    compose("restart", "api")


def f05(v: int) -> None:
    helper("f05", f"for i in $(seq 1 100); do PGAPPNAME={ROGUE[v]} PGPASSWORD=reportpw "
                  "psql -h appdb -U report -d shop -qtc 'select pg_sleep(3600)' >/dev/null 2>&1 & "
                  "sleep 0.05; done; wait")


def f06(v: int) -> None:
    from pagerpilot.setup_env import read_values
    password = os.getenv("PG_SHOP_PW") or read_values(ROOT / ".env")["PG_SHOP_PW"]
    helper("f06", f"PGAPPNAME={LOCK_APPS[v]} psql -h appdb -U shop -d shop -c "
                  "'BEGIN; LOCK TABLE orders IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(3600);'", password)


def f07(v: int) -> None:
    job = json.dumps({"id": JOBS[v], "order_id": 0})  # no "sku": KeyError in the worker
    compose("exec", "-T", "redis", "redis-cli", "RPUSH", "queue:orders", job)


def f08(v: int) -> None:
    compose("exec", "-T", "api", "sh", "-c",
            "dd if=/dev/zero of=/tmp/shop/upload-blob.part bs=1M count=64 2>/dev/null; true")


def f09(v: int) -> None:
    set_flags(leak="on")


def f10(v: int) -> None:
    set_flags(latency="on", latency_ms=LAT[v])


def f11(v: int) -> None:
    set_flags(worker_stale_after_redis_loss="on")
    compose("stop", "redis")


def f12(v: int) -> None:
    cfg = read_runtime("api.json")
    write_runtime("api.json", {**cfg, "DB_DSN": cfg["DB_DSN"].replace("shoppw", DB_PASSWORDS[v], 1)})
    compose("restart", "api")


INJECT: dict[str, Callable[[int], None]] = {
    "F01": f01, "F02": f02, "F03": f03, "F04": f04, "F05": f05, "F06": f06,
    "F07": f07, "F08": f08, "F09": f09, "F10": f10, "F11": f11, "F12": f12,
}

# F06's fix in sim.py targets a pid, which only exists after injection; live we lock under a known
# application_name instead (see docs/REQUESTS.md).
LIVE_CORRECT_ACTIONS = {"F06": [["terminate_backends", {"app_name": a}] for a in LOCK_APPS]}
