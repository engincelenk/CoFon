"""HTTP-Anwendung: Drucker-Schnittstelle, Admin-Oberfläche, Gesundheitsprüfung."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request

from cofon.api import admin as admin_pages
from cofon.api import cloudprnt
from cofon.api.context import AppContext

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Strict-Transport-Security": "max-age=31536000",
}


def create_app(context: AppContext, admin: admin_pages.Admin | None = None) -> FastAPI:
    app = FastAPI(title="CoFon", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.context = context
    app.include_router(cloudprnt.router)
    if admin is not None:
        app.state.admin = admin
        app.include_router(admin_pages.router)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.get("/health")
    def health():
        try:
            ok = context.ping()
        except Exception as exc:
            raise HTTPException(503) from exc
        if not ok:
            raise HTTPException(503)
        return {"status": "ok"}

    return app
