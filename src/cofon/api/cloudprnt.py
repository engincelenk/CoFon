"""Star CloudPRNT: Der Drucker fragt per HTTPS nach Aufträgen (Basic-Auth je Betrieb)."""

from __future__ import annotations

import logging
import os
import secrets
import uuid
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from cofon.api.context import AppContext, context

log = logging.getLogger("cofon.printer")
router = APIRouter()
_basic = HTTPBasic(auto_error=False)
MEDIA_TYPE = "text/plain"
MIN_TOKEN = 24


def printer_store(
    tenant_id: str,
    credentials: HTTPBasicCredentials | None = Depends(_basic),
    app: AppContext = Depends(context),
):
    bundle = app.bundles.get(tenant_id)
    token = (
        os.environ.get(bundle.tenant.printer.token_env)
        if bundle and (bundle.tenant.printer)
        else None
    )
    valid = (
        credentials is not None
        and token
        and len(token) >= MIN_TOKEN
        and secrets.compare_digest(credentials.username.encode(), tenant_id.encode())
        and secrets.compare_digest(credentials.password.encode(), token.encode())
    )
    if not valid:
        # Gleiche Antwort für unbekannten Betrieb und falsches Passwort.
        raise HTTPException(401, headers={"WWW-Authenticate": 'Basic realm="cofon"'})
    return app.store(tenant_id)


def _job_id(value: str | None) -> str:
    try:
        return str(uuid.UUID(value or ""))
    except ValueError as exc:
        raise HTTPException(404) from exc


def _online(status_code: str) -> bool:
    return status_code.startswith("2")


@router.post("/cloudprnt/{tenant_id}")
async def poll(request: Request, store=Depends(printer_store)):
    try:
        body = await request.json()
        status = unquote(str(body.get("statusCode", "")))
    except (ValueError, AttributeError) as exc:
        raise HTTPException(400) from exc
    await run_in_threadpool(store.printer_polled, status)
    job = await run_in_threadpool(store.next_print_job) if _online(status) else None
    if not job or body.get("printingInProgress"):
        return {"jobReady": False}
    return {"jobReady": True, "mediaTypes": [MEDIA_TYPE], "jobToken": job, "deleteMethod": "DELETE"}


@router.get("/cloudprnt/{tenant_id}")
def fetch(token: str | None = None, type: str = MEDIA_TYPE, store=Depends(printer_store)):
    if not type.startswith(MEDIA_TYPE):
        raise HTTPException(415)
    job = _job_id(token) if token else store.next_print_job()
    content = store.print_content(job) if job else None
    if content is None:
        raise HTTPException(404)
    return Response(content.encode("utf-8"), media_type=MEDIA_TYPE)


@router.delete("/cloudprnt/{tenant_id}")
def confirm(code: str = "", token: str | None = None, store=Depends(printer_store)):
    if not token:  # sonst könnte der falsche Bon als gedruckt gelten
        return Response(status_code=200)
    job = _job_id(token)
    if code.upper().startswith(("2", "OK")):
        store.mark_printed(job)
    else:
        # Auftrag bleibt offen; der Wächter schickt ihn sonst per SMS/E-Mail.
        log.warning("print_failed", extra={"status": code[:40], "job_id": job})
    return Response(status_code=200)
