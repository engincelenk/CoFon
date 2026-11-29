"""Kleine Admin-Oberfläche für den Betreiber: Kunden, Anrufe, Schalter. Keine Inhalte."""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import Callable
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
from cofon.worker import PROBLEM_TEXT, VOICE_SILENT_AFTER, printer_problem

log = logging.getLogger("cofon.admin")
router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
COOKIE = "cofon_admin"
LIGHT_TEXT = {"green": "OK", "yellow": "Achtung", "red": "Störung"}


@dataclass
class Admin:
    users: AdminUsers
    sessions: Sessions
    throttle: Throttle
    audit: Callable[[str, str, str], None] = lambda actor, action, detail: None
    beats: Callable[[], dict] | None = None
    secure_cookie: bool = True


def admin_of(request: Request) -> Admin:
    return request.app.state.admin


def session_of(request: Request, admin: Admin = Depends(admin_of)) -> dict:
    session = admin.sessions.read(request.cookies.get(COOKIE))
    user = admin.users.get(session["u"]) if session else None
    if user is None or user.session_version != session["v"]:
        raise HTTPException(303, headers={"Location": "/admin/login"})
    return {**session, "role": user.role}


def owner_only(session: dict = Depends(session_of)) -> dict:
    if session["role"] != "owner":
        raise HTTPException(403, "Nur für die Rolle Inhaber")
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
        token = admin.sessions.issue(session["u"], session["v"], session["c"], session["s"])
        _set_cookie(response, admin, token)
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
    # Nicht allein nach Benutzername sperren, sonst können Fremde dich aussperren.
    keys = (f"user:{username}:{client}", f"ip:{client}")
    if any(admin.throttle.blocked(k) for k in keys):
        return _page(request, "login.html", status=429, error="Zu viele Versuche. Bitte warten.")
    if not verify_login(admin.users, username, password, code):
        for key in keys:
            admin.throttle.fail(key)
        log.warning("login_failed")
        admin.audit("admin:unbekannt", "login_failed", username[:32])
        return _page(request, "login.html", status=401, error="Anmeldung fehlgeschlagen.")
    for key in keys:
        admin.throttle.clear(key)
    admin.audit(f"admin:{username}", "login", "")
    response = RedirectResponse("/admin", status_code=303)
    version = admin.users.get(username).session_version
    _set_cookie(response, admin, admin.sessions.issue(username, version))
    return response


@router.post("/logout")
def logout(
    csrf: str = Form(),
    session: dict = Depends(session_of),
    admin: Admin = Depends(admin_of),
):
    _check_csrf(session, csrf)
    admin.users.end_sessions(session["u"])
    admin.audit(f"admin:{session['u']}", "logout", "")
    response = RedirectResponse("/admin/login", status_code=303)
    response.delete_cookie(COOKIE, path="/admin")
    return response


def _overview(tenant: Tenant, store, beats: dict | None) -> dict:
    now = datetime.now(tenant.tz)
    live = store.live_state()
    month = store.usage(now.date().replace(day=1), now.date())
    today = store.usage(now.date(), now.date())
    red, yellow, notes = False, False, []
    if tenant.printer and tenant.is_open(now):
        problem = printer_problem(tenant, store.printer_status(), now)
        if problem:
            red = True
            notes.append(PROBLEM_TEXT[problem])
    if beats is not None:
        for name, label in (("worker", "Hintergrunddienst"), (f"voice:{tenant.id}", "Telefon")):
            last = beats.get(name)
            if (name == "worker" or tenant.telephony) and (
                last is None or now - last > VOICE_SILENT_AFTER
            ):
                red = True
                notes.append(f"{label} meldet sich nicht")
    if waiting := store.undelivered():
        red = True
        notes.append(f"{waiting} Nachricht(en) nicht zugestellt")
    recent = [c for c in store.calls(50) if c["started_at"] > now - timedelta(days=1)]
    lost = sum(1 for c in recent if c["outcome"] in ("abandoned", "error"))
    if len(recent) >= 5 and lost / len(recent) > 0.4:
        yellow = True
        notes.append(f"Viele Abbrüche: {lost} von {len(recent)} in 24 h")
    if live.paused_until and live.paused_until > now:
        yellow = True
        notes.append(f"Annahme pausiert bis {live.paused_until.astimezone(tenant.tz):%H:%M}")
    if live.sold_out:
        notes.append(f"Ausverkauft: {len(live.sold_out)}")
    light = "red" if red else "yellow" if yellow else "green"
    return {
        "id": tenant.id,
        "name": tenant.name,
        "light": light,
        "light_text": LIGHT_TEXT[light],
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
    admin: Admin = Depends(admin_of),
):
    beats = admin.beats() if admin.beats else None
    tenants = [_overview(b.tenant, app.store(i), beats) for i, b in app.bundles.items()]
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


