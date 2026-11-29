"""Hintergrundaufgaben: Zustellen, Drucker überwachen, Ersatzweg, Warnungen, Löschfristen."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from cofon import secrets
from cofon.config import Tenant, TenantBundle
from cofon.models import Message, sms_segments
from cofon.outputs.channels import SendError
from cofon.outputs.events import Notifier, day_list_messages, fallback_messages

log = logging.getLogger("cofon.worker")

INTERVAL_SECONDS = 3
# Nach Ladenöffnung bekommt der Drucker Zeit; kurz nach Ladenschluss wird noch geprüft.
OPENING_GRACE = timedelta(minutes=3)
# So lange darf der Telefondienst schweigen, bevor gewarnt wird.
VOICE_SILENT_AFTER = timedelta(minutes=2)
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
        beats: Callable[[], dict[str, datetime]] | None = None,
        beat: Callable[[str], None] | None = None,
    ) -> None:
        self.bundles = bundles
        self.store = store
        self.notifier = notifier
        self.clock = clock or (lambda tenant: datetime.now(tenant.tz))
        self.beats = beats
        self.beat = beat
        self._purged: dict[str, date] = {}
        self._voice_down: set[str] = set()
        self._listed: dict[str, date] = {}

    async def alert_operator(self, tenant: Tenant, text: str) -> bool:
        message = f"CoFon {tenant.id}: {text}"
        delivered = False
        for kind, env in (("email", "COFON_ALERT_EMAIL"), ("sms", "COFON_ALERT_SMS")):
            try:
                await self.notifier.deliver(
                    Message(kind, message, secrets.optional(env) or "", message)
                )
                delivered = True
            except SendError as exc:
                log.error(
                    "alert_failed",
                    extra={"tenant": tenant.id, "channel": kind, "error": str(exc)},
                )
        return delivered

    async def tick(self) -> None:
        for tenant_id, bundle in self.bundles.items():
            tenant = bundle.tenant
            store = self.store(tenant_id)
            # Jede Aufgabe einzeln absichern: ein Fehler darf die anderen nicht stoppen.
            tasks = (
                self._purge,
                self._day_list,
                self._fallback,
                self._deliver,
                self._watch,
                self._voice,
            )
            for task in tasks:
                try:
                    await task(tenant, store, self.clock(tenant))
                except Exception as exc:
                    log.error(
                        "worker_failed",
                        extra={"tenant": tenant_id, "error": type(exc).__name__},
                    )

    async def _purge(self, tenant: Tenant, store, now: datetime) -> None:
        if self._purged.get(tenant.id) == now.date():
            return
        removed = store.purge(tenant.retention_days, now, tenant.ticket_retention_days)
        self._purged[tenant.id] = now.date()
        log.info("purged", extra={"tenant": tenant.id, "count": removed})
        check = getattr(store, "audit_ok", None)
        if check and not check():
            await self.alert_operator(tenant, "Audit-Log: Hash-Kette stimmt nicht. Sofort prüfen.")

    async def _day_list(self, tenant: Tenant, store, now: datetime) -> None:
        """Beim ersten Öffnen des Tages alle Reservierungen auf einen Zettel."""
        spans = tenant.spans_on(now.date())
        if (
            "reservation" not in tenant.flows
            or not spans
            or self._listed.get(tenant.id) == now.date()
        ):
            return
        if not spans[0][0] <= now < spans[0][0] + OPENING_GRACE * 3:
            return
        self._listed[tenant.id] = now.date()
        today = [
            r
            for r in store.recent_reservations(spans[0][0].replace(hour=0, minute=0))
            if r.status == "open" and r.at.date() == now.date()
        ]
        # Nur eine Instanz druckt.
        if today and store.claim_day_list(now.date()):
            store.enqueue(day_list_messages(tenant, today))

    async def _fallback(self, tenant: Tenant, store, now: datetime) -> None:
        if tenant.printer is None or not tenant.is_open(now - OPENING_GRACE):
            return  # Vorbestellungen bleiben liegen, bis der Drucker wieder läuft.
        limit = now - timedelta(seconds=tenant.printer.unprinted_after_seconds)
        moved = store.fallback_print_jobs(limit, lambda bon: fallback_messages(tenant, bon))
        for job_id in moved:
            log.warning("print_fallback", extra={"tenant": tenant.id, "job_id": job_id})
        if moved:
            await self.alert_operator(
                tenant, f"{len(moved)} Bon(s) nicht gedruckt, Ersatz per SMS/E-Mail läuft."
            )

    async def _deliver(self, tenant: Tenant, store, now: datetime) -> None:
        for message_id, message, _attempt in store.claim_messages(now):
            try:
                await self.notifier.deliver(message)
            except SendError as exc:
                error = str(exc)
                log.warning(
                    "send_failed",
                    extra={"tenant": tenant.id, "channel": message.kind, "error": error},
                )
                if store.finish_message(message_id, error):
                    await self.alert_operator(
                        tenant,
                        f"Nachricht ({message.kind}) endgültig nicht zugestellt: {error}. "
                        "Bitte den Betrieb anrufen.",
                    )
                continue
            store.finish_message(message_id)
            if message.kind == "sms":
                segments = sms_segments(message.text)
                store.add_usage(now.date(), segments, segments * tenant.rates.sms_each * 100)

    async def _watch(self, tenant: Tenant, store, now: datetime) -> None:
        # Außerhalb der Öffnungszeiten darf der Drucker aus sein.
        if tenant.printer is None or not tenant.is_open(now - OPENING_GRACE):
            return
        if not tenant.is_open(now):
            return
        status = store.printer_status()
        problem = printer_problem(tenant, status, now)
        previous = status["alerted"] if status else ""
        if problem != previous and store.set_printer_alerted(previous, problem):
            if not await self.alert_operator(tenant, PROBLEM_TEXT[problem]):
                store.set_printer_alerted(problem, previous)  # später erneut versuchen

    async def _voice(self, tenant: Tenant, store, now: datetime) -> None:
        if not self.beats or tenant.telephony is None:
            return
        last = self.beats().get(f"voice:{tenant.id}")
        down = last is None or now - last > VOICE_SILENT_AFTER
        if down and tenant.id not in self._voice_down:
            if await self.alert_operator(tenant, "Telefondienst meldet sich nicht."):
                self._voice_down.add(tenant.id)
        elif not down and tenant.id in self._voice_down:
            self._voice_down.discard(tenant.id)
            await self.alert_operator(tenant, "Telefondienst arbeitet wieder.")

    async def run(self) -> None:
        while True:
            await self.tick()
            try:
                if self.beat:
                    self.beat("worker")
                HEARTBEAT.touch()
            except Exception as exc:
                log.error("heartbeat_failed", extra={"error": type(exc).__name__})
            await asyncio.sleep(INTERVAL_SECONDS)
