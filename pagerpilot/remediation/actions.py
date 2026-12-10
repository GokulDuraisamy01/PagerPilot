"""The only code in PagerPilot that changes the shop (G2). One method per catalog action.

Every action uses its own least-privilege path (G8):
  Docker      socket proxy that allows GET /containers/json and POST start|stop|restart only
  Postgres    role ops_remediator: pg_signal_backend + pg_read_all_stats, no table access
  Redis       ACL user remediator: LRANGE/LREM/RPUSH on queue:* only
  Files       /config (runtime configs, written only from /golden or with "off" flags), /shop-tmp
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import httpx

from pagerpilot.contracts import ActionRequest, ActionType, Signal

KNOWN_GOOD_RELEASES = ("v1.4.2", "v1.4.1")
PROTECTED_DB_APPS = ("shop-api", "shop-worker")  # the shop's own sessions are never a target
SCALE_SPARES = ("worker-2", "worker-3")

MOVE_JOB_LUA = """
            for i=1,2 do
                for _,raw in ipairs(redis.call('LRANGE', KEYS[i], 0, -1)) do
                    local ok,job = pcall(cjson.decode, raw)
                    if ok and type(job)=='table' and job.id==ARGV[1] then
                        -- Publish first: a wrong-type/full destination must not lose the source job.
                        redis.call('RPUSH', KEYS[3], raw)
                        if redis.call('LREM', KEYS[i], 1, raw)>0 then
                            return KEYS[i]
                        end
                    end
                end
            end
            return false
        """



class ActionRefused(Exception):
    """Policy said no. Nothing was changed. Maps to REJECTED."""


class PreconditionFailed(Exception):
    """The target isn't there (no container, no matching job or session). Maps to INPUT_REQUIRED."""


@dataclass(frozen=True)
class Outcome:
    reason: str
    observations: tuple[Signal, ...] = ()


@dataclass(frozen=True)
class ActionSettings:
    docker_url: str
    project: str
    redis_url: str
    db_dsn: str
    config_dir: Path
    golden_dir: Path
    tmp_dir: Path
    observer_url: str = "http://observer:9200"

    @classmethod
    def from_env(cls) -> "ActionSettings":
        return cls(docker_url=os.environ["DOCKER_URL"], project=os.getenv("COMPOSE_PROJECT", "pagerpilot"),
                   redis_url=os.environ["REMEDIATOR_REDIS_URL"], db_dsn=os.environ["REMEDIATOR_DB_DSN"],
                   config_dir=Path(os.getenv("CONFIG_DIR", "/config")),
                   golden_dir=Path(os.getenv("GOLDEN_DIR", "/golden")),
                   tmp_dir=Path(os.getenv("SHOP_TMP", "/shop-tmp")),
                   observer_url=os.getenv("OBSERVER_URL", "http://observer:9200"))