def _config_rows(tenant: Tenant) -> list[tuple[str, str]]:
    """Feste Feldliste; bei Geheimnissen nur Name und "gesetzt/fehlt", nie der Wert."""

    def env(name: str | None) -> str:
        if not name:
            return "nicht eingerichtet"
        return f"{name}: {'gesetzt' if os.environ.get(name) else 'FEHLT'}"

    n, o, r = tenant.notifications, tenant.orders, tenant.reservations
    days = {"mon": "Mo", "tue": "Di", "wed": "Mi", "thu": "Do", "fri": "Fr", "sat": "Sa"}
    hours = "; ".join(
        f"{days.get(d, 'So')} {', '.join(spans) or 'zu'}"
        for d, spans in tenant.opening_hours.items()
    )
    return [
        ("Branchenpaket", tenant.package),
        ("Abläufe", ", ".join(tenant.flows)),
        ("Öffnungszeiten", hours),
        ("Löschfrist", f"{tenant.retention_days} Tage"),
        ("Löschfrist Anliegen", f"{tenant.ticket_retention_days} Tage"),
        ("Wartezeit", f"{o.base_wait_minutes} Min. + {o.minutes_per_open_order} je Bestellung"),
        (
            "Große Bestellung ab",
            f"{o.large_order_items} Stück oder {o.large_order_total / 100:.0f} €",
        ),
        ("Plätze je Zeitfenster", str(r.max_guests_per_slot)),
        ("Gruppe ab", f"{r.group_threshold} Personen"),
        ("Drucker", env(tenant.printer.token_env) if tenant.printer else "keiner"),
        ("SMS an Betrieb", env(n.owner_sms_env)),
        ("E-Mail an Betrieb", env(n.owner_email_env)),
        ("Webhook", env(n.webhook_url_env)),
        ("SIP-Zugang", env(tenant.telephony.sip_user_env) if tenant.telephony else "keiner"),
    ]


@router.get("/tenant/{tenant_id}/config")
def config_page(
    request: Request,
    tenant_id: str,
    session: dict = Depends(owner_only),
    app: AppContext = Depends(context),
):
    tenant = _bundle(app, tenant_id).tenant
    return _page(request, "config.html", session, tenant=tenant, rows=_config_rows(tenant))


def _switch_expiry(tenant: Tenant, now: datetime) -> datetime:
    """Zum nächsten Ladenschluss, damit "ausverkauft" nicht ewig gilt."""
    for _, end in tenant.spans_on(now.date()):
        if now < end:
            last = tenant.spans_on(now.date())[-1][1]
            return last
    return (now + timedelta(days=1)).replace(hour=4, minute=0, second=0, microsecond=0)


@router.post("/tenant/{tenant_id}/switches")
def switches(
    tenant_id: str,
    csrf: str = Form(),
    sold_out: list[str] = Form(default=[]),
    wait_minutes: str = Form(default=""),
    pause: str = Form(default="keep"),
    permanent: str = Form(default=""),
    session: dict = Depends(session_of),
    app: AppContext = Depends(context),
):
    _check_csrf(session, csrf)
    bundle = _bundle(app, tenant_id)
    tenant, store = bundle.tenant, app.store(tenant_id)
    now = datetime.now(tenant.tz)

    wait = None
    value = wait_minutes.strip()
    if value:
        if not (value.isascii() and value.isdigit()) or int(value) > 240:
            raise HTTPException(422, "Wartezeit: 0 bis 240 Minuten")
        wait = int(value)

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
    sold = set(sold_out) & valid
    expires = None if permanent or not (sold or wait is not None) else _switch_expiry(tenant, now)
    store.set_live_state(LiveState(sold, wait, paused_until, expires), f"admin:{session['u']}")
    return RedirectResponse(f"/admin/tenant/{tenant_id}?saved=true", status_code=303)
