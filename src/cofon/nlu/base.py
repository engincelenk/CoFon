"""Ergebnis der Inhaltserkennung und Schnittstelle für Erkenner."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Protocol

from cofon.config import Menu


@dataclass
class ItemMention:
    item_id: str
    qty: int = 1
    variant_id: str | None = None
    extras: list[str] = field(default_factory=list)  # Extra-ids
    removed: list[str] = field(default_factory=list)  # Namen
    refers: bool = False  # "den Dürüm ...": meint etwas schon Bestelltes


@dataclass
class Parse:
    text: str = ""
    intent: str | None = None
    yes_no: bool | None = None
    items: list[ItemMention] = field(default_factory=list)
    remove_items: list[str] = field(default_factory=list)  # Gericht-ids
    done: bool = False
    clock: time | None = None
    in_minutes: int | None = None
    asap: bool = False
    day: date | None = None
    number: int | None = None
    party: int | None = None
    asked: list[ItemMention] = field(default_factory=list)  # Frage zu Gerichten
    allergen_question: bool = False
    replace_item: str | None = None  # "X statt Y": Y
    set_qty: int | None = None  # "nur einen"
    too_many: bool = False
    changes_detail: bool = False  # "ohne ... / mit ..." ohne Gericht
    phone: str | None = None
    name: str | None = None
    allergy: bool = False
    emergency: bool = False
    llm_in: int = 0
    llm_out: int = 0


class Nlu(Protocol):
    async def parse(self, text: str, expect: str, menu: Menu, now: datetime) -> Parse: ...
