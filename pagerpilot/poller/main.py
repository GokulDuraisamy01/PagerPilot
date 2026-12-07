"""Poller: watches the observer's /health and opens incidents on the Triage service.

Rule: when any service is RED (the observer already requires 2 consecutive failed checks), POST
/alerts to Triage. Alert again only on a new green->red transition or every REALERT_S while still
red (Triage joins repeat alerts to the open incident, and opens a new one if the last incident
ended but the service is still red).

Run: python -m pagerpilot.poller.main
"""
from __future__ import annotations

import logging
import os
import time
from typing import Callable

import httpx

log = logging.getLogger("pagerpilot.poller")


class Poller:
    def __init__(self, observer: httpx.Client, triage: httpx.Client, *, realert_s: float = 120.0,
                 clock: Callable[[], float] = time.monotonic):
        self.observer, self.triage = observer, triage
        self.realert_s = realert_s
        self.clock = clock
        self.prev_red: set[str] = set()
        self.last_alert = float("-inf")
        self.alerts_sent = 0

    def tick(self) -> dict | None:
        """One poll. Returns the alert body if one was sent."""
        services = self.observer.get("/health").json()["services"]
        red = {s["service"]: s.get("detail", "") for s in services if s["status"] == "red"}
        now = self.clock()
        new_red = set(red) - self.prev_red
        due = red and (new_red or now - self.last_alert >= self.realert_s)
        self.prev_red = set(red)
        if not due:
            return None
        body = {"title": "; ".join(f"{s} red: {d}" for s, d in sorted(red.items()))[:200],
                "red_services": sorted(red), "source": "poller"}
        r = self.triage.post("/alerts", json=body)
        r.raise_for_status()
        self.last_alert = now
        self.alerts_sent += 1
        log.info("alert sent: %s -> %s", body["title"], r.json())
        return body


def main() -> None:  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    poll_s = float(os.getenv("POLL_S", 5))
    p = Poller(httpx.Client(base_url=os.getenv("OBSERVER_URL", "http://observer:9200"), timeout=10),
               httpx.Client(base_url=os.getenv("TRIAGE_URL", "http://triage:9300"), timeout=10,
                            headers={"Authorization": f"Bearer {os.environ['POLLER_TOKEN']}"}),
               realert_s=float(os.getenv("REALERT_S", 120)))
    while True:
        try:
            p.tick()
        except Exception as e:
            log.warning("poll failed: %s", e)
        time.sleep(poll_s)


if __name__ == "__main__":  # pragma: no cover
    main()
