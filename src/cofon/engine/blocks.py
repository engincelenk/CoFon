"""Bausteine für Flow-Zustände.

``enter`` liefert "wait" (Frage gestellt) oder das nächste Ziel.
``handle`` liefert ein Ziel, "stay" (verstanden, bleibt), "fail" oder None.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING

from cofon import speech
from cofon.config import MenuItem, State
from cofon.models import Order, OrderLine, Reservation, Ticket, cart_total
from cofon.nlu.base import ItemMention, Parse
from cofon.nlu.rules import fold, parse_name

if TYPE_CHECKING:
    from cofon.engine.core import DialogEngine, Session

CANCEL_CUTOFF = timedelta(minutes=10)
MAX_PREORDER_DAYS = 7


class Block:
    async def enter(self, engine: DialogEngine, s: Session, st: State) -> str | None:
        return engine.ask(s, st.prompt)

    async def handle(self, engine: DialogEngine, s: Session, st: State, p: Parse) -> str | None:
        return "fail"


def normalize_phone(number: str) -> str:
    plain = re.sub(r"[^\d+]", "", number.replace("(0)", ""))
    if plain.startswith("00"):
        return "+" + plain[2:]
    if plain.startswith("0"):
        return "+49" + plain[1:]
    return plain


def is_mobile(number: str) -> bool:
    return bool(re.match(r"\+49(15|16|17)|\+43(6)|\+41(7)", number))


def is_caller(s: Session, number: str) -> bool:
    return bool(s.caller_phone) and normalize_phone(s.caller_phone) == number


# ------------------------------------------------------------------ Allgemein


class Route(Block):
    async def enter(self, engine, s, st):
        again = s.slots.get("routed")
        return engine.ask(s, st.get("again") if again else st.prompt)

    async def handle(self, engine, s, st, p):
        routes: dict = st.get("routes", {})
        intent = p.intent
        if p.asked or p.allergen_question:
            intent = "info"
        elif p.items and intent in (None, "order", "info"):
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
        order_flow = st.get("on_no") == "items"
        if order_flow and (
            p.items or p.remove_items or p.replace_item or p.set_qty or p.changes_detail
        ):
            s.pending = p
            return st.get("on_no")
        if not order_flow and (correction := self._correct(engine, s, p)):
            return correction
        if p.yes_no is True:
            return st.next
        if p.yes_no is False:
            s.slots["changing"] = True
            if st.get("on_no") == "date":
                s.slots.pop("res_at", None)
            return st.get("on_no")
        return "fail"

    def _correct(self, engine, s, p) -> str | None:
        """ "Nein, wir sind sechs" / "lieber um acht" / "auf den Namen Muster"."""
        if "res_at" not in s.slots:
            return None
        name = re.search(r"namen\s+(.+)$", p.text, flags=re.IGNORECASE)
        if name and (parsed := parse_name(name.group(1))):
            s.slots["name"] = parsed
            return "confirm"
        party = p.party
        if party is None and p.clock is None and p.yes_no is False:
            party = p.number
        if not (party or p.clock or p.day):
            return None
        if party:
            s.slots["party"] = party
        at = s.slots["res_at"]
        day = p.day or at.date()
        clock = p.clock or at.timetz().replace(tzinfo=None)
        wanted = datetime.combine(day, clock, engine.tenant.tz)
        if not _within_hours(engine, wanted):
            return "date"
        s.slots["res_day"], s.slots["res_at"] = day, wanted
        return "availability"


# ------------------------------------------------------------------ Bestellung


class OrderGate(Block):
    async def enter(self, engine, s, st):
        now = engine.now()
        live = await engine.db("live_state", now)
        if live.paused_until and live.paused_until > now:
            engine.say(s, st.get("paused"))
            return "flow:handover"
        s.slots.pop("pickup_floor", None)
        existing, _ = await _bookings(engine, s)
        if existing and "replaces_order" not in s.slots:
            engine.say(s, st.get("existing"), pickup_time=speech.moment(existing.pickup_at, now))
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
        if pending and (
            pending.items
            or pending.remove_items
            or pending.replace_item
            or pending.set_qty
            or pending.changes_detail
            or pending.too_many
        ):
            result = await self.handle(engine, s, st, pending)
            if result in ("stay", "fail", None):
                return "wait"
            return result
        if s.slots.pop("changing", False):
            return engine.ask(s, st.get("change"))
        return engine.ask(s, st.get("more") if s.cart else st.prompt)

    async def handle(self, engine, s, st, p):
        queue: list[ItemMention] = s.slots.setdefault("variant_queue", [])

        if p.too_many:
            engine.say(s, "So große Mengen nehme ich nicht auf. Der Betrieb ruft Sie zurück.")
            return "flow:handover"
        if p.asked or p.allergen_question:
            engine.say(s, _answer(engine, p) or st.get("unknown_question"))
            return self._after(engine, s, st, "")
        if queue:
            return await self._choose_variant(engine, s, st, p, queue)
        if p.remove_items:
            return self._remove(engine, s, st, p)
        if p.replace_item:
            old = [line for line in s.cart if line.item_id == p.replace_item]
            if old and p.items:
                s.cart = [line for line in s.cart if line.item_id != p.replace_item]
                if len(p.items) == 1 and p.items[0].qty == 1:
                    p.items[0].qty = old[0].qty
            return await self._add_items(engine, s, st, p.items)
        if p.set_qty and s.cart:
            line = next(
                (x for x in reversed(s.cart) if any(m.item_id == x.item_id for m in p.items)),
                s.cart[-1],
            )
            line.qty = p.set_qty
            return self._after(engine, s, st, f"Geändert: {speech.line(line)}.")
        if p.items:
            changed = self._modify(engine, s, p)
            if changed:
                return self._after(engine, s, st, f"Geändert: {changed}.")
            return await self._add_items(engine, s, st, p.items)
        if p.changes_detail and s.cart:
            changed = self._detail(engine, s.cart[-1], fold(p.text))
            if changed:
                return self._after(engine, s, st, f"Geändert: {changed}.")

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

    async def _choose_variant(self, engine, s, st, p, queue):
        waiting = queue[0]
        item = engine.menu.get(waiting.item_id)
        others = [m for m in p.items if m.item_id != item.id]
        same = [m for m in p.items if m.item_id == item.id and m.variant_id]
        chosen = same[0].variant_id if same else None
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
            if others:
                return await self._add_items(engine, s, st, others)
            return "fail"
        queue.pop(0)
        if len(same) > 1:
            lines = [_line_for(item, m) for m in same]
        else:
            waiting.variant_id = chosen
            lines = [_line_for(item, waiting)]
        for line in lines:
            _add(s, line)
        ack = f"Notiert: {speech.cart(lines)}."
        if others:  # "groß und noch eine Cola"
            engine.say(s, ack)
            return await self._add_items(engine, s, st, others)
        return self._after(engine, s, st, ack)

    def _remove(self, engine, s, st, p):
        def hit(line: OrderLine) -> bool:
            return any(
                line.item_id == m.item_id and m.variant_id in (None, line.variant_id)
                for m in p.items
            ) or (not p.items and line.item_id in p.remove_items)

        removed = [line for line in s.cart if hit(line)]
        if not removed:
            engine.say(s, "Das steht nicht auf der Bestellung.")
            return "fail"
        s.cart = [line for line in s.cart if not hit(line)]
        names = " und ".join(sorted({f"{line.name} {line.variant}".strip() for line in removed}))
        return self._after(engine, s, st, f"Ich habe {names} gestrichen.")

    def _modify(self, engine, s, p) -> str:
        """ "Den Dürüm ohne Zwiebeln" ändert die Position, statt eine neue anzulegen."""
        if len(p.items) != 1:
            return ""
        mention = p.items[0]
        if not mention.refers or not (mention.removed or mention.extras):
            return ""
        line = next(
            (
                x
                for x in reversed(s.cart)
                if x.item_id == mention.item_id and mention.variant_id in (None, x.variant_id)
            ),
            None,
        )
        if line is None:
            return ""
        item = engine.menu.get(line.item_id)
        names = [x.name for x in item.extras if x.id in mention.extras]
        return self._apply(item, line, mention.removed, names)

    def _detail(self, engine, line: OrderLine, said: str) -> str:
        """ "Ohne Zwiebeln bitte" bezieht sich auf das zuletzt Genannte."""
        item = engine.menu.get(line.item_id)
        without = " ".join(re.findall(r"\bohne\s+((?:\w+(?:\s+und\s+)?)+)", said))
        removed = [n for n in item.removable if fold(n).rstrip("n") in without]
        rest = re.sub(r"\bohne\s+\w+(\s+und\s+\w+)?", " ", said)
        extras = [
            x.name
            for x in item.extras
            if any(re.search(rf"\b{re.escape(fold(t))}", rest) for t in [x.name, *x.synonyms])
        ]
        if not removed and not extras:
            return ""
        return self._apply(item, line, removed, extras)

    def _apply(self, item: MenuItem, line: OrderLine, removed, extras) -> str:
        line.removed = list(dict.fromkeys([*line.removed, *removed]))
        for extra in item.extras:
            if extra.name in extras and extra.name not in line.extras:
                line.extras.append(extra.name)
                line.unit_cents += extra.price
        return speech.line(line)

    async def _add_items(self, engine, s, st, mentions):
        queue: list[ItemMention] = s.slots["variant_queue"]
        live = await engine.db("live_state", engine.now())
        added: list[OrderLine] = []
        for mention in mentions:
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
            added.append(line)
        return self._after(engine, s, st, f"Notiert: {speech.cart(added)}." if added else "")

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
            engine.ask(s, st.get("more") if s.cart else st.prompt)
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
        live = await engine.db("live_state", now)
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
        if wanted.date() > now.date() + timedelta(days=MAX_PREORDER_DAYS):
            engine.ask(s, st.get("closed"))
            return "stay"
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
        if "replaces_order" in s.slots or "replaces_reservation" in s.slots:
            return st.next  # beim Ändern gilt die frühere Antwort
        phone = s.slots.get("phone", "")
        # Nie an eine bloß genannte Nummer senden.
        if (
            not engine.tenant.notifications.guest_sms_confirmation
            or not is_mobile(phone)
            or not is_caller(s, phone)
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
        replaces = s.slots.pop("replaces_order", "")
        count = await engine.db("count_orders_by_phone", s.slots["phone"], midnight)
        if not replaces and count >= engine.tenant.orders.max_orders_per_phone_per_day:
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
            engine.finish_with(s, engine.state_text("order_pickup", "check", "limit"))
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
        if replaces:
            saved = await engine.db("change_order", replaces, order, engine.outputs.order_changed)
            if saved is None:
                engine.say(s, "Die alte Bestellung ist nicht mehr offen.")
                return "flow:handover"
        else:
            saved = await engine.db("create_order", order, engine.outputs.order_created)
        s.outcome = "changed" if replaces else "ordered"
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
    async def _free(self, engine, s, when: datetime, party: int) -> bool:
        rules = engine.tenant.reservations
        taken = await engine.db(
            "reserved_guests",
            when,
            when + timedelta(minutes=rules.slot_minutes),
            s.slots.get("replaces_reservation", ""),
        )
        return taken + party <= rules.max_guests_per_slot

    async def enter(self, engine, s, st):
        party, when = s.slots["party"], s.slots["res_at"]
        if party >= engine.tenant.reservations.group_threshold:
            engine.say(s, st.get("group"))
            return f"flow:{st.get('group_flow')}"
        if await self._free(engine, s, when, party):
            return st.next
        for offset in (30, -30, 60, -60, 90, -90, 120, -120, 150, 180):
            other = when + timedelta(minutes=offset)
            if _within_hours(engine, other) and await self._free(engine, s, other, party):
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
        replaces = s.slots.get("replaces_reservation", "")
        reservation = Reservation(
            at=s.slots["res_at"],
            party=s.slots["party"],
            name=s.slots["name"],
            phone=s.slots["phone"],
            note=s.allergy_note,
            sms_consent=s.slots.get("sms_consent", False),
        )
        planner = (
            engine.outputs.reservation_changed if replaces else engine.outputs.reservation_created
        )
        saved = await engine.db(
            "create_reservation",
            reservation,
            planner,
            engine.tenant.reservations.max_guests_per_slot,
            replaces,
        )
        if saved is None:
            # Inzwischen vergeben (zweiter Anruf zur gleichen Zeit).
            engine.say(s, st.get("taken"))
            s.slots.pop("res_at", None)
            return st.get("back")
        s.slots.pop("replaces_reservation", None)
        s.outcome = "changed" if replaces else "reserved"
        engine.say(s, st.get("done"))
        return st.next


# ------------------------------------------------------------------ Storno, Ändern, Status


async def _bookings(engine, s) -> tuple:
    """Nur die Nummer, von der angerufen wird, zeigt eigene Buchungen."""
    if not s.caller_phone:
        return None, None
    phone, now = normalize_phone(s.caller_phone), engine.now()
    return (
        await engine.db("find_open_order", phone, now),
        await engine.db("find_open_reservation", phone, now),
    )


class FindBooking(Block):
    async def enter(self, engine, s, st):
        pending, s.pending = s.pending, None
        said = fold(pending.text) if pending else ""
        order, reservation = await _bookings(engine, s)
        if "reservier" in said or "tisch" in said:
            order = None if reservation else order
        elif "bestell" in said:
            reservation = None if order else reservation
        if not order and not reservation:
            engine.say(s, st.get("not_found"))
            return st.get("fallback")
        s.slots["found"] = (order, reservation)
        if order and reservation:
            s.slots["booking"] = None
            return engine.ask(s, st.get("which"))
        return self._offer(
            engine, s, st, ("order", order) if order else ("reservation", reservation)
        )

    def _offer(self, engine, s, st, booking):
        kind, value = booking
        now = engine.now()
        if kind == "order":
            text = f"eine Bestellung für {speech.moment(value.pickup_at, now)}"
        else:
            text = f"eine Reservierung {speech.moment(value.at, now)} für {value.party} Personen"
        s.slots["booking"] = booking
        return engine.ask(s, st.get("found"), booking=text)

    async def handle(self, engine, s, st, p):
        if s.slots.get("booking") is None:
            said = fold(p.text)
            order, reservation = s.slots["found"]
            if "reservier" in said or "tisch" in said:
                self._offer(engine, s, st, ("reservation", reservation))
                return "stay"
            if "bestell" in said or "essen" in said:
                self._offer(engine, s, st, ("order", order))
                return "stay"
            return "fail"
        if p.yes_no is None:
            return "fail"
        s.slots["confirmed"] = p.yes_no
        return st.next


async def _too_late(engine, s, order) -> bool:
    if order.pickup_at - engine.now() >= CANCEL_CUTOFF:
        return False
    await engine.ticket(
        s,
        Ticket(
            kind="callback",
            text=f"Später Storno- oder Änderungswunsch, Bestellnummer {order.number}",
            name=order.name,
            phone=order.phone,
        ),
    )
    s.outcome = "ticket_callback"
    engine.say(s, "Die Bestellung ist schon in Arbeit. Der Betrieb ruft Sie zurück.")
    return True


class CancelBooking(Block):
    async def enter(self, engine, s, st):
        kind, booking = s.slots["booking"]
        if not s.slots["confirmed"]:
            engine.say(s, st.get("kept"))
            return st.next
        if kind == "order":
            if await _too_late(engine, s, booking):
                return st.next
            await engine.db("cancel_order", booking.id, engine.outputs.order_cancelled)
        else:
            await engine.db("cancel_reservation", booking.id, engine.outputs.reservation_cancelled)
        s.outcome = "cancelled"
        engine.say(s, st.get("done"))
        return st.next


class ChangeBooking(Block):
    """Übernimmt die alte Buchung und führt zurück in den passenden Ablauf."""

    async def enter(self, engine, s, st):
        kind, booking = s.slots["booking"]
        if not s.slots["confirmed"]:
            engine.say(s, st.get("kept"))
            return st.next
        s.slots["name"], s.slots["phone"] = booking.name, booking.phone
        s.slots["sms_consent"] = booking.sms_consent
        s.allergy_note = s.allergy_note or booking.note
        if kind == "order":
            if await _too_late(engine, s, booking):
                return st.next
            s.cart = [replace(line) for line in booking.lines]
            s.slots["replaces_order"] = booking.id
            s.slots["changing"] = True
            s.flow_id = "order_pickup"
            return "items"
        s.slots["replaces_reservation"] = booking.id
        s.slots["party"] = booking.party
        s.flow_id = "reservation"
        return "date"


class OrderStatus(Block):
    async def enter(self, engine, s, st):
        s.pending = None
        order, _ = await _bookings(engine, s)
        if not order:
            engine.say(s, st.get("not_found"))
            return st.get("fallback")
        engine.say(
            s,
            st.get("found"),
            order_number=order.number,
            pickup_time=speech.moment(order.pickup_at, engine.now()),
        )
        s.outcome = "info" if s.outcome == "abandoned" else s.outcome
        return st.next


# ------------------------------------------------------------------ Auskunft, Anliegen


def _find_faq(engine, text: str) -> str | None:
    said = fold(text)
    for entry in engine.tenant.faq:
        if any(re.search(rf"\b{re.escape(fold(k))}", said) for k in entry.keywords):
            return entry.answer
    return None


ALLERGEN_ANSWER = (
    "Zu Allergenen gebe ich keine Auskunft. Bitte fragen Sie das Team oder bei der Abholung."
)


def _hours(engine, day) -> str:
    spans = engine.tenant.spans_on(day)
    label = speech.day(day, engine.now().date())
    if not spans:
        return f"{label.capitalize()} haben wir geschlossen."
    times = " und ".join(f"von {a:%H:%M} bis {b:%H:%M} Uhr".replace(":00", "") for a, b in spans)
    return f"{label.capitalize()} haben wir {times} geöffnet."


def _answer(engine, p: Parse) -> str | None:
    said = fold(p.text)
    now = engine.now()
    if p.allergen_question:
        return ALLERGEN_ANSWER
    if re.search(
        r"oeffnungszeit|geoeffnet|\boffen\b|wann habt|wann haben|bis wann"
        r"|noch auf\b|habt ihr auf\b",
        said,
    ) or (p.day and re.search(r"\bauf\b|\boffen\b|^und\b", said)):
        return _hours(engine, p.day or now.date())
    asked = p.asked or p.items
    if asked and re.search(r"kostet|kosten|preis|wie teuer|was macht", said):
        parts = []
        for mention in asked:
            item = engine.menu.get(mention.item_id)
            if item.variants:
                options = ", ".join(f"{v.name} {speech.money(v.price)}" for v in item.variants)
                parts.append(f"{item.name}: {options}")
            else:
                parts.append(f"{item.name}: {speech.money(item.price)}")
        return ". ".join(parts) + "."
    if re.search(r"wartezeit|wie lange (dauert|muss)", said):
        return f"Im Moment rechnen wir mit etwa {engine.tenant.orders.base_wait_minutes} Minuten."
    if re.search(r"was habt ihr|was gibt es|auf der karte|speisekarte", said):
        names = ", ".join(i.name for i in engine.menu.items)
        return f"Auf der Karte stehen: {names}."
    if p.asked:
        names = " und ".join(engine.menu.get(m.item_id).name for m in p.asked)
        return f"Ja, {names} haben wir."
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
        if s.cart:  # beim Abbruch oder Rückruf geht nichts verloren
            parts.append(f"Angefangene Bestellung: {speech.cart(s.cart)}")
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
    "change_booking": ChangeBooking(),
    "order_status": OrderStatus(),
    "faq": FaqBlock(),
    "free_text": FreeText(),
    "submit_ticket": SubmitTicket(),
    "handover": Handover(),
}
