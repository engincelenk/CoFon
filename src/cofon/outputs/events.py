"""Was nach einem Anrufergebnis passiert: Bon, SMS, E-Mail."""

from __future__ import annotations

import logging
import os

from cofon import speech
from cofon.config import Tenant
from cofon.models import Order, Reservation, Ticket
from cofon.outputs import receipt
from cofon.outputs.channels import Mail, SendError, Sms

log = logging.getLogger("cofon.outputs")

TICKET_TITLES = {
    "callback": "Rückruf gewünscht",
    "complaint": "Beschwerde",
    "group": "Gruppenanfrage",
    "emergency": "NOTFALL-Meldung",
}


class Notifier:
    """Sendet und schluckt Fehler: ein Ausfall darf den Anruf nicht abbrechen."""

    def __init__(self, sms: Sms | None, mail: Mail | None) -> None:
        self.sms = sms
        self.mail = mail

    async def text(self, to: str | None, text: str, tenant: str) -> int:
        if not self.sms or not to:
            return 0
        try:
            await self.sms.send(to, text)
        except SendError as exc:
            log.error("send_failed", extra={"channel": "sms", "error": str(exc), "tenant": tenant})
            return 0
        return 1

    async def email(self, to: str | None, subject: str, text: str, tenant: str) -> bool:
        if not self.mail or not to:
            return False
        try:
            await self.mail.send(to, subject, text)
        except SendError as exc:
            log.error(
                "send_failed", extra={"channel": "email", "error": str(exc), "tenant": tenant}
            )
            return False
        return True


def owner_contacts(tenant: Tenant) -> tuple[str | None, str | None]:
    n = tenant.notifications
    return (
        os.environ.get(n.owner_sms_env) if n.owner_sms_env else None,
        os.environ.get(n.owner_email_env) if n.owner_email_env else None,
    )


class TenantEvents:
    def __init__(self, tenant: Tenant, store, notifier: Notifier) -> None:
        self.tenant = tenant
        self.store = store
        self.notifier = notifier

    async def _to_kitchen(self, text: str, subject: str) -> int:
        """Bon drucken; ohne Drucker direkt an den Betrieb senden."""
        printer = self.tenant.printer
        if printer:
            self.store.enqueue_print(receipt.to_printable(text, printer.umlauts))
            return 0
        sms, email = owner_contacts(self.tenant)
        if await self.notifier.email(email, subject, text, self.tenant.id):
            return 0
        return await self.notifier.text(sms, text, self.tenant.id)

    async def order_created(self, order: Order) -> int:
        width = self.tenant.printer.width if self.tenant.printer else 40
        sent = await self._to_kitchen(
            receipt.order(self.tenant.name, order, width), f"Bestellung Nr. {order.number}"
        )
        if order.needs_callback:
            sms, _ = owner_contacts(self.tenant)
            sent += await self.notifier.text(
                sms,
                f"Große Bestellung Nr. {order.number}: bitte {order.name} unter "
                f"{order.phone} zurückrufen.",
                self.tenant.id,
            )
        if order.sms_consent:
            sent += await self.notifier.text(
                order.phone,
                f"{self.tenant.name}: Bestellung {order.number}, Abholung "
                f"{order.pickup_at:%H:%M} Uhr, {speech.cart(order.lines)}. "
                f"Summe {speech.money(order.total_cents)}.",
                self.tenant.id,
            )
        return sent

    async def order_cancelled(self, order: Order) -> int:
        width = self.tenant.printer.width if self.tenant.printer else 40
        sent = await self._to_kitchen(
            receipt.order(self.tenant.name, order, width, cancelled=True),
            f"STORNO Bestellung Nr. {order.number}",
        )
        if order.sms_consent:
            sent += await self.notifier.text(
                order.phone,
                f"{self.tenant.name}: Bestellung {order.number} ist storniert.",
                self.tenant.id,
            )
        return sent

    async def reservation_created(self, reservation: Reservation) -> int:
        width = self.tenant.printer.width if self.tenant.printer else 40
        return await self._to_kitchen(receipt.reservation(reservation, width), "Neue Reservierung")

    async def reservation_cancelled(self, reservation: Reservation) -> int:
        width = self.tenant.printer.width if self.tenant.printer else 40
        return await self._to_kitchen(
            receipt.reservation(reservation, width, cancelled=True), "Reservierung storniert"
        )

    async def ticket_created(self, ticket: Ticket) -> int:
        sms, email = owner_contacts(self.tenant)
        title = TICKET_TITLES.get(ticket.kind, ticket.kind)
        who = f"{ticket.name or 'ohne Name'}, {ticket.phone or 'keine Nummer'}"
        mailed = await self.notifier.email(
            email,
            f"{self.tenant.name}: {title}",
            f"{title}\n{who}\n\n{ticket.text}",
            self.tenant.id,
        )
        # Datensparsam: per SMS nur, wer zurückgerufen werden will. Details per E-Mail.
        short = f"{title}: {who}." + (" Details per E-Mail." if mailed else f" {ticket.text}")
        return await self.notifier.text(sms, short[:300], self.tenant.id)
