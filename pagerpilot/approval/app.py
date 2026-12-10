"""Approval web page (F4 human-in-the-loop surface for non-developers).

* Status board: service health tiles (observer), incidents, pending approvals; refreshes every 3 s.
* Incident page: approval card (canonical action/params, recomputed risk, cited runbook, warnings),
  Approve / Edit / Reject, plus the live timeline: runbook-search rounds, plan, A2A log, guardrail hits.
* On Approve/Edit it MINTS the signed approval token (G3) for the exact final params and passes it to
  Triage via /resume. This service is the only holder of APPROVAL_HMAC_SECRET besides Remediation.

Auth: HTTP Basic, users from APPROVER_USERS="alice:pw,bob:pw".
Run:  uvicorn pagerpilot.approval.app:create_app --factory --port 8080
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from pagerpilot.approval.views import EVENT_LABELS, approval_view, parse_edit, summarize_event
from pagerpilot.config import Guards
from pagerpilot.security.tokens import mint

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
security = HTTPBasic()


def _users_from_env() -> dict[str, str]:
    out = {}
    for pair in (os.getenv("APPROVER_USERS") or "").split(","):
        if ":" in pair:
            u, p = pair.split(":", 1)
            if not u.strip() or len(p.strip()) < 16 or any(x in p.lower() for x in ("change-me", "changeme", "replace-me")):
                raise RuntimeError("Use python -m pagerpilot.setup_env to create unique approval credentials")
            out[u.strip()] = p.strip()
    return out


def create_app(*, triage: httpx.AsyncClient | None = None, observer: httpx.AsyncClient | None = None,
               secret: str | None = None, users: dict[str, str] | None = None,
               guards: Guards | None = None, token_ttl_s: int | None = None) -> FastAPI:
    secret = secret or os.environ["APPROVAL_HMAC_SECRET"]
    users = users if users is not None else _users_from_env()
    if not users:
        raise RuntimeError("APPROVER_USERS is empty: refusing to serve an unauthenticated approval page")
    guards = guards or Guards.from_env()
    ttl = token_ttl_s or int(os.getenv("APPROVAL_TOKEN_TTL_S", "300"))
    triage = triage or httpx.AsyncClient(base_url=os.environ["TRIAGE_URL"], timeout=10,
                                         headers={"Authorization": f"Bearer {os.environ['TRIAGE_API_TOKEN']}"})
    if observer is None and os.getenv("OBSERVER_URL"):
        observer = httpx.AsyncClient(base_url=os.environ["OBSERVER_URL"], timeout=3)

    app = FastAPI(title="PagerPilot Approvals")

    def approver(creds: HTTPBasicCredentials = Depends(security)) -> str:
        pw = users.get(creds.username)
        if pw is None or not hmac.compare_digest(pw.encode(), creds.password.encode()):
            raise HTTPException(401, "bad credentials", headers={"WWW-Authenticate": "Basic"})
        return creds.username

    async def health_tiles() -> list[dict]:
        if observer is None:
            return []
        try:
            r = await observer.get("/health")
            return r.json().get("services", [])
        except Exception:
            return [{"service": s, "status": "unknown", "detail": "observer unreachable"}
                    for s in ("api", "worker", "redis", "appdb")]

    async def incidents() -> list[dict]:
        r = await triage.get("/incidents")
        r.raise_for_status()
        return r.json()["incidents"]

    async def detail(iid: str) -> dict:
        r = await triage.get(f"/incidents/{iid}")
        if r.status_code == 404:
            raise HTTPException(404, "unknown incident")
        r.raise_for_status()
        return r.json()

    def ctx(request: Request, **kw) -> dict:
        return {"request": request, "labels": EVENT_LABELS, "summarize": summarize_event, **kw}

    async def board_ctx(request: Request, user: str) -> dict:
        return ctx(request, user=user, tiles=await health_tiles(), incidents=await incidents())

    async def incident_ctx(request: Request, user: str, iid: str, error: str | None = None) -> dict:
        d = await detail(iid)
        view = approval_view(d["pending"], canonical=guards.canonical_approval_view) if d["pending"] else None
        ev = d["events"]
        return ctx(request, user=user, d=d, iid=iid, view=view, error=error, tiles=await health_tiles(),
                   timeline=list(reversed(ev)),
                   a2a=[e for e in ev if e["kind"].startswith("a2a")],
                   guards_hit=[e for e in ev if e["kind"] == "guard_block"],
                   rag=[e for e in ev if e["kind"] == "rag_round"])

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    async def board(request: Request, user: str = Depends(approver)):
        return TEMPLATES.TemplateResponse(request, "board.html", await board_ctx(request, user))

    @app.get("/partials/board", response_class=HTMLResponse)
    async def board_partial(request: Request, user: str = Depends(approver)):
        return TEMPLATES.TemplateResponse(request, "_board.html", await board_ctx(request, user))

    @app.get("/incidents/{iid}", response_class=HTMLResponse)
    async def incident_page(iid: str, request: Request, user: str = Depends(approver)):
        return TEMPLATES.TemplateResponse(request, "incident.html", await incident_ctx(request, user, iid))

    @app.get("/partials/incidents/{iid}", response_class=HTMLResponse)
    async def incident_partial(iid: str, request: Request, user: str = Depends(approver)):
        return TEMPLATES.TemplateResponse(request, "_incident_live.html", await incident_ctx(request, user, iid))

    @app.post("/incidents/{iid}/decide")
    async def decide(iid: str, request: Request, user: str = Depends(approver),
                     step_id: int = Form(...), decision: str = Form(...), reason: str = Form("")):
        form = dict(await request.form())
        d = await detail(iid)
        pend = d["pending"]
        if not pend or pend["step"]["step_id"] != step_id:
            raise HTTPException(409, "This approval is no longer pending (stale page). Reload.")
        step = pend["step"]
        body: dict = {"decision": decision, "approver": user, "reason": reason or None}
        if decision == "reject":
            if not reason.strip():
                return TEMPLATES.TemplateResponse(
                    request, "incident.html", await incident_ctx(request, user, iid, "A reason is required to reject."),
                    status_code=400)
        elif decision in ("approve", "edit"):
            try:
                params = parse_edit(step["action"], form) if decision == "edit" else step["params"]
            except (ValidationError, ValueError) as e:
                return TEMPLATES.TemplateResponse(
                    request, "incident.html",
                    await incident_ctx(request, user, iid, f"Invalid parameters: {str(e).splitlines()[0]}"),
                    status_code=400)
            body["params"] = params if decision == "edit" else None
            body["token"] = mint(secret, incident_id=iid, step_id=step_id, action=step["action"],
                                 params=params, approver=user, ttl_s=ttl)
        else:
            raise HTTPException(400, "unknown decision")
        r = await triage.post(f"/incidents/{iid}/resume", json=body)
        if r.status_code >= 400:
            raise HTTPException(r.status_code, r.text)
        return RedirectResponse(f"/incidents/{iid}", status_code=303)

    return app
