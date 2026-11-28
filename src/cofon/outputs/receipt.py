"""Bon-Texte für den Küchendrucker (reiner Text, feste Breite)."""

from __future__ import annotations

import textwrap

from cofon import speech
from cofon.models import Order, Reservation

_ASCII = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss", "€": "EUR"}
)


def to_printable(text: str, umlauts: bool) -> str:
    if umlauts:
        return text
    return text.translate(_ASCII).encode("ascii", "replace").decode()


def _euro(cents: int) -> str:
    return f"{cents // 100},{cents % 100:02d}"


def _wrap(text: str, width: int, indent: str = "") -> list[str]:
    return textwrap.wrap(text, width, initial_indent=indent, subsequent_indent=indent) or [""]


def _row(left: str, right: str, width: int) -> list[str]:
    space = width - len(right) - 1
    lines = _wrap(left, space)
    return [*lines[:-1], f"{lines[-1]:<{space}} {right}"]


def _frame(title: str, width: int) -> list[str]:
    return ["=" * width, title.center(width), "=" * width]


def order(tenant_name: str, value: Order, width: int = 48, cancelled: bool = False) -> str:
    title = f"STORNO Nr. {value.number}" if cancelled else f"BESTELLUNG Nr. {value.number}"
    lines = _frame(title, width)
    lines.append(f"ABHOLUNG: {value.pickup_at:%H:%M} Uhr ({value.pickup_at:%d.%m.})")
    lines.append(f"Name: {value.name}")
    lines.append(f"Tel.: {value.phone}")
    lines.append("-" * width)
    for item in value.lines:
        text = f"{item.qty} x {item.name}"
        if item.variant:
            text += f" {item.variant}"
        lines += _row(text, _euro(item.total_cents), width)
        for extra in item.extras:
            lines += _wrap(f"+ {extra}", width, "    ")
        for removed in item.removed:
            lines += _wrap(f"OHNE {removed}", width, "    ")
    lines.append("-" * width)
    lines += _row("SUMME EUR (zahlt bei Abholung)", _euro(value.total_cents), width)
    if value.note:
        lines.append("!" * width)
        lines += _wrap(f"ALLERGIE-HINWEIS: {value.note}", width)
        lines.append("!" * width)
    if value.needs_callback:
        lines += _wrap("GROSSE BESTELLUNG - bitte zurückrufen und bestätigen.", width)
    if value.created_at:
        lines.append(f"Angenommen {value.created_at:%d.%m.%Y %H:%M}")
    lines.append(tenant_name.center(width).rstrip())
    return "\n".join(lines) + "\n"


def reservation(value: Reservation, width: int = 48, cancelled: bool = False) -> str:
    title = "STORNO RESERVIERUNG" if cancelled else "RESERVIERUNG"
    lines = _frame(title, width)
    lines.append(f"{speech.WEEKDAY_NAMES[value.at.weekday()]}, {value.at:%d.%m.%Y %H:%M} Uhr")
    lines.append(f"Personen: {value.party}")
    lines.append(f"Name: {value.name}")
    lines.append(f"Tel.: {value.phone}")
    if value.note:
        lines += _wrap(f"ALLERGIE-HINWEIS: {value.note}", width)
    return "\n".join(lines) + "\n"
