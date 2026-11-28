"""Bausteine für Flow-Zustände.

``enter`` liefert "wait" (Frage gestellt) oder das nächste Ziel.
``handle`` liefert ein Ziel, "stay" (verstanden, bleibt), "fail" oder None.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING

from cofon import speech
from cofon.config import MenuItem, State
from cofon.models import Order, OrderLine, Reservation, Ticket, cart_total
from cofon.nlu.base import ItemMention, Parse
from cofon.nlu.rules import fold

if TYPE_CHECKING:
    from cofon.engine.core import DialogEngine, Session

CANCEL_CUTOFF = timedelta(minutes=10)


class Block:
    async def enter(self, engine: DialogEngine, s: Session, st: State) -> str | None:
        return engine.ask(s, st.prompt)

    async def handle(self, engine: DialogEngine, s: Session, st: State, p: Parse) -> str | None:
        return "fail"


def normalize_phone(number: str) -> str:
    plain = re.sub(r"[^\d+]", "", number)
    if plain.startswith("00"):
        return "+" + plain[2:]
    if plain.startswith("0"):
        return "+49" + plain[1:]
    return plain


def is_mobile(number: str) -> bool:
    return bool(re.match(r"\+49(15|16|17)|\+43(6)|\+41(7)", number))


# ------------------------------------------------------------------ Allgemein


class Route(Block):
    async def enter(self, engine, s, st):
        again = s.slots.get("routed")
        return engine.ask(s, st.get("again") if again else st.prompt)

    async def handle(self, engine, s, st, p):
        routes: dict = st.get("routes", {})
        intent = p.intent
        if p.items and intent in (None, "order", "info"):
            intent = "order" if intent != "info" else "info"
        if intent is None:
            if s.slots.get("routed") and (p.done or p.yes_no is False):
                return "end"
            if s.slots.get("routed") and p.yes_no is True:
                engine.ask(s, "Gern. Worum geht es?")
                return "stay"
            if _find_faq(engine, p.text):
                intent = "info"
            else:
                return "fail"
        flow = routes.get(intent)
        if not flow:
            return "fail"
        s.slots["routed"] = True
        s.pending = p
        return f"flow:{flow}"


class Say(Block):
    async def enter(self, engine, s, st):
        engine.say(s, st.prompt)
        return st.next


class Goto(Block):
    async def enter(self, engine, s, st):
        return st.next


class End(Block):
    async def enter(self, engine, s, st):
        engine.finish_with(s, st.prompt)
        return "wait"


class Confirm(Block):
    def _values(self, engine, s):
        values = dict(s.slots)
        values["cart"] = speech.cart(s.cart)
        values["total"] = speech.money(cart_total(s.cart))
        at = s.slots.get("res_at")
        if at:
            values["date"] = speech.day(at.date(), engine.now().date())
            values["time_spoken"] = speech.clock(at)
        return values

    async def enter(self, engine, s, st):
        return engine.ask(s, st.prompt, **self._values(engine, s))

    async def handle(self, engine, s, st, p):
        if p.items or p.remove_items:
            s.pending = p
            return st.get("on_no")
        if p.yes_no is True:
            return st.next
        if p.yes_no is False:
            s.slots["changing"] = True
            if st.get("on_no") == "date":
                s.slots.pop("res_at", None)
            return st.get("on_no")
        return "fail"


# ------------------------------------------------------------------ Bestellung


class OrderGate(Block):
    async def enter(self, engine, s, st):
        now = engine.now()
        live = await engine.db("live_state")
        if live.paused_until and live.paused_until > now:
            engine.finish_with(s, st.get("paused"))
            return "wait"
        s.slots.pop("pickup_floor", None)
        if engine.tenant.is_open(now):
            return st.next
        opening = engine.tenant.next_opening(now)
        if opening and engine.tenant.orders.allow_preorder:
            s.slots["pickup_floor"] = opening + timedelta(
                minutes=engine.tenant.orders.base_wait_minutes
            )
            engine.say(s, st.get("closed_preorder"), next_opening=speech.moment(opening, now))
            return st.next
        engine.finish_with(
            s,
            st.get("closed").format(
                next_opening=speech.moment(opening, now) if opening else "bald"
            ),
        )
        return "wait"


def _line_for(item: MenuItem, mention: ItemMention) -> OrderLine:
    variant = next((v for v in item.variants if v.id == mention.variant_id), None)
    extras = [x for x in item.extras if x.id in mention.extras]
    base = variant.price if variant else item.price or 0
    return OrderLine(
        item_id=item.id,
        name=item.name,
        qty=mention.qty,
        unit_cents=base + sum(x.price for x in extras),
        variant_id=variant.id if variant else None,
        variant=variant.name if variant else "",
        extras=[x.name for x in extras],
        removed=list(mention.removed),
    )


def _add(s: Session, line: OrderLine) -> None:
    for existing in s.cart:
        if existing.same_as(line):
            existing.qty += line.qty
            return
    s.cart.append(line)


class CollectItems(Block):
    async def enter(self, engine, s, st):
        pending, s.pending = s.pending, None
        s.slots["variant_queue"] = []
        if pending and (pending.items or pending.remove_items):
            result = await self.handle(engine, s, st, pending)
            if result in ("stay", "fail", None):
                return "wait"
            return result
        if s.slots.pop("changing", False):
            return engine.ask(s, st.get("change"))
        return engine.ask(s, st.get("more") if s.cart else st.prompt)

    async def handle(self, engine, s, st, p):
        queue: list[ItemMention] = s.slots.setdefault("variant_queue", [])

        if queue:
            waiting = queue[0]
            item = engine.menu.get(waiting.item_id)
            chosen = next((m.variant_id for m in p.items if m.item_id == item.id), None)
            if chosen is None:
                said = f" {fold(p.text)} "
                for variant in item.variants:
                    terms = [variant.name, *variant.synonyms]
                    if any(re.search(rf"\b{re.escape(fold(t))}\b", said) for t in terms):
                        chosen = variant.id
            if chosen is None:
                if p.remove_items or p.yes_no is False:
                    queue.pop(0)
                    return self._after(engine, s, st, "Gut, das lasse ich weg.")
                return "fail"
            waiting.variant_id = chosen
            queue.pop(0)
            line = _line_for(item, waiting)
            _add(s, line)
            return self._after(engine, s, st, f"Notiert: {speech.line(line)}.")

        if p.remove_items:
            removed = [line for line in s.cart if line.item_id in p.remove_items]
            if not removed:
                engine.say(s, "Das steht nicht auf der Bestellung.")
                return "fail"
            s.cart = [line for line in s.cart if line.item_id not in p.remove_items]
            names = " und ".join(sorted({line.name for line in removed}))
            return self._after(engine, s, st, f"Ich habe {names} gestrichen.")

        if p.items:
            live = await engine.db("live_state")
            added: list[str] = []
            for mention in p.items:
                item = engine.menu.get(mention.item_id)
                if item is None:
                    continue
                if item.id in live.sold_out:
                    engine.say(s, st.get("sold_out"), item_name=item.name)
                    continue
                if item.variants and mention.variant_id is None:
                    queue.append(mention)
                    continue
                line = _line_for(item, mention)
                _add(s, line)
                added.append(speech.line(line))
            return self._after(engine, s, st, f"Notiert: {', '.join(added)}." if added else "")

        if p.done or p.yes_no is False:
            if not s.cart:
                engine.say(s, st.get("empty"))
                return "fail"
            return st.next
        if p.yes_no is True:
            engine.ask(s, "Was darf es noch sein?")
            return "stay"
        examples = ", ".join(i.name for i in engine.menu.items[:3])
        engine.say(s, st.get("unknown"), examples=examples)
        return "fail"

    def _after(self, engine, s, st, ack: str) -> str:
        engine.say(s, ack)
        queue: list[ItemMention] = s.slots["variant_queue"]
        if queue:
            item = engine.menu.get(queue[0].item_id)
            options = " oder ".join(v.name for v in item.variants)
            sizes = {v.id for v in item.variants} == {"klein", "gross"}
            template = st.get("variant") if sizes else st.get("variant_other")
            engine.ask(s, template, item_name=item.name, options=options)
        else:
            engine.ask(s, st.get("more"))
        return "stay"


class OrderSize(Block):
    async def enter(self, engine, s, st):
        rules = engine.tenant.orders
        total = cart_total(s.cart)
        if total < rules.min_order_total:
            engine.say(s, st.get("too_small"), min_total=speech.money(rules.min_order_total))
            return st.get("back")
        large = (
            sum(line.qty for line in s.cart) >= rules.large_order_items
            or total >= rules.large_order_total
        )
        s.slots["needs_callback"] = large
        if large:
            engine.say(s, st.get("large"))
        return st.next


class PickupTime(Block):
    async def _earliest(self, engine, s) -> datetime:
        rules = engine.tenant.orders
        now = engine.now()
        live = await engine.db("live_state")
        if live.wait_minutes is not None:
            wait = live.wait_minutes
        else:
            open_orders = await engine.db("count_open_orders", now)
            wait = min(
                rules.max_wait_minutes,
                rules.base_wait_minutes + rules.minutes_per_open_order * open_orders,
            )
        earliest = now + timedelta(minutes=wait)
        floor = s.slots.get("pickup_floor")
        if floor:
            earliest = max(earliest, floor)
        if not engine.tenant.is_open(earliest):
            opening = engine.tenant.next_opening(now)
            if opening and opening + timedelta(minutes=wait) > earliest:
                earliest = opening + timedelta(minutes=wait)
        # Auf volle fünf Minuten aufrunden.
        extra = (5 - earliest.minute % 5) % 5
        return (earliest + timedelta(minutes=extra)).replace(second=0, microsecond=0)

    async def enter(self, engine, s, st):
        earliest = await self._earliest(engine, s)
        s.slots["earliest"] = earliest
        return engine.ask(s, st.prompt, earliest=speech.moment(earliest, engine.now()))

    async def handle(self, engine, s, st, p):
        now = engine.now()
        earliest: datetime = s.slots["earliest"]
        wanted: datetime | None = None
        if p.in_minutes is not None:
            wanted = now + timedelta(minutes=p.in_minutes)
        elif p.clock is not None:
            on = p.day or earliest.date()
            wanted = datetime.combine(on, p.clock, engine.tenant.tz)
        elif p.asap or p.yes_no is True:
            wanted = earliest
        if wanted is None:
            return "fail"
        if wanted < earliest - timedelta(minutes=2):
            engine.ask(s, st.get("too_early"), earliest=speech.moment(earliest, now))
            return "stay"
        if not engine.tenant.is_open(wanted):
            engine.ask(s, st.get("closed"))
            return "stay"
        s.slots["pickup_at"] = wanted
        return st.next


class SmsConsent(Block):
    async def enter(self, engine, s, st):
        if not engine.tenant.notifications.guest_sms_confirmation or not is_mobile(
            s.slots.get("phone", "")
        ):
            s.slots["sms_consent"] = False
            return st.next
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        if p.yes_no is None:
            return "fail"
        s.slots["sms_consent"] = p.yes_no
        return st.next


class SubmitOrder(Block):
    async def enter(self, engine, s, st):
        now = engine.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        count = await engine.db("count_orders_by_phone", s.slots["phone"], midnight)
        if count >= engine.tenant.orders.max_orders_per_phone_per_day:
            await engine.ticket(
                s,
                Ticket(
                    kind="callback",
                    text=f"Bestelllimit erreicht. Wunsch: {speech.cart(s.cart)}",
                    name=s.slots.get("name", ""),
                    phone=s.slots["phone"],
                ),
            )
            s.outcome = "ticket_callback"
            engine.finish_with(
                s,
                "Für diese Nummer liegen heute schon mehrere Bestellungen vor. "
                "Der Betrieb ruft Sie zurück.",
            )
            return "wait"
        order = Order(
            lines=list(s.cart),
            pickup_at=s.slots["pickup_at"],
            name=s.slots["name"],
            phone=s.slots["phone"],
            note=s.allergy_note,
            needs_callback=s.slots.get("needs_callback", False),
            sms_consent=s.slots.get("sms_consent", False),
            created_at=now,
        )
        saved = await engine.db("create_order", order)
        s.sms_count += await engine.events.order_created(saved)
        s.outcome = "ordered"
        engine.say(
            s,
            st.get("done"),
            name=saved.name,
            order_number=saved.number,
            pickup_time=speech.moment(saved.pickup_at, now),
            total=speech.money(saved.total_cents),
        )
        s.cart = []
        return st.next


# ------------------------------------------------------------------ Person


class AskName(Block):
    async def enter(self, engine, s, st):
        if s.slots.get("name"):
            return st.next
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        if not p.name:
            return "fail"
        s.slots["name"] = p.name
        return st.next


class AskPhone(Block):
    async def enter(self, engine, s, st):
        if s.slots.get("phone"):
            return st.next
        s.slots.pop("phone_candidate", None)
        if s.caller_phone:
            s.slots["phone_mode"] = "caller"
            return engine.ask(s, st.get("caller"))
        s.slots["phone_mode"] = "ask"
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        mode = s.slots.get("phone_mode")
        if p.phone:
            s.slots["phone_candidate"] = normalize_phone(p.phone)
            s.slots["phone_mode"] = "readback"
            engine.ask(s, st.get("readback"), phone=speech.phone(p.phone))
            return "stay"
        if mode == "caller" and p.yes_no is True:
            s.slots["phone"] = normalize_phone(s.caller_phone)
            return st.next
        if mode == "readback" and p.yes_no is True:
            s.slots["phone"] = s.slots["phone_candidate"]
            return st.next
        if mode in ("caller", "readback") and p.yes_no is False:
            s.slots["phone_mode"] = "ask"
            engine.ask(s, st.prompt)
            return "stay"
        return "fail"


# ------------------------------------------------------------------ Reservierung


def _within_hours(engine, when: datetime) -> bool:
    return engine.tenant.is_open(when) and when > engine.now()


class AskDate(Block):
    async def enter(self, engine, s, st):
        pending, s.pending = s.pending, None
        if pending:
            if pending.day:
                s.slots["res_day"] = pending.day
            if pending.clock:
                s.slots["res_clock"] = pending.clock
            if pending.party:
                s.slots["party"] = pending.party
            if pending.day and await self._valid(engine, pending.day):
                return st.next
        s.slots.pop("res_day", None)
        return engine.ask(s, st.prompt)

    async def _valid(self, engine, day) -> bool:
        today = engine.now().date()
        return today <= day <= today + timedelta(
            days=engine.tenant.reservations.max_days_ahead
        ) and bool(engine.tenant.spans_on(day))

    async def handle(self, engine, s, st, p):
        if p.day is None:
            return "fail"
        if not await self._valid(engine, p.day):
            engine.ask(s, st.get("invalid"))
            return "stay"
        s.slots["res_day"] = p.day
        if p.clock:
            s.slots["res_clock"] = p.clock
        return st.next


class AskTime(Block):
    def _try(self, engine, s, clock: time) -> bool:
        when = datetime.combine(s.slots["res_day"], clock, engine.tenant.tz)
        if not _within_hours(engine, when):
            return False
        s.slots["res_at"] = when
        return True

    async def enter(self, engine, s, st):
        clock = s.slots.pop("res_clock", None)
        if clock and self._try(engine, s, clock):
            return st.next
        if clock:
            return engine.ask(s, st.get("closed"))
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        clock = p.clock
        if clock is None and p.number is not None and 1 <= p.number <= 23:
            clock = time(p.number + 12 if p.number <= 9 else p.number)
        if clock is None:
            return "fail"
        if not self._try(engine, s, clock):
            engine.ask(s, st.get("closed"))
            return "stay"
        return st.next


class AskParty(Block):
    async def enter(self, engine, s, st):
        if s.slots.get("party"):
            return st.next
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        party = p.party or p.number
        if not party or not 1 <= party <= 200:
            return "fail"
        s.slots["party"] = party
        return st.next


class Availability(Block):
    async def _free(self, engine, when: datetime, party: int) -> bool:
        rules = engine.tenant.reservations
        taken = await engine.db(
            "reserved_guests", when, when + timedelta(minutes=rules.slot_minutes)
        )
        return taken + party <= rules.max_guests_per_slot

    async def enter(self, engine, s, st):
        party, when = s.slots["party"], s.slots["res_at"]
        if party >= engine.tenant.reservations.group_threshold:
            engine.say(s, st.get("group"))
            return f"flow:{st.get('group_flow')}"
        if await self._free(engine, when, party):
            return st.next
        for offset in (30, -30, 60, -60, 90, -90, 120, -120, 150, 180):
            other = when + timedelta(minutes=offset)
            if _within_hours(engine, other) and await self._free(engine, other, party):
                s.slots["alternative"] = other
                offer = st.get("alternative").format(alternative_time=speech.clock(other))
                return engine.ask(s, st.get("full"), alternative=offer)
        s.slots["alternative"] = None
        s.slots.pop("res_at", None)
        engine.say(s, st.get("full"))
        engine.say(s, st.get("none"))
        return st.get("back")

    async def handle(self, engine, s, st, p):
        if p.yes_no is True and s.slots.get("alternative"):
            s.slots["res_at"] = s.slots["alternative"]
            return st.next
        if p.clock is not None:
            s.slots["res_clock"] = p.clock
            return st.get("back")
        if p.yes_no is False:
            engine.say(s, st.get("none"))
            return st.get("back")
        return "fail"


class SubmitReservation(Block):
    async def enter(self, engine, s, st):
        reservation = Reservation(
            at=s.slots["res_at"],
            party=s.slots["party"],
            name=s.slots["name"],
            phone=s.slots["phone"],
            note=s.allergy_note,
        )
        saved = await engine.db("create_reservation", reservation)
        s.sms_count += await engine.events.reservation_created(saved)
        s.outcome = "reserved"
        engine.say(s, st.get("done"))
        return st.next


# ------------------------------------------------------------------ Storno


class FindBooking(Block):
    async def enter(self, engine, s, st):
        now = engine.now()
        order = await engine.db("find_open_order", s.slots["phone"], now)
        if order:
            s.slots["booking"] = ("order", order)
            text = f"eine Bestellung für {speech.moment(order.pickup_at, now)}"
        else:
            res = await engine.db("find_open_reservation", s.slots["phone"], now)
            if not res:
                engine.say(s, st.get("not_found"))
                return st.get("fallback")
            s.slots["booking"] = ("reservation", res)
            text = f"eine Reservierung {speech.moment(res.at, now)} für {res.party} Personen"
        engine.ask(s, st.get("found"), booking=text)
        return "wait"

    async def handle(self, engine, s, st, p):
        if p.yes_no is None:
            return "fail"
        s.slots["cancel_confirmed"] = p.yes_no
        return st.next


class CancelBooking(Block):
    async def enter(self, engine, s, st):
        kind, booking = s.slots["booking"]
        if not s.slots["cancel_confirmed"]:
            engine.say(s, st.get("kept"))
            return st.next
        if kind == "order" and booking.pickup_at - engine.now() < CANCEL_CUTOFF:
            await engine.ticket(
                s,
                Ticket(
                    kind="callback",
                    text=f"Später Stornowunsch, Bestellnummer {booking.number}",
                    name=booking.name,
                    phone=booking.phone,
                ),
            )
            s.outcome = "ticket_callback"
            engine.say(s, "Die Bestellung ist schon in Arbeit. Der Betrieb ruft Sie zurück.")
            return st.next
        if kind == "order":
            if await engine.db("cancel_order", booking.id):
                s.sms_count += await engine.events.order_cancelled(booking)
        elif await engine.db("cancel_reservation", booking.id):
            s.sms_count += await engine.events.reservation_cancelled(booking)
        s.outcome = "cancelled"
        engine.say(s, st.get("done"))
        return st.next


# ------------------------------------------------------------------ Auskunft, Anliegen


def _find_faq(engine, text: str) -> str | None:
    said = fold(text)
    for entry in engine.tenant.faq:
        if any(re.search(rf"\b{re.escape(fold(k))}", said) for k in entry.keywords):
            return entry.answer
    return None


def _answer(engine, p: Parse) -> str | None:
    said = fold(p.text)
    now = engine.now()
    if re.search(r"oeffnungszeit|geoeffnet|\boffen\b|wann habt|wann haben|bis wann", said):
        day = p.day or now.date()
        spans = engine.tenant.spans_on(day)
        label = speech.day(day, now.date())
        if not spans:
            return f"{label.capitalize()} haben wir geschlossen."
        times = " und ".join(
            f"von {a:%H:%M} bis {b:%H:%M} Uhr".replace(":00", "") for a, b in spans
        )
        return f"{label.capitalize()} haben wir {times} geöffnet."
    asked = p.items or []
    if asked and re.search(r"kostet|kosten|preis|wie teuer", said):
        parts = []
        for mention in asked:
            item = engine.menu.get(mention.item_id)
            if item.variants:
                options = ", ".join(f"{v.name} {speech.money(v.price)}" for v in item.variants)
                parts.append(f"{item.name}: {options}")
            else:
                parts.append(f"{item.name}: {speech.money(item.price)}")
        return ". ".join(parts) + "."
    return _find_faq(engine, p.text)


class FaqBlock(Block):
    async def enter(self, engine, s, st):
        pending, s.pending = s.pending, None
        s.slots["faq_unknown"] = False
        if pending:
            answer = _answer(engine, pending)
            if answer:
                engine.say(s, answer)
                s.outcome = "info" if s.outcome == "abandoned" else s.outcome
                return st.next
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        if s.slots.get("faq_unknown"):
            if p.yes_no is True:
                return f"flow:{st.get('fallback')}"
            if p.yes_no is False:
                return st.next
        answer = _answer(engine, p)
        if answer:
            engine.say(s, answer)
            s.outcome = "info" if s.outcome == "abandoned" else s.outcome
            return st.next
        s.slots["faq_unknown"] = True
        engine.ask(s, st.get("unknown"))
        return "stay"


class FreeText(Block):
    async def enter(self, engine, s, st):
        s.pending = None
        return engine.ask(s, st.prompt)

    async def handle(self, engine, s, st, p):
        if len(p.text) < 3:
            return "fail"
        s.slots["details"] = p.text
        return st.next


class SubmitTicket(Block):
    async def enter(self, engine, s, st):
        kind = st.get("kind", "callback")
        parts = [s.slots.get("details", "")]
        if s.slots.get("party") and kind == "group":
            at = s.slots.get("res_at")
            parts.append(f"Personen: {s.slots['party']}")
            if at:
                parts.append(f"Termin: {at:%d.%m.%Y %H:%M}")
        if s.allergy_note:
            parts.append(f"Allergiehinweis: {s.allergy_note}")
        await engine.ticket(
            s,
            Ticket(
                kind=kind,
                text=" | ".join(p for p in parts if p),
                name=s.slots.get("name", ""),
                phone=s.slots.get("phone") or normalize_phone(s.caller_phone or ""),
            ),
        )
        s.outcome = f"ticket_{kind}"
        engine.say(s, st.get("done"))
        return st.next


class Handover(Block):
    async def enter(self, engine, s, st):
        telephony = engine.tenant.telephony
        if telephony and telephony.handover == "refer" and telephony.refer_target_env:
            target = engine.env.get(telephony.refer_target_env)
            if target:
                s.transfer_to = target
                s.outcome = "transferred"
                engine.finish_with(s, st.get("transfer"))
                return "wait"
        return st.next


BLOCKS: dict[str, Block] = {
    "route": Route(),
    "say": Say(),
    "goto": Goto(),
    "end": End(),
    "confirm": Confirm(),
    "order_gate": OrderGate(),
    "collect_items": CollectItems(),
    "order_size": OrderSize(),
    "pickup_time": PickupTime(),
    "sms_consent": SmsConsent(),
    "submit_order": SubmitOrder(),
    "ask_name": AskName(),
    "ask_phone": AskPhone(),
    "ask_date": AskDate(),
    "ask_time": AskTime(),
    "ask_party": AskParty(),
    "availability": Availability(),
    "submit_reservation": SubmitReservation(),
    "find_booking": FindBooking(),
    "cancel_booking": CancelBooking(),
    "faq": FaqBlock(),
    "free_text": FreeText(),
    "submit_ticket": SubmitTicket(),
    "handover": Handover(),
}
