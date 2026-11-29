"""Konfigurationsschema und Lader für Mandanten, Speisekarte und Flows."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class ConfigError(Exception):
    pass


class Strict(BaseModel):
    # Tippfehler in YAML sollen auffallen, nicht still ignoriert werden.
    model_config = ConfigDict(extra="forbid")


def to_cents(value: Any) -> int:
    cents = Decimal(str(value)) * 100
    if cents != cents.to_integral_value() or cents < 0:
        raise ValueError(f"ungültiger Preis: {value}")
    return int(cents)


def _check_id(value: str) -> str:
    if not _ID_RE.match(value):
        raise ValueError(f"ungültige id '{value}' (a-z, 0-9, _ und -)")
    return value


def _parse_span(span: str) -> tuple[time, time]:
    try:
        start, end = span.split("-")
        a, b = time.fromisoformat(start.strip()), time.fromisoformat(end.strip())
    except ValueError as exc:
        raise ValueError(f"Öffnungszeit '{span}' nicht im Format HH:MM-HH:MM") from exc
    if a == b:
        raise ValueError(f"Öffnungszeit '{span}': Beginn und Ende sind gleich")
    return a, b


class Option(Strict):
    id: str
    name: str
    synonyms: list[str] = []
    price: int = Field(description="Cent; bei Varianten absoluter Preis, bei Extras Aufpreis")

    _id = field_validator("id")(_check_id)

    @field_validator("price", mode="before")
    @classmethod
    def _price(cls, v: Any) -> int:
        return to_cents(v)


class MenuItem(Strict):
    id: str
    name: str
    synonyms: list[str] = []
    category: str = ""
    price: int | None = None
    variants: list[Option] = []
    extras: list[Option] = []
    removable: list[str] = []
    allergens: list[str] = []

    _id = field_validator("id")(_check_id)

    @field_validator("price", mode="before")
    @classmethod
    def _price(cls, v: Any) -> int | None:
        return None if v is None else to_cents(v)

    @model_validator(mode="after")
    def _price_or_variants(self) -> MenuItem:
        if (self.price is None) == (not self.variants):
            raise ValueError(f"{self.id}: entweder 'price' oder 'variants' angeben")
        return self


class Menu(Strict):
    items: list[MenuItem]

    @model_validator(mode="after")
    def _unique(self) -> Menu:
        ids = [i.id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("doppelte Gericht-id in der Speisekarte")
        return self

    def get(self, item_id: str) -> MenuItem | None:
        return next((i for i in self.items if i.id == item_id), None)


class OrderRules(Strict):
    base_wait_minutes: int = 20
    minutes_per_open_order: int = 2
    max_wait_minutes: int = 90
    large_order_items: int = 10
    large_order_total: int = 10000
    min_order_total: int = 0
    max_orders_per_phone_per_day: int = 3
    allow_preorder: bool = True

    @field_validator("large_order_total", "min_order_total", mode="before")
    @classmethod
    def _money(cls, v: Any) -> int:
        return to_cents(v)


class ReservationRules(Strict):
    max_guests_per_slot: int = 30
    slot_minutes: int = 120
    group_threshold: int = 8
    max_days_ahead: int = 60


class Faq(Strict):
    keywords: list[str]
    answer: str


class Notifications(Strict):
    # Namen von Umgebungsvariablen, damit private Nummern nicht im Repo stehen.
    owner_sms_env: str | None = None
    owner_email_env: str | None = None
    # Meldungen ohne Inhalte an ein eigenes System (nur https).
    webhook_url_env: str | None = None
    webhook_secret_env: str | None = None
    guest_sms_confirmation: bool = True


class Printer(Strict):
    token_env: str
    width: int = Field(default=48, ge=32, le=64)
    offline_after_seconds: int = 90
    unprinted_after_seconds: int = 90
    # Erst auf true setzen, wenn der Testbon Umlaute richtig druckt.
    umlauts: bool = False


class Telephony(Strict):
    sip_user_env: str
    sip_password_env: str
    max_parallel_calls: int = Field(default=4, ge=1, le=30)
    handover: Literal["callback", "refer"] = "callback"
    refer_target_env: str | None = None


class Rates(Strict):
    """Planungswerte in Euro für die Kostenerfassung."""

    telephony_per_minute: float = 0.015
    stt_per_minute: float = 0.01
    tts_per_minute: float = 0.0
    llm_per_million_input_tokens: float = 0.3
    llm_per_million_output_tokens: float = 0.9
    sms_each: float = 0.08


class Tenant(Strict):
    id: str
    name: str
    greeting: str
    address: str = ""
    timezone: str = "Europe/Berlin"
    phone_number: str = ""
    package: str = "gastro"
    # Sprechtexte je Kunde überschreiben: "flow.zustand.schluessel": "Text"
    texts: dict[str, str] = {}
    flows: list[str]
    opening_hours: dict[str, list[str]]
    special_days: dict[date, list[str]] = {}
    orders: OrderRules = OrderRules()
    reservations: ReservationRules = ReservationRules()
    faq: list[Faq] = []
    notifications: Notifications = Notifications()
    printer: Printer | None = None
    telephony: Telephony | None = None
    rates: Rates = Rates()
    retention_days: int = Field(default=30, ge=1, le=365)
    # Anliegen enthalten gesprochene Sätze und werden früher gelöscht.
    ticket_retention_days: int = Field(default=7, ge=1, le=365)

    _id = field_validator("id", "package")(_check_id)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        ZoneInfo(v)
        return v

    @model_validator(mode="after")
    def _hours(self) -> Tenant:
        unknown = set(self.opening_hours) - set(WEEKDAYS)
        if unknown:
            raise ValueError(f"unbekannte Wochentage: {sorted(unknown)}")
        for spans in [*self.opening_hours.values(), *self.special_days.values()]:
            for span in spans:
                _parse_span(span)
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def spans_on(self, day: date) -> list[tuple[datetime, datetime]]:
        raw = self.special_days.get(day, self.opening_hours.get(WEEKDAYS[day.weekday()], []))
        # Ende vor Beginn bedeutet: bis nach Mitternacht.
        return [
            (
                datetime.combine(day, a, self.tz),
                datetime.combine(day + timedelta(days=b < a), b, self.tz),
            )
            for a, b in sorted(_parse_span(s) for s in raw)
        ]

    def is_open(self, when: datetime) -> bool:
        local = when.astimezone(self.tz)
        today = local.date()
        spans = self.spans_on(today - timedelta(days=1)) + self.spans_on(today)
        return any(a <= local < b for a, b in spans)

    def next_opening(self, when: datetime) -> datetime | None:
        local = when.astimezone(self.tz)
        for offset in range(15):
            for start, _ in self.spans_on(local.date() + timedelta(days=offset)):
                if start > local:
                    return start
        return None


class State(BaseModel):
    """Ein Zustand eines Flows. Zusätzliche Schlüssel gehören zum jeweiligen Block."""

    model_config = ConfigDict(extra="allow")

    block: str
    prompt: str = ""
    next: str | None = None

    def get(self, key: str, default: Any = None) -> Any:
        return (self.model_extra or {}).get(key, default)


class Flow(Strict):
    id: str
    title: str
    start: str
    states: dict[str, State]

    _id = field_validator("id")(_check_id)


@dataclass(frozen=True)
class TenantBundle:
    tenant: Tenant
    menu: Menu
    flows: dict[str, Flow]


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Datei fehlt: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML-Fehler: {exc}") from exc


def _model(cls: type[BaseModel], path: Path) -> Any:
    try:
        return cls.model_validate(_read_yaml(path))
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_flows(flows_dir: Path) -> dict[str, Flow]:
    flows: dict[str, Flow] = {}
    for path in sorted(flows_dir.glob("*.yaml")):
        flow = _model(Flow, path)
        if flow.id != path.stem:
            raise ConfigError(f"{path}: id '{flow.id}' passt nicht zum Dateinamen")
        flows[flow.id] = flow
    return flows


def flows_dir(root: Path, package: str) -> Path:
    return root / "packages" / package / "flows"


def apply_texts(flows: dict[str, Flow], texts: dict[str, str], tenant_id: str) -> dict[str, Flow]:
    """Nur vorhandene Sprechtexte dürfen ersetzt werden, keine Abläufe."""
    protected = {"block", "next", "back", "on_no", "fallback", "routes", "kind", "group_flow"}
    for address, text in texts.items():
        parts = address.split(".")
        state = None
        if len(parts) == 3 and parts[0] in flows:
            state = flows[parts[0]].states.get(parts[1])
        key = parts[-1]
        if state is None or key in protected or not (key == "prompt" or state.get(key) is not None):
            raise ConfigError(f"{tenant_id}: Text '{address}' gibt es nicht")
        if key == "prompt":
            state.prompt = text
        else:
            state.model_extra[key] = text
    return flows


def load_tenant(root: Path, tenant_id: str) -> TenantBundle:
    _check_id(tenant_id)
    folder = root / "tenants" / tenant_id
    tenant: Tenant = _model(Tenant, folder / "tenant.yaml")
    if tenant.id != tenant_id:
        raise ConfigError(f"{folder}: id '{tenant.id}' passt nicht zum Ordner")
    menu_path = folder / "menu.yaml"
    menu = _model(Menu, menu_path) if menu_path.exists() else Menu(items=[])
    flows = apply_texts(load_flows(flows_dir(root, tenant.package)), tenant.texts, tenant_id)
    missing = [f for f in ["router", *tenant.flows] if f not in flows]
    if missing:
        raise ConfigError(f"{tenant_id}: Flows fehlen: {missing}")
    return TenantBundle(tenant, menu, flows)


def tenant_ids(root: Path) -> list[str]:
    base = root / "tenants"
    return sorted(p.parent.name for p in base.glob("*/tenant.yaml"))
