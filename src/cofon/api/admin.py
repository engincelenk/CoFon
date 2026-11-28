"""Kleine Admin-Oberfläche für den Betreiber: Kunden, Anrufe, Schalter. Keine Inhalte."""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from cofon.api.auth import SESSION_SECONDS, AdminUsers, Sessions, Throttle, verify_login
from cofon.api.context import AppContext, context
from cofon.config import Tenant
from cofon.models import LiveState
from cofon.worker import PROBLEM_TEXT, printer_problem

log = logging.getLogger("cofon.admin")
router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
COOKIE = "cofon_admin"


@dataclass
class Admin:
    users: AdminUsers
    sessions: Sessions
    throttle: Throttle
    audit: callable = lambda actor, action, detail: None
    secure_cookie: bool = True


def admin_of(request: Request) -> Admin:
    return request.app.state.admin


def session_of(request: Request, admin: Admin = Depends(admin_of)) -> dict:
    session = admin.sessions.read(request.cookies.get(COOKIE))
    if session is None or admin.users.get(session["u"]) is None:
        raise HTTPException(303, headers={"Location": "/admin/login"})
    return session


def _set_cookie(response, admin: Admin, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        path="/admin",
        httponly=True,
        secure=admin.secure_cookie,
        samesite="strict",
    )


def _page(request: Request, name: str, session: dict | None = None, status: int = 200, **data):
    response = templates.TemplateResponse(
        request, name, {"session": session, **data}, status_code=status
    )
    if session:
        admin = request.app.state.admin
        _set_cookie(response, admin, admin.sessions.issue(session["u"], session["c"]))
    return response


def _check_csrf(session: dict, token: str) -> None:
    if not secrets.compare_digest(token.encode(), session["c"].encode()):
        raise HTTPException(403, "Formular abgelaufen")


@router.get("/login")
def login_form(request: Request):
    return _page(request, "login.html", error="")


@router.post("/login")
def login(
    request: Request,
    username: str = Form(max_length=64),
    password: str = Form(max_length=200),
    code: str = Form(max_length=12),
    admin: Admin = Depends(admin_of),
):
    client = request.client.host if request.client else "?"
    keys = (f"user:{username}", f"ip:{client}")
    if any(admin.throttle.blocked(k) for k in keys):
        return _page(request, "login.html", status=429, error="Zu viele Versuche. Bitte warten.")
    if not verify_login(admin.users, username, password, code):
        for key in keys:
            admin.throttle.fail(key)
        log.warning("login_failed")
        return _page(request, "login.html", status=401, error="Anmeldung fehlgeschlagen.")
    for key in keys:
        admin.throttle.clear(key)
    admin.audit(f"admin:{username}", "login", "")
    response = RedirectResponse("/admin", status_code=303)
    _set_cookie(response, admin, admin.sessions.issue(username))
    return response


@router.post("/logout")
def logout(csrf: str = Form(), session: dict = Depends(session_of)):
    _check_csrf(session, csrf)
    response = RedirectResponse("/admin/login", status_code=303)
    response.delete_cookie(COOKIE, path="/admin")
    return response


def _overview(tenant: Tenant, store) -> dict:
    now = datetime.now(tenant.tz)
    live = store.live_state()
    month = store.usage(now.date().replace(day=1), now.date())
    today = store.usage(now.date(), now.date())
    light, notes = "green", []
    if tenant.printer:
        problem = printer_problem(tenant, store.printer_status(), now)
        if problem and tenant.is_open(now):
            light = "red"
            notes.append(PROBLEM_TEXT[problem])
    recent = [c for c in store.calls(50) if c["started_at"] > now - timedelta(days=1)]
    lost = sum(1 for c in recent if c["outcome"] in ("abandoned", "error"))
    if len(recent) >= 5 and lost / len(recent) > 0.4:
        light = "yellow" if light == "green" else light
        notes.append(f"Viele Abbrüche: {lost} von {len(recent)} in 24 h")
    if live.paused_until and live.paused_until > now:
        light = "yellow" if light == "green" else light
        notes.append(f"Annahme pausiert bis {live.paused_until.astimezone(tenant.tz):%H:%M}")
    if live.sold_out:
        notes.append(f"Ausverkauft: {len(live.sold_out)}")
    return {
        "id": tenant.id,
        "name": tenant.name,
        "light": light,
        "notes": notes,
        "calls_today": today["calls"],
        "minutes_month": round(int(month["seconds"]) / 60),
        "cost_month": float(month["cost_cents"]) / 100,
    }


@router.get("")
def overview(
    request: Request,
    session: dict = Depends(session_of),
    app: AppContext = Depends(context),
):
    tenants = [_overview(b.tenant, app.store(i)) for i, b in app.bundles.items()]
    return _page(request, "overview.html", session, tenants=tenants)


def _bundle(app: AppContext, tenant_id: str):
    bundle = app.bundles.get(tenant_id)
    if bundle is None:
        raise HTTPException(404)
    return bundle


@router.get("/tenant/{tenant_id}")
def tenant_page(
    request: Request,
    tenant_id: str,
    saved: bool = False,
    session: dict = Depends(session_of),
    app: AppContext = Depends(context),
):
    bundle = _bundle(app, tenant_id)
    tenant, store = bundle.tenant, app.store(tenant_id)
    now = datetime.now(tenant.tz)
    live = store.live_state()
    paused = live.paused_until if live.paused_until and live.paused_until > now else None
    calls = [
        {**c, "when": c["started_at"].astimezone(tenant.tz).strftime("%d.%m. %H:%M")}
        for c in store.calls(100)
    ]
    return _page(
        request,
        "tenant.html",
        session,
        tenant=tenant,
        menu=bundle.menu,
        live=live,
        paused=paused.astimezone(tenant.tz).strftime("%H:%M") if paused else "",
        calls=calls,
        saved=saved,
    )


@router.post("/tenant/{tenant_id}/switches")
def switches(
    tenant_id: str,
    csrf: str = Form(),
    sold_out: list[str] = Form(default=[]),
    wait_minutes: str = Form(default=""),
    pause: str = Form(default="keep"),
    session: dict = Depends(session_of),
    app: AppContext = Depends(context),
):
    _check_csrf(session, csrf)
    bundle = _bundle(app, tenant_id)
    tenant, store = bundle.tenant, app.store(tenant_id)
    now = datetime.now(tenant.tz)

    wait = None
    if wait_minutes.strip():
        if not wait_minutes.strip().isdigit() or not 0 <= int(wait_minutes) <= 240:
            raise HTTPException(422, "Wartezeit: 0 bis 240 Minuten")
        wait = int(wait_minutes)

    paused_until = store.live_state().paused_until
    if pause == "resume":
        paused_until = None
    elif pause in ("20", "60"):
        paused_until = now + timedelta(minutes=int(pause))
    elif pause == "today":
        paused_until = now.replace(hour=23, minute=59, second=0, microsecond=0)
    elif pause != "keep":
        raise HTTPException(422)

    valid = {item.id for item in bundle.menu.items}
    state = LiveState(set(sold_out) & valid, wait, paused_until)
    store.set_live_state(state, f"admin:{session['u']}")
    return RedirectResponse(f"/admin/tenant/{tenant_id}?saved=true", status_code=303)
