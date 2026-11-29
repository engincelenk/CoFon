"""Werte so formulieren, dass die Sprachausgabe sie sauber vorliest."""

from __future__ import annotations

from datetime import date, datetime

from cofon.models import OrderLine

WEEKDAY_NAMES = (
    "Montag",
    "Dienstag",
    "Mittwoch",
    "Donnerstag",
    "Freitag",
    "Samstag",
    "Sonntag",
)
MONTH_NAMES = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)


def money(cents: int) -> str:
    euros, rest = divmod(cents, 100)
    return f"{euros} Euro {rest}" if rest else f"{euros} Euro"


def clock(when: datetime) -> str:
    if when.minute == 0:
        return f"um {when.hour} Uhr"
    return f"um {when.hour} Uhr {when.minute}"


def day(value: date, today: date) -> str:
    delta = (value - today).days
    if delta == 0:
        return "heute"
    if delta == 1:
        return "morgen"
    return f"am {WEEKDAY_NAMES[value.weekday()]}, dem {value.day}. {MONTH_NAMES[value.month - 1]}"


def moment(when: datetime, now: datetime) -> str:
    # Mit Tag, damit "für heute um 13 Uhr" statt "für um 13 Uhr" gesprochen wird.
    return f"{day(when.date(), now.date())} {clock(when)}"


def phone(number: str) -> str:
    digits = number.replace("+", "plus ")
    # Ziffern einzeln, in Dreiergruppen, damit man mithören kann.
    plain = [c for c in digits if c.isdigit()]
    groups = [" ".join(plain[i : i + 3]) for i in range(0, len(plain), 3)]
    prefix = "plus " if number.startswith("+") else ""
    return prefix + ", ".join(groups)


def line(item: OrderLine) -> str:
    text = f"{item.qty} mal {item.name}"
    if item.variant:
        text += f" {item.variant}"
    if item.extras:
        text += " mit " + " und ".join(item.extras)
    if item.removed:
        text += " ohne " + " und ".join(item.removed)
    return text


def cart(lines: list[OrderLine]) -> str:
    return ", ".join(line(item) for item in lines)
