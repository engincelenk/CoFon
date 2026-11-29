"""Was nach einem Anrufergebnis passiert: Bon, SMS, E-Mail.

Hier wird nur geplant. Gespeichert wird zusammen mit dem Ergebnis, zugestellt vom Worker.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import UTC, datetime

from cofon import secrets, speech
from cofon.config import Tenant
from cofon.models import Message, Order, Reservation, Ticket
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
    """Stellt eine Nachricht zu oder wirft SendError."""

    def __init__(self, sms: Sms | None, mail: Mail | None, webhook=None) -> None:
        self.sms = sms
        self.mail = mail
        self.webhook = webhook

    async def deliver(self, message: Message) -> None:
        if not message.to:
            raise SendError("no_recipient")
        if message.kind == "sms" and self.sms:
            await self.sms.send(message.to, message.text)
        elif message.kind == "email" and self.mail:
            await self.mail.send(message.to, message.subject, message.text)
        elif message.kind == "webhook" and self.webhook:
            await self.webhook.send(message.to, message.subject, message.text)
        else:
            raise SendError("not_configured")


def owner_contacts(tenant: Tenant) -> tuple[str, str]:
    n = tenant.notifications
    return (
        os.environ.get(n.owner_sms_env, "") if n.owner_sms_env else "",
        os.environ.get(n.owner_email_env, "") if n.owner_email_env else "",
    )


def to_owner(tenant: Tenant, subject: str, text: str, short: str) -> list[Message]:
    """E-Mail mit vollem Inhalt und knappe SMS. Ohne Kontakte an den Betreiber."""
    sms, email = owner_contacts(tenant)
    messages = []
    if email:
        messages.append(Message("email", text, email, subject))
    if sms:
        messages.append(Message("sms", short[:300], sms))
    if not messages:
        log.error("owner_contacts_missing", extra={"tenant": tenant.id})
        messages.append(
            Message("email", text, secrets.optional("COFON_ALERT_EMAIL") or "", subject)
        )
    return messages


def fallback_messages(tenant: Tenant, bon: str) -> list[Message]:
    """Ersatzweg für einen nicht gedruckten Bon."""
    sms, email = owner_contacts(tenant)
    messages = []
    if email:
        messages.append(Message("email", bon, email, f"{tenant.name}: Bon nicht gedruckt"))
    if sms:
        # Gesundheitsangaben nie per SMS.
        messages.append(Message("sms", receipt.without_allergy(bon), sms))
    return messages


def day_list_messages(tenant: Tenant, reservations: list[Reservation]) -> list[Message]:
    printer = tenant.printer
    text = receipt.day_list(reservations, printer.width if printer else 40)
    if printer:
        return [Message("print", receipt.fit(text, printer.width, printer.umlauts))]
    sms, email = owner_contacts(tenant)
    if email:
        return [Message("email", text, email, f"{tenant.name}: Reservierungen heute")]
    return [Message("sms", receipt.without_allergy(text), sms)] if sms else []


class TenantOutputs:
    def __init__(self, tenant: Tenant) -> None:
        self.tenant = tenant

    def _hook(self, event: str, ref: str) -> list[Message]:
        """Nur Ereignis, Kennung und Zeit. Keine Namen, Nummern oder Inhalte."""
        name = self.tenant.notifications.webhook_url_env
        url = os.environ.get(name, "") if name else ""
        if not url:
            return []
        body = {
            "event": event,
            "id": ref,
            "event_id": str(uuid.uuid4()),
            "tenant": self.tenant.id,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        return [Message("webhook", json.dumps(body), url, self.tenant.id)]

    @property
    def _width(self) -> int:
        return self.tenant.printer.width if self.tenant.printer else 40

    def _kitchen(self, text: str, subject: str) -> list[Message]:
        printer = self.tenant.printer
        if printer:
            return [Message("print", receipt.fit(text, printer.width, printer.umlauts))]
        sms, email = owner_contacts(self.tenant)
        if email:
            return [Message("email", text, email, subject)]
        return [Message("sms", receipt.without_allergy(text), sms)]

    def _guest(self, consent: bool, phone: str, text: str) -> list[Message]:
        return [Message("sms", f"{self.tenant.name}: {text}", phone)] if consent else []

    # ------------------------------------------------ Bestellungen

    def _order_sms(self, order: Order, label: str) -> str:
        when = f"{order.pickup_at:%d.%m. %H:%M} Uhr"
        text = (
            f"{label} {order.number}, Abholung {when}, {speech.cart(order.lines)}. "
            f"Summe {speech.money(order.total_cents)}."
        )
        if order.needs_callback:
            text += " Noch nicht bestätigt: Wir rufen Sie zurück."
        return text

    def _order(self, order: Order, label: str, changed: bool = False) -> list[Message]:
        bon = receipt.order(self.tenant.name, order, self._width, changed=changed)
        messages = self._kitchen(bon, f"{label} Nr. {order.number}")
        if order.needs_callback:
            sms, _ = owner_contacts(self.tenant)
            messages.append(
                Message(
                    "sms",
                    f"Große Bestellung Nr. {order.number}: bitte {order.name} unter "
                    f"{order.phone} zurückrufen.",
                    sms,
                )
            )
        return messages + self._guest(order.sms_consent, order.phone, self._order_sms(order, label))

    def order_created(self, order: Order) -> list[Message]:
        return self._order(order, "Bestellung") + self._hook("order.created", order.id)

    def order_changed(self, order: Order) -> list[Message]:
        return self._order(order, "Geänderte Bestellung", changed=True) + self._hook(
            "order.changed", order.id
        )

    def order_cancelled(self, order: Order) -> list[Message]:
        bon = receipt.order(self.tenant.name, order, self._width, cancelled=True)
        return (
            self._kitchen(bon, f"STORNO Bestellung Nr. {order.number}")
            + self._guest(
                order.sms_consent, order.phone, f"Bestellung {order.number} ist storniert."
            )
            + self._hook("order.cancelled", order.id)
        )

    # ------------------------------------------------ Reservierungen

    def _reservation(self, value: Reservation, label: str, **flags) -> list[Message]:
        bon = receipt.reservation(value, self._width, **flags)
        when = f"{value.at:%d.%m. %H:%M} Uhr, {value.party} Personen"
        text = f"{label} {when}." if not flags.get("cancelled") else f"{label} {when} storniert."
        return self._kitchen(bon, f"{label} {value.at:%d.%m.}") + self._guest(
            value.sms_consent, value.phone, text
        )

    def reservation_created(self, reservation: Reservation) -> list[Message]:
        return self._reservation(reservation, "Reservierung") + self._hook(
            "reservation.created", reservation.id
        )

    def reservation_changed(self, reservation: Reservation) -> list[Message]:
        return self._reservation(reservation, "Geänderte Reservierung", changed=True) + self._hook(
            "reservation.changed", reservation.id
        )

    def reservation_cancelled(self, reservation: Reservation) -> list[Message]:
        return self._reservation(reservation, "Reservierung", cancelled=True) + self._hook(
            "reservation.cancelled", reservation.id
        )

    # ------------------------------------------------ Anliegen

    def ticket_created(self, ticket: Ticket) -> list[Message]:
        title = TICKET_TITLES.get(ticket.kind, ticket.kind)
        who = f"{ticket.name or 'ohne Name'}, {ticket.phone or 'keine Nummer'}"
        return self._hook("ticket.created", ticket.id) + to_owner(
            self.tenant,
            f"{self.tenant.name}: {title}",
            f"{title}\n{who}\n\n{ticket.text}",
            # Datensparsam: per SMS nur Art und Rückrufkontakt.
            f"{title}: {who}.",
        )
