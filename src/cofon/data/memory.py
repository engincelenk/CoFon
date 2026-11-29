"""Speicher im Arbeitsspeicher für Textmodus, Demo und Tests."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta

from cofon.models import CallRecord, LiveState, Message, Order, Planner, Reservation, Ticket

MAX_ATTEMPTS = 6


class MemoryStore:
    def __init__(self, reservation_minutes: int = 120) -> None:
        self.state = LiveState()
        self.orders: list[Order] = []
        self.reservations: list[Reservation] = []
        self.tickets: list[Ticket] = []
        self.calls_made: list[CallRecord] = []
        self.reservation_minutes = reservation_minutes
        self.print_jobs: list[dict] = []
        self.outbox: list[dict] = []
        self.printer: dict | None = None
        self.listed_days: set[date] = set()

    # ------------------------------------------------ Live-Schalter

    def live_state(self, now: datetime | None = None) -> LiveState:
        state = self.state
        if state.expires_at and state.expires_at <= (now or datetime.now(UTC)):
            return LiveState(paused_until=state.paused_until)
        return state

    def set_live_state(self, state: LiveState, actor: str) -> None:
        self.state = state

    # ------------------------------------------------ Warteschlange

    def enqueue(self, messages: list[Message]) -> None:
        for message in messages:
            if message.kind == "print":
                self.enqueue_print(message.text)
                continue
            self.outbox.append(
                {
                    "id": str(uuid.uuid4()),
                    "message": message,
                    "status": "pending",
                    "attempts": 0,
                    "next": datetime.min.replace(tzinfo=UTC),
                }
            )

    def claim_messages(self, now: datetime, limit: int = 20) -> list[tuple[str, Message, int]]:
        claimed = []
        for entry in self.outbox:
            if entry["status"] == "pending" and entry["next"] <= now and len(claimed) < limit:
                entry["attempts"] += 1
                entry["next"] = now + timedelta(seconds=30 * entry["attempts"])
                claimed.append((entry["id"], entry["message"], entry["attempts"]))
        return claimed

    def finish_message(self, message_id: str, error: str = "") -> bool:
        for entry in self.outbox:
            if entry["id"] == message_id:
                if not error:
                    entry["status"] = "sent"
                elif entry["attempts"] >= MAX_ATTEMPTS:
                    entry["status"] = "failed"
                    return True
        return False

    def undelivered(self) -> int:
        return sum(
            1
            for e in self.outbox
            if e["status"] == "failed" or (e["status"] == "pending" and e["attempts"] > 1)
        )

    def _plan(self, messages: Planner | None, saved) -> None:
        if messages:
            self.enqueue(messages(saved))

    # ------------------------------------------------ Bestellungen

    def count_open_orders(self, now: datetime) -> int:
        horizon = now + timedelta(hours=3)
        return sum(1 for o in self.orders if o.status == "open" and now <= o.pickup_at <= horizon)

    def count_orders_by_phone(self, phone: str, since: datetime) -> int:
        return sum(
            1
            for o in self.orders
            if o.phone == phone and o.status == "open" and o.created_at and o.created_at >= since
        )

    def create_order(self, order: Order, messages: Planner | None = None) -> Order:
        day = order.pickup_at.date()
        number = 1 + sum(1 for o in self.orders if o.pickup_at.date() == day)
        saved = replace(order, id=str(uuid.uuid4()), number=number)
        self._plan(messages, saved)
        self.orders.append(saved)
        return saved

    def change_order(
        self, order_id: str, order: Order, messages: Planner | None = None
    ) -> Order | None:
        old = next((o for o in self.orders if o.id == order_id and o.status == "open"), None)
        if old is None:
            return None
        saved = self.create_order(order, messages)
        old.status = "replaced"
        return saved

    def find_open_order(self, phone: str, now: datetime) -> Order | None:
        for order in reversed(self.orders):
            if order.phone == phone and order.status == "open" and order.pickup_at > now:
                return order
        return None

    def cancel_order(self, order_id: str, messages: Planner | None = None) -> bool:
        for order in self.orders:
            if order.id == order_id and order.status == "open":
                order.status = "cancelled"
                self._plan(messages, order)
                return True
        return False

    # ------------------------------------------------ Reservierungen

    def reserved_guests(self, start: datetime, end: datetime, without: str = "") -> int:
        length = timedelta(minutes=self.reservation_minutes)
        return sum(
            r.party
            for r in self.reservations
            if r.status == "open" and r.id != without and r.at < end and r.at + length > start
        )

    def create_reservation(
        self,
        reservation: Reservation,
        messages: Planner | None = None,
        capacity: int | None = None,
        replaces: str = "",
    ) -> Reservation | None:
        if capacity is not None:
            end = reservation.at + timedelta(minutes=self.reservation_minutes)
            if self.reserved_guests(reservation.at, end, replaces) + reservation.party > capacity:
                return None
        old = None
        if replaces:
            old = next(
                (r for r in self.reservations if r.id == replaces and r.status == "open"), None
            )
            if old is None:
                return None
        saved = replace(reservation, id=str(uuid.uuid4()))
        self._plan(messages, saved)
        if old:
            old.status = "replaced"
        self.reservations.append(saved)
        return saved

    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None:
        for res in sorted(self.reservations, key=lambda r: r.at):
            if res.phone == phone and res.status == "open" and res.at > now:
                return res
        return None

    def cancel_reservation(self, reservation_id: str, messages: Planner | None = None) -> bool:
        for res in self.reservations:
            if res.id == reservation_id and res.status == "open":
                res.status = "cancelled"
                self._plan(messages, res)
                return True
        return False

    # ------------------------------------------------ Anliegen und Anrufe

    def recent_reservations(self, since: datetime) -> list[Reservation]:
        return sorted((r for r in self.reservations if r.at >= since), key=lambda r: r.at)

    def claim_day_list(self, day: date) -> bool:
        if day in self.listed_days:
            return False
        self.listed_days.add(day)
        return True

    def create_ticket(self, ticket: Ticket, messages: Planner | None = None) -> Ticket:
        saved = replace(ticket, id=str(uuid.uuid4()))
        self._plan(messages, saved)
        self.tickets.append(saved)
        return saved

    def record_call(self, record: CallRecord) -> None:
        self.calls_made.append(record)

    def add_usage(self, day: date, sms_count: int, cost_cents: float) -> None:
        pass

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
                job["sent"] = datetime.now(UTC)
                return job["text"]
        return None

    def mark_printed(self, job_id: str) -> bool:
        for job in self._open_jobs():
            if job["id"] == job_id:
                job["status"] = "printed"
                return True
        return False

    def fallback_print_jobs(
        self, older_than: datetime, messages: Callable[[str], list[Message]]
    ) -> list[str]:
        moved = []
        for job in self._open_jobs():
            if job.get("sent", job["at"]) >= older_than:
                continue
            planned = messages(job["text"])
            if planned:
                self.enqueue(planned)
                job["status"] = "fallback"
                moved.append(job["id"])
        return moved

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

    def purge(self, retention_days: int, now: datetime, ticket_days: int | None = None) -> int:
        return 0
