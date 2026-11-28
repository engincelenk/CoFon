"""Hintergrundaufgaben: Drucker überwachen, Ersatzweg, Warnungen, Löschfristen."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from cofon import secrets
from cofon.config import Tenant, TenantBundle
from cofon.outputs.events import Notifier, owner_contacts

log = logging.getLogger("cofon.worker")

INTERVAL_SECONDS = 15
# Nach Ladenöffnung bekommt der Drucker Zeit; kurz nach Ladenschluss wird noch geprüft.
OPENING_GRACE = timedelta(minutes=3)
HEARTBEAT = Path("/tmp/cofon-worker-alive")  # noqa: S108 - nur Zeitstempel für den Healthcheck


def printer_problem(tenant: Tenant, status: dict | None, now: datetime) -> str:
    """Leerer Text bedeutet: alles in Ordnung."""
    if status is None or status["last_poll"] is None:
        return "offline"
    if now - status["last_poll"] > timedelta(seconds=tenant.printer.offline_after_seconds):
        return "offline"
    code = status["status_code"]
    if code.startswith("41"):
        return "paper"
    if code.startswith("42"):
        return "cover"
    if code and not code.startswith("2"):
        return "error"
    return ""


PROBLEM_TEXT = {
    "offline": "Drucker meldet sich nicht (Strom/Netz prüfen)",
    "paper": "Drucker: Papier leer oder Papierfehler",
    "cover": "Drucker: Deckel offen",
    "error": "Drucker meldet einen Fehler",
    "": "Drucker arbeitet wieder",
}


class Worker:
    def __init__(
        self,
        bundles: dict[str, TenantBundle],
        store: Callable[[str], Any],
        notifier: Notifier,
        clock: Callable[[Tenant], datetime] | None = None,
    ) -> None:
        self.bundles = bundles
        self.store = store
        self.notifier = notifier
        self.clock = clock or (lambda tenant: datetime.now(tenant.tz))
        self._purged: dict[str, date] = {}

    async def alert_operator(self, tenant: Tenant, text: str) -> None:
        message = f"CoFon {tenant.id}: {text}"
        await self.notifier.email(
            secrets.optional("COFON_ALERT_EMAIL"), message, message, tenant.id
        )
        await self.notifier.text(secrets.optional("COFON_ALERT_SMS"), message, tenant.id)

    async def tick(self) -> None:
        for tenant_id, bundle in self.bundles.items():
            try:
                await self._tenant(bundle.tenant, self.store(tenant_id))
            except Exception as exc:  # Ein Mandant darf die anderen nicht blockieren.
                log.error("worker_failed", extra={"tenant": tenant_id, "error": type(exc).__name__})

    async def _tenant(self, tenant: Tenant, store) -> None:
        now = self.clock(tenant)
        if self._purged.get(tenant.id) != now.date():
            removed = store.purge(tenant.retention_days, now)
            self._purged[tenant.id] = now.date()
            log.info("purged", extra={"tenant": tenant.id, "count": removed})
        if tenant.printer is None:
            return
        await self._fallback(tenant, store, now)
        await self._watch(tenant, store, now)

    async def _fallback(self, tenant: Tenant, store, now: datetime) -> None:
        if not tenant.is_open(now - OPENING_GRACE):
            return  # Vorbestellungen bleiben liegen, bis der Drucker wieder läuft.
        limit = now - timedelta(seconds=tenant.printer.unprinted_after_seconds)
        sms, email = owner_contacts(tenant)
        for job_id, text in store.overdue_print_jobs(limit):
            sent = await self.notifier.text(sms, text, tenant.id)
            mailed = await self.notifier.email(email, "Nicht gedruckter Bon", text, tenant.id)
            if sent:
                store.add_usage(now.date(), sent, sent * tenant.rates.sms_each * 100)
            log.warning("print_fallback", extra={"tenant": tenant.id, "job_id": job_id})
            reached = (
                "per SMS/E-Mail an den Betrieb gesendet"
                if sent or mailed
                else ("NICHT zugestellt, bitte sofort anrufen")
            )
            await self.alert_operator(tenant, f"Bon nicht gedruckt, {reached}.")

    async def _watch(self, tenant: Tenant, store, now: datetime) -> None:
        # Außerhalb der Öffnungszeiten darf der Drucker aus sein.
        if not tenant.is_open(now):
            return
        status = store.printer_status()
        problem = printer_problem(tenant, status, now)
        previous = status["alerted"] if status else ""
        if problem != previous and store.set_printer_alerted(previous, problem):
            await self.alert_operator(tenant, PROBLEM_TEXT[problem])

    async def run(self) -> None:
        while True:
            await self.tick()
            try:
                HEARTBEAT.touch()
            except OSError:
                pass
            await asyncio.sleep(INTERVAL_SECONDS)
