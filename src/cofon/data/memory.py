"""Speicher im Arbeitsspeicher für Textmodus und Tests."""

from __future__ import annotations

import uuid
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta

from cofon.models import CallRecord, LiveState, Order, Reservation, Ticket


class MemoryStore:
    def __init__(self, reservation_minutes: int = 120) -> None:
        self.state = LiveState()
        self.orders: list[Order] = []
        self.reservations: list[Reservation] = []
        self.tickets: list[Ticket] = []
        self.calls_made: list[CallRecord] = []
        self.reservation_minutes = reservation_minutes
        self.print_jobs: list[dict] = []
        self.printer: dict | None = None
        self.extra_sms = 0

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
        self.calls_made.append(record)

    # ------------------------------------------------ Druckaufträge

    def enqueue_print(self, text: str) -> str:
        job = {"id": str(uuid.uuid4()), "text": text, "status": "pending", "at": datetime.now(UTC)}
        self.print_jobs.append(job)
        return job["id"]

    def _open_jobs(self) -> list[dict]:
        return [j for j in self.print_jobs if j["status"] in ("pending", "sent")]

    def next_print_job(self) -> str | None:
        jobs = self._open_jobs()
        return jobs[0]["id"] if jobs else None

    def print_content(self, job_id: str) -> str | None:
        for job in self._open_jobs():
            if job["id"] == job_id:
                job["status"] = "sent"
                return job["text"]
        return None

    def mark_printed(self, job_id: str) -> bool:
        for job in self._open_jobs():
            if job["id"] == job_id:
                job["status"] = "printed"
                return True
        return False

    def overdue_print_jobs(self, older_than: datetime) -> list[tuple[str, str]]:
        late = [j for j in self._open_jobs() if j["at"] < older_than]
        for job in late:
            job["status"] = "fallback"
        return [(j["id"], j["text"]) for j in late]

    def printer_polled(self, status_code: str) -> None:
        alerted = self.printer["alerted"] if self.printer else ""
        self.printer = {
            "last_poll": datetime.now(UTC),
            "status_code": status_code,
            "alerted": alerted,
        }

    def printer_status(self) -> dict | None:
        return self.printer

    def set_printer_alerted(self, previous: str, problem: str) -> bool:
        if self.printer is None:
            self.printer = {"last_poll": None, "status_code": "", "alerted": ""}
        if self.printer["alerted"] != previous:
            return False
        self.printer["alerted"] = problem
        return True

    def add_usage(self, day: date, sms_count: int, cost_cents: float) -> None:
        self.extra_sms += sms_count

    def purge(self, retention_days: int, now: datetime) -> int:
        return 0

    # ------------------------------------------------ Admin

    def set_live_state(self, state: LiveState, actor: str) -> None:
        self.state = state

    def calls(self, limit: int = 100) -> list[dict]:
        return [asdict(c) for c in reversed(self.calls_made)][:limit]

    def usage(self, first: date, last: date) -> dict:
        rows = [c for c in self.calls_made if first <= c.started_at.date() <= last]
        return {
            "calls": len(rows),
            "seconds": sum(c.duration_s for c in rows),
            "sms_count": sum(c.sms_count for c in rows),
            "llm_in": sum(c.llm_in for c in rows),
            "llm_out": sum(c.llm_out for c in rows),
            "cost_cents": sum(c.cost_cents for c in rows),
        }
