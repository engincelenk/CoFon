"""HTTP-Anwendung: Drucker-Schnittstelle, Gesundheitsprüfung (Admin ab Phase 5)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from cofon.api import cloudprnt
from cofon.api.context import AppContext


def create_app(context: AppContext) -> FastAPI:
    app = FastAPI(title="CoFon", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.context = context
    app.include_router(cloudprnt.router)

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
