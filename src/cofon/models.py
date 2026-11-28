"""Fachliche Datenobjekte und die Speicher-Schnittstelle."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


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


@dataclass
class CallRecord:
    started_at: datetime
    duration_s: int
    outcome: str
    sms_count: int = 0
    llm_in: int = 0
    llm_out: int = 0
    cost_cents: float = 0.0


class Store(Protocol):
    """Alle Methoden sind auf genau einen Mandanten beschränkt."""

    def live_state(self) -> LiveState: ...
    def count_open_orders(self, now: datetime) -> int: ...
    def count_orders_by_phone(self, phone: str, since: datetime) -> int: ...
    def create_order(self, order: Order) -> Order: ...
    def find_open_order(self, phone: str, now: datetime) -> Order | None: ...
    def cancel_order(self, order_id: str) -> bool: ...
    def reserved_guests(self, start: datetime, end: datetime) -> int: ...
    def create_reservation(self, reservation: Reservation) -> Reservation: ...
    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None: ...
    def cancel_reservation(self, reservation_id: str) -> bool: ...
    def create_ticket(self, ticket: Ticket) -> Ticket: ...
    def record_call(self, record: CallRecord) -> None: ...


class Events(Protocol):
    """Wird nach dem Speichern aufgerufen (Bon, SMS, E-Mail). Gibt die Zahl der SMS zurück."""

    async def order_created(self, order: Order) -> int: ...
    async def order_cancelled(self, order: Order) -> int: ...
    async def reservation_created(self, reservation: Reservation) -> int: ...
    async def reservation_cancelled(self, reservation: Reservation) -> int: ...
    async def ticket_created(self, ticket: Ticket) -> int: ...


class NoEvents:
    async def order_created(self, order: Order) -> int:
        return 0

    async def order_cancelled(self, order: Order) -> int:
        return 0

    async def reservation_created(self, reservation: Reservation) -> int:
        return 0

    async def reservation_cancelled(self, reservation: Reservation) -> int:
        return 0

    async def ticket_created(self, ticket: Ticket) -> int:
        return 0
