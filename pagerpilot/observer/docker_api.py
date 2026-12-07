"""Read-only Docker Engine API client used by the observer.

It talks to a docker-socket-proxy configured GET-only (CONTAINERS=1, POST=0), so even a fully
compromised observer cannot start, stop, exec into or delete anything (G8).
"""
from __future__ import annotations

import json
import struct
import time
from typing import Any

import httpx

SERVICE_LABEL = "com.docker.compose.service"
PROJECT_LABEL = "com.docker.compose.project"


def demux_logs(raw: bytes) -> str:
    """Docker multiplexes stdout/stderr for non-TTY containers: 8-byte header [stream,0,0,0,len(4, BE)].
    TTY containers return plain text. Handle both."""
    if len(raw) >= 8 and raw[0] in (0, 1, 2) and raw[1:4] == b"\x00\x00\x00":
        out, i = [], 0
        while i + 8 <= len(raw):
            size = struct.unpack(">I", raw[i + 4:i + 8])[0]
            out.append(raw[i + 8:i + 8 + size])
            i += 8 + size
        return b"".join(out).decode("utf-8", "replace")
    return raw.decode("utf-8", "replace")


class DockerReader:
    def __init__(self, base_url: str, project: str | None = None, timeout_s: float = 5.0,
                 transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport)
        self.project = project

    def _list(self) -> list[dict]:
        labels = [SERVICE_LABEL]
        if self.project:
            labels.append(f"{PROJECT_LABEL}={self.project}")
        r = self.http.get("/containers/json", params={"all": "1", "filters": json.dumps({"label": labels})})
        r.raise_for_status()
        return r.json()

    def container_ids(self) -> dict[str, str]:
        """compose service name -> container id (first replica)."""
        out: dict[str, str] = {}
        for c in self._list():
            svc = c.get("Labels", {}).get(SERVICE_LABEL)
            if svc and svc not in out:
                out[svc] = c["Id"]
        return out

    def containers(self, services: list[str]) -> list[dict[str, Any]]:
        ids = self.container_ids()
        result = []
        for svc in services:
            cid = ids.get(svc)
            if not cid:
                result.append({"service": svc, "state": "missing", "restarts": 0, "exit_code": None, "image_tag": None})
                continue
            r = self.http.get(f"/containers/{cid}/json")
            r.raise_for_status()
            j = r.json()
            st = j.get("State", {})
            image = j.get("Config", {}).get("Image", "")
            tag = image.rsplit(":", 1)[1] if ":" in image.rsplit("/", 1)[-1] else None
            state = st.get("Status", "unknown")
            result.append({"service": svc, "state": state, "restarts": int(j.get("RestartCount", 0) or 0),
                           "exit_code": st.get("ExitCode") if state != "running" else None, "image_tag": tag})
        return result

    def logs(self, service: str, since_s: int = 120, limit: int = 200) -> list[str]:
        cid = self.container_ids().get(service)
        if not cid:
            return []
        r = self.http.get(f"/containers/{cid}/logs", params={
            "stdout": "1", "stderr": "1", "timestamps": "1", "since": str(int(time.time()) - int(since_s)),
            "tail": str(int(limit))})
        r.raise_for_status()
        return [ln for ln in demux_logs(r.content).splitlines() if ln.strip()][-limit:]
