"""Bon-Texte für den Küchendrucker (reiner Text, feste Breite)."""

from __future__ import annotations

import re
import textwrap
import unicodedata

from cofon import speech
from cofon.models import Order, Reservation

_ASCII = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss", "€": "EUR"}
)
# Buchstaben, die sich nicht in Grundbuchstabe und Akzent zerlegen lassen.
_EXTRA = str.maketrans({"ı": "i", "İ": "I", "ł": "l", "Ł": "L", "ø": "o", "Ø": "O"})


def to_printable(text: str, umlauts: bool) -> str:
    if umlauts:
        return text
    plain = text.translate(_ASCII).translate(_EXTRA)
    # "Ayşe" wird "Ayse" statt "Ay?e".
    plain = "".join(c for c in unicodedata.normalize("NFKD", plain) if not unicodedata.combining(c))
    return plain.encode("ascii", "replace").decode()


def fit(text: str, width: int, umlauts: bool) -> str:
    """Umschrift kann Zeilen verlängern; danach erneut auf die Breite umbrechen."""
    lines: list[str] = []
    for line in to_printable(text, umlauts).splitlines():
        if len(line) <= width:
            lines.append(line)
        else:
            indent = line[: len(line) - len(line.lstrip())]
            lines += textwrap.wrap(
                line.strip(), width, initial_indent=indent, subsequent_indent=indent
            )
    return "\n".join(lines) + "\n"


def without_allergy(bon: str) -> str:
    """Ersetzt den Allergieblock durch einen Hinweis ohne Gesundheitsangaben."""
    return re.sub(r"(?s)!{8,}\n.*?\n!{8,}", "ALLERGIE-HINWEIS: bitte Gast anrufen!", bon)


def _allergy(note: str, width: int) -> list[str]:
    return ["!" * width, *_wrap(f"ALLERGIE-HINWEIS: {note}", width), "!" * width]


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


def order(
    tenant_name: str,
    value: Order,
    width: int = 48,
    cancelled: bool = False,
    changed: bool = False,
) -> str:
    title = f"BESTELLUNG Nr. {value.number}"
    if cancelled:
        title = f"STORNO Nr. {value.number}"
    elif changed:
        title = f"AENDERUNG Nr. {value.number}"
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
    if cancelled:
        lines.append("STORNIERT - nicht zubereiten!")
    else:
        lines += _row("SUMME EUR (zahlt bei Abholung)", _euro(value.total_cents), width)
    if changed:
        lines.append("Ersetzt die fruehere Bestellung dieses Gasts.")
    if value.note:
        lines += _allergy(value.note, width)
    if value.needs_callback:
        lines += _wrap("GROSSE BESTELLUNG - bitte zurückrufen und bestätigen.", width)
    if value.created_at:
        lines.append(f"Angenommen {value.created_at:%d.%m.%Y %H:%M}")
    lines.append(tenant_name.center(width).rstrip())
    return "\n".join(lines) + "\n"


def reservation(
    value: Reservation, width: int = 48, cancelled: bool = False, changed: bool = False
) -> str:
    title = "RESERVIERUNG"
    if cancelled:
        title = "STORNO RESERVIERUNG"
    elif changed:
        title = "AENDERUNG RESERVIERUNG"
    lines = _frame(title, width)
    lines.append(f"{speech.WEEKDAY_NAMES[value.at.weekday()]}, {value.at:%d.%m.%Y %H:%M} Uhr")
    lines.append(f"Personen: {value.party}")
    lines.append(f"Name: {value.name}")
    lines.append(f"Tel.: {value.phone}")
    if value.note:
        lines += _allergy(value.note, width)
    return "\n".join(lines) + "\n"


def day_list(values: list[Reservation], width: int = 48) -> str:
    lines = _frame("RESERVIERUNGEN HEUTE", width)
    for value in values:
        lines += _wrap(f"{value.at:%H:%M}  {value.party} Pers.  {value.name}  {value.phone}", width)
        if value.note:
            lines += _allergy(value.note, width)
    return "\n".join(lines) + "\n"
