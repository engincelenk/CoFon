"""Deterministischer Zustandsautomat über den Flows eines Mandanten."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from cofon import speech
from cofon.config import Flow, State, TenantBundle
from cofon.engine.blocks import BLOCKS
from cofon.models import CallRecord, NoOutputs, OrderLine, Outputs, Store, Ticket
from cofon.nlu.base import Nlu, Parse
from cofon.nlu.rules import RuleNlu, fold

log = logging.getLogger("cofon.engine")

# Gilt immer und ist absichtlich nicht per YAML änderbar (Art. 50 KI-VO).
AI_DISCLOSURE = "Hier spricht der digitale Assistent. Ich bin eine künstliche Intelligenz."
EMERGENCY_TEXT = (
    "Bei Lebensgefahr legen Sie bitte auf und wählen Sie sofort die 112. "
    "Den ärztlichen Bereitschaftsdienst erreichen Sie unter 116 117."
)
ALLERGY_TEXT = (
    "Ich habe den Allergiehinweis notiert. Ob ein Gericht für Sie geeignet ist, kann ich nicht "
    "zusagen. Bitte sprechen Sie das bei Abholung oder mit dem Team ab."
)

MAX_FAILURES = 3
MAX_TURNS = 80
_MAX_AUTO_STEPS = 25
# In diesen Blöcken darf freier Text keine globalen Befehle auslösen.
_FREE_BLOCKS = {"free_text", "ask_name"}
_ABORT = re.compile(r"\babbrechen\b|doch nichts bestellen")
# Verabschiedung beendet nur, wenn nichts Ungespeichertes offen ist.
_GOODBYE = re.compile(r"\b(auflegen|auf wiederhoeren|tschuess)\b")
_REPEAT = re.compile(r"wie bitte|nochmal|wiederholen|noch einmal sagen")


@dataclass
class Reply:
    says: list[str]
    done: bool = False
    transfer_to: str | None = None

    @property
    def text(self) -> str:
        return " ".join(self.says)


@dataclass
class Session:
    caller_phone: str | None
    started_at: datetime
    flow_id: str = "router"
    state_id: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    cart: list[OrderLine] = field(default_factory=list)
    pending: Parse | None = None
    out: list[str] = field(default_factory=list)
    last_question: str = ""
    failures: int = 0
    turns: int = 0
    done: bool = False
    transfer_to: str | None = None
    outcome: str = "abandoned"
    allergy_note: str = ""
    sms_count: int = 0
    llm_in: int = 0
    llm_out: int = 0
    recorded: bool = False
    emergency_reported: bool = False


class DialogEngine:
    def __init__(
        self,
        bundle: TenantBundle,
        store: Store,
        outputs: Outputs | None = None,
        nlu: Nlu | None = None,
        clock: Callable[[], datetime] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.bundle = bundle
        self.tenant = bundle.tenant
        self.menu = bundle.menu
        self.store = store
        self.outputs = outputs or NoOutputs()
        self.nlu = nlu or RuleNlu()
        self._clock = clock or (lambda: datetime.now(self.tenant.tz))
        self.env = env or {}

    def now(self) -> datetime:
        return self._clock().astimezone(self.tenant.tz)

    async def db(self, method: str, *args: Any) -> Any:
        # Datenbankzugriffe blockieren, deshalb außerhalb der Ereignisschleife.
        return await asyncio.to_thread(getattr(self.store, method), *args)

    # ------------------------------------------------------------ Ablauf

    def flow(self, session: Session) -> Flow:
        return self.bundle.flows[session.flow_id]

    def state(self, session: Session) -> State:
        return self.flow(session).states[session.state_id]

    async def start(self, caller_phone: str | None = None) -> tuple[Session, Reply]:
        session = Session(caller_phone=caller_phone, started_at=self.now())
        session.out = [self.tenant.greeting, AI_DISCLOSURE]
        await self._goto(session, "flow:router")
        return session, self._reply(session)

    async def handle(self, session: Session, utterance: str) -> Reply:
        if session.done:
            return Reply([], done=True)
        session.out = []
        session.turns += 1
        if session.turns > MAX_TURNS:
            self.finish_with(session, "Ich beende das Gespräch jetzt. Auf Wiederhören!")
            return self._reply(session)

        text = utterance.strip()[:500]
        if not text:
            await self._fail(session)
            return self._reply(session)

        block = self.state(session).block
        parse = await self.nlu.parse(text, self._expect(block), self.menu, self.now())
        session.llm_in += parse.llm_in
        session.llm_out += parse.llm_out
        folded = fold(text)

        if parse.emergency:
            # Erst der Hinweis; die Meldung darf ihn nie verhindern.
            session.out.append(EMERGENCY_TEXT)
            await self._report_emergency(session, text)
        if parse.allergy:
            first = not session.allergy_note
            session.allergy_note = f"{session.allergy_note} {text}".strip()[:500]
            if first:
                session.out.append(ALLERGY_TEXT)

        if block not in _FREE_BLOCKS:
            if _ABORT.search(folded) or (_GOODBYE.search(folded) and not session.cart):
                self.finish_with(session, "Alles klar. Auf Wiederhören!")
                return self._reply(session)
            if _GOODBYE.search(folded):
                parse.done = True
            if _REPEAT.search(folded) and not parse.items:
                session.out.append(session.last_question)
                return self._reply(session)
            if parse.intent == "change" and block == "collect_items" and not session.cart:
                session.pending = parse
                await self._goto(session, "flow:change")
                return self._reply(session)
            if parse.intent == "human" and block != "route" and session.flow_id != "handover":
                await self._goto(session, "flow:handover")
                return self._reply(session)

        only_warning = (parse.allergy or parse.emergency) and not (
            parse.items
            or parse.remove_items
            or parse.done
            or parse.yes_no is not None
            or parse.asked
            or parse.allergen_question
        )
        if only_warning and block not in _FREE_BLOCKS:
            session.out.append(session.last_question)
            return self._reply(session)

        target = await BLOCKS[block].handle(self, session, self.state(session), parse)
        if target == "fail":
            await self._fail(session)
        elif target == "stay":
            session.failures = 0
        elif target is not None:
            session.failures = 0
            await self._goto(session, target)
        return self._reply(session)

    @staticmethod
    def _expect(block: str) -> str:
        return {
            "collect_items": "items",
            "confirm": "yes_no",
            "route": "intent",
            "ask_name": "name",
            "pickup_time": "time",
            "ask_time": "time",
        }.get(block, "any")

    async def _fail(self, session: Session) -> None:
        session.failures += 1
        if session.failures >= MAX_FAILURES:
            session.failures = 0
            if session.flow_id != "handover" and "handover" in self.tenant.flows:
                session.out.append("Ich habe Sie leider nicht verstanden.")
                await self._goto(session, "flow:handover")
            else:
                self.finish_with(
                    session, "Bitte versuchen Sie es später noch einmal. Auf Wiederhören!"
                )
            return
        if not session.out:
            session.out.append("Das habe ich nicht verstanden.")
        if session.last_question and session.last_question not in session.out:
            session.out.append(session.last_question)

    async def _goto(self, session: Session, target: str | None) -> None:
        for _ in range(_MAX_AUTO_STEPS):
            if session.done:
                return
            if target is None or (target == "end" and "end" not in self.flow(session).states):
                self.finish_with(session, "Auf Wiederhören!")
                return
            if target.startswith("flow:"):
                flow_id = target.removeprefix("flow:")
                if flow_id != "router" and flow_id not in self.tenant.flows:
                    flow_id = "handover" if "handover" in self.tenant.flows else "router"
                session.flow_id = flow_id
                session.state_id = self.bundle.flows[flow_id].start
            else:
                session.state_id = target
            state = self.state(session)
            target = await BLOCKS[state.block].enter(self, session, state)
            if target == "wait":
                return
        raise RuntimeError(f"Flow {session.flow_id} läuft ohne Eingabe im Kreis")

    # ------------------------------------------------------------ Hilfen für Blöcke

    def say(self, session: Session, template: str, **values: Any) -> None:
        if template:
            session.out.append(_format(template, tenant_name=self.tenant.name, **values))

    def ask(self, session: Session, template: str, **values: Any) -> str:
        question = _format(template, tenant_name=self.tenant.name, **values)
        session.out.append(question)
        session.last_question = question
        return "wait"

    async def ticket(self, session: Session, ticket: Ticket) -> None:
        await self.db("create_ticket", ticket, self.outputs.ticket_created)

    async def rescue(self, session: Session) -> bool:
        """Bei Störung oder Zeitende: Rückruf mit allem bisher Gesagten anlegen."""
        phone = session.slots.get("phone") or session.caller_phone
        if not phone:
            return False
        text = "Gespräch nicht abgeschlossen."
        if session.cart:
            text += f" Angefangene Bestellung: {speech.cart(session.cart)}"
        try:
            await self.ticket(
                session,
                Ticket(kind="callback", text=text, name=session.slots.get("name", ""), phone=phone),
            )
        except Exception as exc:
            log.error(
                "rescue_failed",
                extra={"tenant": self.tenant.id, "error": type(exc).__name__},
            )
            return False
        return True

    async def _report_emergency(self, session: Session, text: str) -> None:
        if session.emergency_reported:
            return
        session.emergency_reported = True
        try:
            await self.ticket(
                session, Ticket(kind="emergency", text=text, phone=session.caller_phone or "")
            )
        except Exception as exc:
            session.emergency_reported = False
            log.error(
                "emergency_report_failed",
                extra={"tenant": self.tenant.id, "error": type(exc).__name__},
            )

    def state_text(self, flow_id: str, state_id: str, key: str) -> str:
        return self.bundle.flows[flow_id].states[state_id].get(key, "")

    def finish_with(self, session: Session, text: str) -> None:
        self.say(session, text)
        session.done = True

    def _reply(self, session: Session) -> Reply:
        return Reply(list(session.out), session.done, session.transfer_to)

    async def finish(self, session: Session) -> CallRecord | None:
        """Beim Auflegen genau einmal aufrufen: speichert nur technische Anrufdaten."""
        if session.recorded:
            return None
        session.recorded = True
        await self._save_unfinished(session)
        session.done = True
        # In UTC rechnen, sonst stimmt die Dauer bei der Zeitumstellung nicht.
        elapsed = self.now().astimezone(UTC) - session.started_at.astimezone(UTC)
        seconds = max(0, int(elapsed.total_seconds()))
        rates = self.tenant.rates
        euros = (
            seconds
            / 60
            * (rates.telephony_per_minute + rates.stt_per_minute + rates.tts_per_minute)
            + session.llm_in / 1e6 * rates.llm_per_million_input_tokens
            + session.llm_out / 1e6 * rates.llm_per_million_output_tokens
        )
        # SMS-Kosten bucht der Worker bei der Zustellung.
        record = CallRecord(
            started_at=session.started_at,
            duration_s=seconds,
            outcome=session.outcome,
            sms_count=0,
            llm_in=session.llm_in,
            llm_out=session.llm_out,
            cost_cents=round(euros * 100, 3),
        )
        await self.db("record_call", record)
        return record

    async def _save_unfinished(self, session: Session) -> None:
        """Wer bei der letzten Nebenfrage auflegt, verliert seine Bestellung nicht."""
        if session.done or not session.state_id:
            return
        if self.state(session).block != "sms_consent" or not session.cart:
            return
        if "pickup_at" not in session.slots or session.flow_id != "order_pickup":
            return
        session.slots["sms_consent"] = False
        session.out = []
        await self._goto(session, self.state(session).next)


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


def _format(template: str, **values: Any) -> str:
    return template.format_map(_Blank(values))