class ShopActions:
    def __init__(self, s: ActionSettings, transport: httpx.BaseTransport | None = None):
        self.s = s
        self.docker = httpx.Client(base_url=s.docker_url, timeout=40, transport=transport)

    def run(self, req: ActionRequest) -> Outcome:
        step = req.step
        return getattr(self, step.action.value)(**step.params)

    # ------------------------------------------------------------------ docker
    def _container(self, service: str) -> dict:
        labels = [f"com.docker.compose.project={self.s.project}", f"com.docker.compose.service={service}"]
        r = self.docker.get("/containers/json", params={"all": "1", "filters": json.dumps({"label": labels})})
        r.raise_for_status()
        found = r.json()
        if not found:
            raise PreconditionFailed(f"no container for service {service}")
        return found[0]

    def _docker_post(self, service: str, verb: str) -> dict:
        c = self._container(service)
        r = self.docker.post(f"/containers/{c['Id']}/{verb}", params={"t": "10"} if verb != "start" else None)
        if r.status_code not in (204, 304):
            r.raise_for_status()
        return self._container(service)

    @staticmethod
    def _state(service: str, c: dict) -> Signal:
        return Signal(source="container_state", service=service,
                      summary=f"{service}: {c.get('State')} ({c.get('Status')})"[:300],
                      raw_ref=f"docker:{c['Id'][:12]}")

    def restart_service(self, service: str) -> Outcome:
        c = self._docker_post(service, "restart")
        return Outcome(f"restarted {service}", (self._state(service, c),))

    def rollback_release(self, to_tag: str, service: str = "api") -> Outcome:
        if to_tag not in KNOWN_GOOD_RELEASES:
            raise ActionRefused(f"policy_unknown_release: {to_tag} is not in {list(KNOWN_GOOD_RELEASES)}")
        (self.s.config_dir / "api_release").write_text(f"{to_tag}\n", encoding="utf-8")
        c = self._docker_post("api", "restart")
        return Outcome(f"api rolled back to {to_tag} and restarted", (self._state("api", c),))

    def scale_worker(self, replicas: int) -> Outcome:
        for i, spare in enumerate(SCALE_SPARES, start=2):
            self._docker_post(spare, "start" if i <= replicas else "stop")
        return Outcome(f"worker replicas set to {replicas}")

    def observe(self, check: str, service: str) -> Outcome:
        """Read-only. Returns what `check` asks for (R8), never free text from the shop unfiltered."""
        if check == "health":
            r = httpx.get(f"{self.s.observer_url}/health", timeout=5)
            r.raise_for_status()
            entry = next((x for x in r.json()["services"] if x["service"] == service), None)
            if entry is None:
                raise PreconditionFailed(f"observer reports nothing for {service}")
            sig = Signal(source="health", service=service, summary=f"{service}: {entry['status']}: {entry['detail']}"[:300],
                         raw_ref="observer:/health")
            return Outcome(f"observed {service} health", (sig,))
        if check == "conn_count" and service == "appdb":
            return Outcome("observed appdb connections", (self._conn_count(),))
        if check == "queue_depth" and service in ("redis", "worker"):
            return Outcome("observed queue depth", (self._queue_depth(service),))
        c = self._container(service)
        return Outcome(f"observed {service} container", (self._state(service, c),))

    def _conn_count(self) -> Signal:
        import psycopg
        from pagerpilot.observer.probes import APPDB_BY_APP_SQL, _app  # same view and sanitizer as the observer
        with psycopg.connect(self.s.db_dsn, connect_timeout=3, autocommit=True,
                             application_name="pagerpilot-remediation") as c:
            total, max_conn = c.execute("SELECT count(*), current_setting('max_connections')::int "
                                        "FROM pg_stat_activity WHERE backend_type = 'client backend'").fetchone()
            by_app = c.execute(APPDB_BY_APP_SQL).fetchall()
        apps = ", ".join(f"{_app(n)}={k}" for n, k in by_app) or "none"
        return Signal(source="metrics", service="appdb", summary=f"appdb: {total}/{max_conn} connections; "
                      f"by application_name: {apps}"[:300], raw_ref="pg_stat_activity")

    def _queue_depth(self, service: str) -> Signal:
        import redis
        r = redis.Redis.from_url(self.s.redis_url, socket_timeout=3, socket_connect_timeout=2)
        depth = {k: r.llen(k) for k in ("queue:orders", "queue:processing", "queue:dead")}
        return Signal(source="metrics", service=service,
                      summary="queue depth: " + ", ".join(f"{k}={v}" for k, v in depth.items()), raw_ref="redis:llen")

    # ------------------------------------------------------------------ files
    def restore_config(self, service: str) -> Outcome:
        name = f"{service}.json"
        shutil.copyfile(self.s.golden_dir / name, self.s.config_dir / name)
        return Outcome(f"{name} restored from the golden copy (takes effect on restart)")

    def set_chaos_flag(self, flag: str, value: str = "off") -> Outcome:
        path = self.s.config_dir / "flags.json"
        flags = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**flags, flag: "off"}), encoding="utf-8")  # contract allows only "off"
        return Outcome(f"chaos flag {flag} turned off")

    def clear_tmp(self, service: str = "api") -> Outcome:
        removed = 0
        for f in self.s.tmp_dir.iterdir():
            if f.is_file() and not f.is_symlink():
                f.unlink()
                removed += 1
        return Outcome(f"removed {removed} files from the api temp folder")

    # ------------------------------------------------------------------ postgres
    def terminate_backends(self, app_name: str | None = None, pid: int | None = None) -> Outcome:
        import psycopg
        where, arg = ("a.application_name = %s", app_name) if app_name else ("a.pid = %s", pid)
        sql = f"""SELECT pg_terminate_backend(a.pid) FROM pg_stat_activity a
                  JOIN pg_roles r ON r.rolname = a.usename
                  WHERE {where} AND a.datname = 'shop' AND NOT r.rolsuper
                    AND a.pid <> pg_backend_pid() AND a.application_name <> ALL(%s)"""
        with psycopg.connect(self.s.db_dsn, connect_timeout=3, autocommit=True,
                             application_name="pagerpilot-remediation") as c:
            ended = sum(1 for (ok,) in c.execute(sql, (arg, list(PROTECTED_DB_APPS))).fetchall() if ok)
        if ended == 0:
            raise PreconditionFailed(f"no non-superuser shop session matches {app_name or pid}")
        return Outcome(f"ended {ended} database sessions ({app_name or f'pid {pid}'})")

    # ------------------------------------------------------------------ redis
    def move_to_dead_letter(self, job_id: str) -> Outcome:
        import redis
        r = redis.Redis.from_url(self.s.redis_url, socket_timeout=3, socket_connect_timeout=2)
        source = r.eval(MOVE_JOB_LUA, 3, "queue:processing", "queue:orders", "queue:dead", job_id)
        if source:
            source = source.decode() if isinstance(source, bytes) else source
            return Outcome(f"moved {job_id} from {source} to queue:dead")
        raise PreconditionFailed(f"job {job_id} not found in queue:orders or queue:processing")


ACTION_NAMES = {a.value for a in ActionType}
assert ACTION_NAMES <= {m for m in dir(ShopActions) if not m.startswith("_")}, "catalog action without code"
