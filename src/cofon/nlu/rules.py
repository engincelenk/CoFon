"""Regelbasierte Erkennung für Deutsch. Läuft ohne Netz und ohne Modell."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from cofon.config import Menu, MenuItem
from cofon.nlu.base import ItemMention, Parse
from cofon.speech import MONTH_NAMES, WEEKDAY_NAMES

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def fold(text: str) -> str:
    return text.lower().translate(_FOLD)


_UNITS = ["null", "eins", "zwei", "drei", "vier", "fuenf", "sechs", "sieben", "acht", "neun"]
_TEENS = [
    "zehn",
    "elf",
    "zwoelf",
    "dreizehn",
    "vierzehn",
    "fuenfzehn",
    "sechzehn",
    "siebzehn",
    "achtzehn",
    "neunzehn",
]
_TENS = {2: "zwanzig", 3: "dreissig", 4: "vierzig", 5: "fuenfzig"}


def _number_words() -> dict[str, int]:
    words = {w: i for i, w in enumerate(_UNITS)}
    words.update({w: 10 + i for i, w in enumerate(_TEENS)})
    for ten, name in _TENS.items():
        words[name] = ten * 10
        for unit in range(1, 10):
            head = "ein" if unit == 1 else _UNITS[unit]
            words[f"{head}und{name}"] = ten * 10 + unit
    words.update({"ein": 1, "eine": 1, "einen": 1, "einmal": 1, "zwo": 2, "dutzend": 12})
    words.update({f"{_UNITS[i]}mal": i for i in range(2, 10)})
    return words


NUMBERS = _number_words()
_ARTICLES = {"ein", "eine", "einen"}


def _tokens(folded: str) -> list[str]:
    return re.findall(r"[a-z0-9+]+", folded)


def _value(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    if token.endswith("x") and token[:-1].isdigit():
        return int(token[:-1])
    return NUMBERS.get(token)


def _has(folded: str, *patterns: str) -> bool:
    return any(re.search(p, folded) for p in patterns)


# ---------------------------------------------------------------- Ja / Nein / Anliegen

_NO = (r"\bnein\b", r"\bnee\b", r"\bnoe\b", r"\bfalsch\b", r"\bnicht\b", r"\blieber nicht\b")
_YES = (
    r"\bja\b",
    r"\bjawohl\b",
    r"\bjo\b",
    r"\bgenau\b",
    r"\brichtig\b",
    r"\bstimmt\b",
    r"\bpasst\b",
    r"\bkorrekt\b",
    r"\bgern(e)?\b",
    r"\bokay\b",
    r"\bok\b",
    r"\bklar\b",
    r"\bbitte\b",
    r"\bin ordnung\b",
)

INTENTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "human",
        (
            r"mitarbeiter",
            r"\bmenschen?\b",
            r"\bchef",
            r"inhaber",
            r"jemanden sprechen",
            r"persoenlich",
            r"verbinde",
        ),
    ),
    ("cancel", (r"stornier", r"\babsagen\b", r"abbestell", r"\bsage .* ab\b")),
    (
        "complaint",
        (
            r"beschwer",
            r"reklam",
            r"unzufrieden",
            r"falsch(e|es)? (geliefert|bestellung)",
            r"vergessen",
            r"verloren",
            r"liegen ?(ge)?lassen",
        ),
    ),
    ("group", (r"\bgruppe", r"\bfeier", r"catering", r"firmen", r"weihnachtsfeier")),
    ("reservation", (r"reservier", r"\btisch\b", r"\bplaetze\b")),
    ("order", (r"bestell", r"abholen", r"zum mitnehmen", r"ich haette gern", r"ich nehme")),
    (
        "info",
        (
            r"oeffnungszeit",
            r"wann habt",
            r"wann haben",
            r"geoeffnet",
            r"\boffen\b",
            r"adresse",
            r"wo seid",
            r"wo sind",
            r"parken",
            r"parkplatz",
            r"vegetarisch",
            r"vegan",
            r"speisekarte",
            r"\bpreis",
            r"kostet",
            r"allergen",
            r"halal",
            r"liefer",
            r"bezahlen",
            r"kartenzahlung",
            r"anfahrt",
            r"eine frage",
        ),
    ),
)

_EMERGENCY = (
    r"\bnotfall\b",
    r"\bfeuer\b",
    r"\bbrennt\b",
    r"bewusstlos",
    r"keine luft",
    r"krankenwagen",
    r"notarzt",
    r"allergisch(er|en)? schock",
)
_ALLERGY = (r"allerg", r"unvertraeg", r"zoeliakie", r"intoleran")
_DONE = (
    r"das war'?s",
    r"das waere (es|alles)",
    r"das ist (es|alles)",
    r"das reicht",
    r"\bfertig\b",
    r"sonst nichts",
    r"nichts mehr",
    r"^nein( danke)?[.! ]*$",
    r"^ne+( danke)?[.! ]*$",
    r"\bnein,? (danke|das war)",
)
_REMOVE = (
    r"streich",
    r"\bweg\b",
    r"entfern",
    r"doch nicht",
    r"doch kein",
    r"wieder raus",
    r"nehmen sie .* raus",
    r"kein(e|en)? .* mehr",
)


def yes_no(folded: str) -> bool | None:
    if _has(folded, *_NO):
        return False
    if _has(folded, *_YES):
        return True
    return None


def intent(folded: str) -> str | None:
    for name, patterns in INTENTS:
        if _has(folded, *patterns):
            return name
    return None


# ---------------------------------------------------------------- Gerichte


def _term_regex(term: str) -> str:
    words = [re.escape(w) for w in _tokens(fold(term))]
    return r"\b" + r"[\s-]*".join(words) + r"(?:s|n|en)?\b"


def _find_items(folded: str, menu: Menu) -> list[tuple[int, int, MenuItem]]:
    found: list[tuple[int, int, MenuItem]] = []
    terms = sorted(
        ((t, item) for item in menu.items for t in [item.name, *item.synonyms]),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
    for term, item in terms:
        for match in re.finditer(_term_regex(term), folded):
            if all(match.end() <= s or match.start() >= e for s, e, _ in found):
                found.append((match.start(), match.end(), item))
    return sorted(found, key=lambda f: f[0])


def _segment_start(folded: str, prev_end: int, start: int, item: MenuItem) -> int:
    """Wo beginnt der Teilsatz zu diesem Gericht? Bei Mengenwort oder Größenwort davor."""
    between = folded[prev_end:start]
    adjectives = {fold(s) for v in item.variants for s in [v.name, *v.synonyms]}
    boundary = len(between)
    for match in reversed(list(re.finditer(r"[a-z0-9]+", between))):
        word = match.group()
        if word in adjectives:
            boundary = match.start()
        elif _value(word) is not None:
            boundary = match.start()
            break
        else:
            break
    return prev_end + boundary


def match_items(folded: str, menu: Menu) -> list[ItemMention]:
    found = _find_items(folded, menu)
    # Treffer, die eigentlich ein Extra des vorherigen Gerichts sind ("mit Schafskäse").
    filtered: list[tuple[int, int, MenuItem]] = []
    for start, end, item in found:
        if filtered and re.search(r"\b(mit|extra)\s+$", folded[:start]):
            host = filtered[-1][2]
            word = folded[start:end]
            if any(
                re.fullmatch(_term_regex(t), word)
                for x in host.extras
                for t in [x.name, *x.synonyms]
            ):
                continue
        filtered.append((start, end, item))

    starts: list[int] = []
    prev_end = 0
    for start, end, item in filtered:
        starts.append(_segment_start(folded, prev_end, start, item))
        prev_end = end

    mentions: list[ItemMention] = []
    for index, (start, end, item) in enumerate(filtered):
        seg_start = starts[index]
        seg_end = starts[index + 1] if index + 1 < len(filtered) else len(folded)
        before = folded[seg_start:start]
        segment = folded[seg_start:seg_end]
        rest = folded[end:seg_end]

        mention = ItemMention(item_id=item.id)
        for token in reversed(_tokens(before)):
            value = _value(token)
            if value is not None:
                mention.qty = value
                break
        trailing = re.match(r"\s*(\d+|[a-z]+mal)\b", rest)
        if trailing and _value(trailing.group(1).removesuffix("mal")) is not None:
            mention.qty = _value(trailing.group(1).removesuffix("mal"))

        for variant in item.variants:
            if _has(segment, *(_term_regex(t) for t in [variant.name, *variant.synonyms])):
                mention.variant_id = variant.id

        removed_spans = [
            m.group(1) for m in re.finditer(r"\bohne\s+((?:[a-z]+(?:\s+und\s+)?)+)", rest)
        ]
        removed_text = " ".join(removed_spans)
        for name in item.removable:
            if re.search(_term_regex(name), removed_text):
                mention.removed.append(name)
        extra_scope = re.sub(r"\bohne\s+[a-z]+(\s+und\s+[a-z]+)?", " ", segment)
        for extra in item.extras:
            if _has(extra_scope, *(_term_regex(t) for t in [extra.name, *extra.synonyms])):
                mention.extras.append(extra.id)
        if mention.qty > 0:
            mentions.append(mention)
    return mentions


# ---------------------------------------------------------------- Zeit, Datum, Zahlen


def _afternoon(hour: int) -> int:
    # In der Gastronomie meint "um sieben" 19 Uhr.
    return hour + 12 if 1 <= hour <= 9 else hour


def parse_clock(folded: str) -> time | None:
    match = re.search(r"\b([01]?\d|2[0-3])\s*(?::|\.|uhr)\s*([0-5]\d)\b(?!\s*\.)", folded)
    if match:
        return time(int(match.group(1)), int(match.group(2)))
    tokens = _tokens(folded)
    for i, token in enumerate(tokens):
        nxt = _value(tokens[i + 1]) if i + 1 < len(tokens) else None
        if token == "halb" and nxt and 1 <= nxt <= 24:
            return time((_afternoon(nxt - 1) if nxt > 1 else 12) % 24, 30)
        if token == "viertel" and i + 2 < len(tokens):
            hour = _value(tokens[i + 2])
            if hour is None or not 1 <= hour <= 24:
                continue
            if tokens[i + 1] == "nach":
                return time(_afternoon(hour) % 24, 15)
            if tokens[i + 1] == "vor":
                return time((_afternoon(hour - 1) if hour > 1 else 12) % 24, 45)
        if token == "uhr" and i > 0:
            hour = _value(tokens[i - 1])
            if hour is not None and hour <= 23:
                minute = nxt if nxt is not None and nxt < 60 else 0
                return time(_afternoon(hour), minute)
    match = re.search(r"\b(?:um|gegen|ab)\s+([a-z]+|\d{1,2})\b", folded)
    if match:
        hour = _value(match.group(1))
        if hour is not None and hour <= 23 and match.group(1) not in _ARTICLES:
            return time(_afternoon(hour), 0)
    return None


def parse_in_minutes(folded: str) -> int | None:
    if re.search(r"in (einer )?halben stunde", folded):
        return 30
    if re.search(r"in einer dreiviertel ?stunde", folded):
        return 45
    if re.search(r"in einer viertel ?stunde", folded):
        return 15
    if re.search(r"in einer stunde", folded):
        return 60
    match = re.search(r"\bin\s+(?:etwa |ungefaehr |so )?([a-z]+|\d+)\s+minuten?\b", folded)
    return _value(match.group(1)) if match else None


def parse_day(folded: str, today: date) -> date | None:
    if "uebermorgen" in folded:
        return today + timedelta(days=2)
    if re.search(r"\bheute\b", folded):
        return today
    if re.search(r"\bmorgen\b", folded) and "guten morgen" not in folded:
        return today + timedelta(days=1)
    for index, name in enumerate(WEEKDAY_NAMES):
        if re.search(rf"\b{fold(name)}s?\b", folded):
            return today + timedelta(days=(index - today.weekday()) % 7)
    day_number = month = None
    numeric = re.search(r"\b(\d{1,2})\.\s?(\d{1,2})\.", folded)
    if numeric:
        day_number, month = int(numeric.group(1)), int(numeric.group(2))
    else:
        for index, name in enumerate(MONTH_NAMES):
            named = re.search(rf"\b(\d{{1,2}})\.?\s*{fold(name)}\b", folded)
            if named:
                day_number, month = int(named.group(1)), index + 1
    if day_number is None:
        return None
    try:
        value = date(today.year, month, day_number)
        return value if value >= today else date(today.year + 1, month, day_number)
    except ValueError:
        return None


def parse_number(folded: str) -> int | None:
    tokens = _tokens(folded)
    for token in tokens:
        if token not in _ARTICLES and _value(token) is not None:
            return _value(token)
    if "zu zweit" in folded:
        return 2
    for word, value in (("zweit", 2), ("dritt", 3), ("viert", 4), ("fuenft", 5), ("sechst", 6)):
        if re.search(rf"\bzu {word}\b", folded):
            return value
    return None


def parse_party(folded: str) -> int | None:
    match = re.search(r"\b([a-z]+|\d+)\s+(?:personen|person|leute|leuten|erwachsene)\b", folded)
    if match:
        return _value(match.group(1))
    for word, value in (("zweit", 2), ("dritt", 3), ("viert", 4), ("fuenft", 5), ("sechst", 6)):
        if re.search(rf"\bzu {word}\b", folded):
            return value
    return None


def parse_phone(folded: str) -> str | None:
    digits = ""
    for token in re.findall(r"\+|[a-z]+|\d+", folded):
        if token.isdigit():
            digits += token
        elif token in ("+", "plus") and not digits:
            digits = "+"
        elif token in NUMBERS and token not in _ARTICLES and digits is not None:
            digits += str(NUMBERS[token])
    return digits if 6 <= len(digits.lstrip("+")) <= 15 else None


_NAME_PREFIX = re.compile(
    r"^\s*(?:(?:ja|also|äh|ähm|gern|gerne)[,\s]+)*"
    r"(?:(?:mein name ist|ich hei(?:ß|ss)e|auf den namen|der name ist|das ist|ich bin(?: der| die)?"
    r"|hier ist|auf|für)\s+)?",
    re.IGNORECASE,
)


def parse_name(text: str) -> str | None:
    rest = _NAME_PREFIX.sub("", text).replace(",", " ").strip(" .!?")
    rest = re.sub(r"\s+(bitte|danke)$", "", rest, flags=re.IGNORECASE)
    words = [w for w in rest.split() if re.fullmatch(r"[^\W\d_][^\W\d_'’-]*\.?", w)]
    if not words or len(words) != len(rest.split()) or len(words) > 4:
        return None
    if fold(words[0]) in ("ja", "nein", "nee", "wie", "was", "okay"):
        return None
    return " ".join(w[:1].upper() + w[1:] for w in words)[:60]


def parse(text: str, expect: str, menu: Menu, now: datetime) -> Parse:
    folded = fold(text).strip()
    result = Parse(text=text.strip())
    result.emergency = _has(folded, *_EMERGENCY)
    result.allergy = _has(folded, *_ALLERGY)
    result.intent = intent(folded)
    result.yes_no = yes_no(folded)
    result.done = _has(folded, *_DONE)
    items = match_items(folded, menu)
    if _has(folded, *_REMOVE) and items:
        result.remove_items = [m.item_id for m in items]
    else:
        result.items = items
    result.clock = parse_clock(folded)
    result.in_minutes = parse_in_minutes(folded)
    result.asap = _has(
        folded,
        r"so (schnell|bald) wie",
        r"\bsofort\b",
        r"\bgleich\b",
        r"\bjetzt\b",
        r"\begal\b",
        r"fruehestens",
    )
    result.day = parse_day(folded, now.date())
    result.number = parse_number(folded)
    result.party = parse_party(folded)
    result.phone = parse_phone(folded)
    if expect == "name":
        result.name = parse_name(text)
    if expect == "time" and result.clock is None and result.in_minutes is None:
        bare = _tokens(folded)
        if len(bare) == 1 and _value(bare[0]) is not None and _value(bare[0]) <= 23:
            result.clock = time(_afternoon(_value(bare[0])), 0)
    return result


class RuleNlu:
    async def parse(self, text: str, expect: str, menu: Menu, now: datetime) -> Parse:
        return parse(text, expect, menu, now)
