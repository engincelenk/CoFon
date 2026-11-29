"""Fachliche Datenobjekte und die Speicher-Schnittstelle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol


@dataclass
class OrderLine:
    item_id: str
    name: str
    qty: int
    unit_cents: int
    variant_id: str | None = None
    variant: str = ""
    extras: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def total_cents(self) -> int:
        return self.qty * self.unit_cents

    def same_as(self, other: OrderLine) -> bool:
        return (
            self.item_id == other.item_id
            and self.variant_id == other.variant_id
            and sorted(self.extras) == sorted(other.extras)
            and sorted(self.removed) == sorted(other.removed)
        )


def cart_total(lines: list[OrderLine]) -> int:
    return sum(line.total_cents for line in lines)


@dataclass
class Order:
    lines: list[OrderLine]
    pickup_at: datetime
    name: str
    phone: str
    note: str = ""
    needs_callback: bool = False
    sms_consent: bool = False
    id: str = ""
    number: int = 0
    status: str = "open"
    created_at: datetime | None = None

    @property
    def total_cents(self) -> int:
        return cart_total(self.lines)


@dataclass
class Reservation:
    at: datetime
    party: int
    name: str
    phone: str
    note: str = ""
    id: str = ""
    status: str = "open"
    sms_consent: bool = False


@dataclass
class Ticket:
    kind: str  # callback | complaint | group | emergency
    text: str = ""
    name: str = ""
    phone: str = ""
    id: str = ""


@dataclass
class LiveState:
    sold_out: set[str] = field(default_factory=set)
    wait_minutes: int | None = None
    paused_until: datetime | None = None
    expires_at: datetime | None = None  # Wartezeit und Ausverkauft enden dann


@dataclass
class CallRecord:
    started_at: datetime
    duration_s: int
    outcome: str
    sms_count: int = 0
    llm_in: int = 0
    llm_out: int = 0
    cost_cents: float = 0.0


@dataclass
class Message:
    """Ein Ausgabeauftrag. Er wird zusammen mit dem Ergebnis gespeichert und dann zugestellt."""

    kind: Literal["print", "sms", "email", "webhook"]
    text: str
    to: str = ""
    subject: str = ""


Planner = Callable[..., "list[Message]"]


class Store(Protocol):
    """Alle Methoden sind auf genau einen Mandanten beschränkt.

    ``messages`` wird mit dem gespeicherten Objekt aufgerufen; Ergebnis und Ausgabeaufträge
    werden gemeinsam gespeichert oder gar nicht.
    """

    def live_state(self, now: datetime | None = None) -> LiveState: ...
    def count_open_orders(self, now: datetime) -> int: ...
    def count_orders_by_phone(self, phone: str, since: datetime) -> int: ...
    def create_order(self, order: Order, messages: Planner | None = None) -> Order: ...
    def change_order(
        self, order_id: str, order: Order, messages: Planner | None = None
    ) -> Order | None: ...
    def find_open_order(self, phone: str, now: datetime) -> Order | None: ...
    def cancel_order(self, order_id: str, messages: Planner | None = None) -> bool: ...
    def reserved_guests(self, start: datetime, end: datetime, without: str = "") -> int: ...
    def create_reservation(
        self,
        reservation: Reservation,
        messages: Planner | None = None,
        capacity: int | None = None,
        replaces: str = "",
    ) -> Reservation | None: ...
    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None: ...
    def cancel_reservation(self, reservation_id: str, messages: Planner | None = None) -> bool: ...
    def create_ticket(self, ticket: Ticket, messages: Planner | None = None) -> Ticket: ...
    def record_call(self, record: CallRecord) -> None: ...


class Outputs(Protocol):
    """Plant, was nach einem Ergebnis verschickt oder gedruckt wird. Sendet selbst nichts."""

    def order_created(self, order: Order) -> list[Message]: ...
    def order_changed(self, order: Order) -> list[Message]: ...
    def order_cancelled(self, order: Order) -> list[Message]: ...
    def reservation_created(self, reservation: Reservation) -> list[Message]: ...
    def reservation_changed(self, reservation: Reservation) -> list[Message]: ...
    def reservation_cancelled(self, reservation: Reservation) -> list[Message]: ...
    def ticket_created(self, ticket: Ticket) -> list[Message]: ...


class NoOutputs:
    def order_created(self, order: Order) -> list[Message]:
        return []

    order_changed = order_cancelled = order_created

    def reservation_created(self, reservation: Reservation) -> list[Message]:
        return []

    reservation_changed = reservation_cancelled = reservation_created

    def ticket_created(self, ticket: Ticket) -> list[Message]:
        return []


def sms_segments(text: str) -> int:
    """Abrechnungseinheiten einer SMS (GSM 160/153 Zeichen, sonst 70/67)."""
    single, part = (160, 153) if all(ord(c) < 128 or c in "äöüÄÖÜß€" for c in text) else (70, 67)
    return 1 if len(text) <= single else -(-len(text) // part)
