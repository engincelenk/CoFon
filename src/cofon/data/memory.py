"""Speicher im Arbeitsspeicher für Textmodus und Tests."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta

from cofon.models import CallRecord, LiveState, Order, Reservation, Ticket


class MemoryStore:
    def __init__(self, reservation_minutes: int = 120) -> None:
        self.state = LiveState()
        self.orders: list[Order] = []
        self.reservations: list[Reservation] = []
        self.tickets: list[Ticket] = []
        self.calls: list[CallRecord] = []
        self.reservation_minutes = reservation_minutes

    def live_state(self) -> LiveState:
        return self.state

    def count_open_orders(self, now: datetime) -> int:
        horizon = now + timedelta(hours=3)
        return sum(1 for o in self.orders if o.status == "open" and now <= o.pickup_at <= horizon)

    def count_orders_by_phone(self, phone: str, since: datetime) -> int:
        return sum(
            1 for o in self.orders if o.phone == phone and o.created_at and o.created_at >= since
        )

    def create_order(self, order: Order) -> Order:
        day = order.pickup_at.date()
        number = 1 + sum(1 for o in self.orders if o.pickup_at.date() == day)
        saved = replace(order, id=str(uuid.uuid4()), number=number)
        self.orders.append(saved)
        return saved

    def find_open_order(self, phone: str, now: datetime) -> Order | None:
        for order in reversed(self.orders):
            if order.phone == phone and order.status == "open" and order.pickup_at > now:
                return order
        return None

    def cancel_order(self, order_id: str) -> bool:
        for order in self.orders:
            if order.id == order_id and order.status == "open":
                order.status = "cancelled"
                return True
        return False

    def reserved_guests(self, start: datetime, end: datetime) -> int:
        length = timedelta(minutes=self.reservation_minutes)
        return sum(
            r.party
            for r in self.reservations
            if r.status == "open" and r.at < end and r.at + length > start
        )

    def create_reservation(self, reservation: Reservation) -> Reservation:
        saved = replace(reservation, id=str(uuid.uuid4()))
        self.reservations.append(saved)
        return saved

    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None:
        for res in sorted(self.reservations, key=lambda r: r.at):
            if res.phone == phone and res.status == "open" and res.at > now:
                return res
        return None

    def cancel_reservation(self, reservation_id: str) -> bool:
        for res in self.reservations:
            if res.id == reservation_id and res.status == "open":
                res.status = "cancelled"
                return True
        return False

    def create_ticket(self, ticket: Ticket) -> Ticket:
        saved = replace(ticket, id=str(uuid.uuid4()))
        self.tickets.append(saved)
        return saved

    def record_call(self, record: CallRecord) -> None:
        self.calls.append(record)
