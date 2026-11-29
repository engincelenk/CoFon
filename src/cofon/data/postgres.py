"""Postgres-Speicher mit Row-Level-Security und verschlüsselten Feldern."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from importlib import resources
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from cofon.api.auth import AdminUser
from cofon.data.crypto import TenantCipher, open_sealed, seal, unwrap_dek, wrap_dek
from cofon.models import (
    CallRecord,
    LiveState,
    Message,
    Order,
    OrderLine,
    Planner,
    Reservation,
    Ticket,
)

APP_ROLE = "cofon_app"
# Wartezeit je Zustellversuch in Sekunden; danach gilt die Nachricht als gescheitert.
RETRY_SECONDS = (30, 60, 300, 900, 3600, 14400)


# ---------------------------------------------------------------- Einrichtung (Eigentümer)


def _connect_with_retry(url: str, seconds: int = 60) -> psycopg.Connection:
    """Beim ersten Start ist die Datenbank oft noch nicht bereit."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return psycopg.connect(url, autocommit=True)
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(2)


def migrate(owner_url: str, app_password: str | None = None) -> list[str]:
    applied: list[str] = []
    with _connect_with_retry(owner_url) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('cofon:migrate'))")
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,)).fetchone():
            conn.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
                ).format(sql.Identifier(APP_ROLE))
            )
        if app_password:
            conn.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(APP_ROLE), sql.Literal(app_password)
                )
            )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, "
            "applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        folder = resources.files("cofon.data") / "migrations"
        for entry in sorted(folder.iterdir(), key=lambda p: p.name):
            if not entry.name.endswith(".sql") or entry.name in done:
                continue
            with conn.transaction():
                conn.execute(entry.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (entry.name,))
            applied.append(entry.name)
    return applied


def provision_tenant(owner_url: str, master_key: bytes, tenant_id: str) -> bool:
    """Legt den Mandantenschlüssel an. Ein vorhandener Schlüssel bleibt unverändert."""
    with psycopg.connect(owner_url) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        created = conn.execute(
            "INSERT INTO tenants (id, dek_wrapped) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (tenant_id, wrap_dek(master_key, tenant_id)),
        ).rowcount
        conn.execute(
            "INSERT INTO tenant_state (tenant_id) VALUES (%s) ON CONFLICT DO NOTHING", (tenant_id,)
        )
        if created:
            conn.execute("SELECT audit_append(%s, 'cli', 'tenant_created', '')", (tenant_id,))
    return bool(created)


def delete_tenant(owner_url: str, tenant_id: str) -> bool:
    """Löscht Schlüssel und Daten. Auch Backups sind danach nicht mehr entschlüsselbar,
    sobald die Backups mit dem alten Schlüsselsatz abgelaufen sind."""
    with psycopg.connect(owner_url) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        deleted = conn.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,)).rowcount
        if deleted:
            conn.execute("SELECT audit_append(%s, 'cli', 'tenant_deleted', '')", (tenant_id,))
    return bool(deleted)


# ---------------------------------------------------------------- Anwendung


class Database:
    def __init__(self, url: str, master_key: bytes, max_size: int = 8) -> None:
        self.pool = ConnectionPool(url, min_size=1, max_size=max_size, open=True, timeout=10)
        self._master = master_key
        self._ciphers: dict[str, TenantCipher] = {}

    def close(self) -> None:
        self.pool.close()

    def ping(self) -> bool:
        with self.pool.connection() as conn:
            return conn.execute("SELECT 1").fetchone() == (1,)

    @contextmanager
    def tenant_tx(self, tenant_id: str) -> Iterator[psycopg.Cursor]:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            with conn.cursor(row_factory=dict_row) as cursor:
                yield cursor

    def cipher(self, tenant_id: str) -> TenantCipher:
        if tenant_id not in self._ciphers:
            with self.tenant_tx(tenant_id) as cur:
                row = cur.execute(
                    "SELECT dek_wrapped FROM tenants WHERE id = %s", (tenant_id,)
                ).fetchone()
            if row is None:
                raise LookupError(f"Mandant {tenant_id} ist nicht angelegt (cofon db setup)")
            dek = unwrap_dek(self._master, tenant_id, row["dek_wrapped"])
            self._ciphers[tenant_id] = TenantCipher(tenant_id, dek)
        return self._ciphers[tenant_id]

    def beat(self, name: str) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO heartbeats (name, at) VALUES (%s, now()) "
                "ON CONFLICT (name) DO UPDATE SET at = now()",
                (name,),
            )

    def beats(self) -> dict[str, datetime]:
        with self.pool.connection() as conn:
            return dict(conn.execute("SELECT name, at FROM heartbeats").fetchall())

    def audit_system(self, actor: str, action: str, detail: str = "") -> None:
        """Ereignisse ohne Mandantenbezug, z. B. Admin-Anmeldungen."""
        with self.tenant_tx("_system") as cur:
            cur.execute("SELECT audit_append('_system', %s, %s, %s)", (actor, action, detail))

    def admin_users(self) -> PgAdminUsers:
        return PgAdminUsers(self)

    def tenant(self, tenant_id: str, timezone: str, reservation_minutes: int = 120) -> TenantStore:
        return TenantStore(self, tenant_id, ZoneInfo(timezone), reservation_minutes)


class PgAdminUsers:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, username: str) -> AdminUser | None:
        with self.db.pool.connection() as conn:
            row = conn.execute(
                "SELECT password_hash, totp_secret, role, session_version "
                "FROM admin_users WHERE username = %s",
                (username,),
            ).fetchone()
        if not row:
            return None
        secret = open_sealed(self.db._master, bytes(row[1]), f"totp:{username}").decode()
        return AdminUser(username, row[0], secret, row[2], row[3])

    def use_totp_step(self, username: str, step: int) -> bool:
        with self.db.pool.connection() as conn:
            return bool(
                conn.execute(
                    "UPDATE admin_users SET last_totp = %s WHERE username = %s AND last_totp < %s",
                    (step, username, step),
                ).rowcount
            )

    def end_sessions(self, username: str) -> None:
        with self.db.pool.connection() as conn:
            conn.execute(
                "UPDATE admin_users SET session_version = session_version + 1 WHERE username = %s",
                (username,),
            )


def save_admin_user(
    owner_url: str,
    master_key: bytes,
    username: str,
    password_hash: str,
    totp_secret: str,
    role: str = "owner",
) -> None:
    sealed = seal(master_key, totp_secret.encode(), f"totp:{username}")
    with psycopg.connect(owner_url) as conn:
        conn.execute(
            "INSERT INTO admin_users (username, password_hash, totp_secret, role) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (username) DO UPDATE SET "
            "password_hash = excluded.password_hash, totp_secret = excluded.totp_secret, "
            "role = excluded.role, last_totp = 0, "
            "session_version = admin_users.session_version + 1",
            (username, password_hash, sealed, role),
        )
        conn.execute("SELECT audit_append('_system', 'cli', 'admin_saved', %s)", (username,))


class TenantStore:
    def __init__(self, db: Database, tenant_id: str, tz: ZoneInfo, reservation_minutes: int):
        self.db = db
        self.id = tenant_id
        self.tz = tz
        self.reservation_minutes = reservation_minutes

    def _tx(self):
        return self.db.tenant_tx(self.id)

    @property
    def _cipher(self) -> TenantCipher:
        return self.db.cipher(self.id)

    # ------------------------------------------------ Live-Schalter

    def live_state(self, now: datetime | None = None) -> LiveState:
        with self._tx() as cur:
            row = cur.execute(
                "SELECT sold_out, wait_minutes, paused_until, expires_at FROM tenant_state"
            ).fetchone()
        if not row:
            return LiveState()
        state = LiveState(
            set(row["sold_out"]), row["wait_minutes"], row["paused_until"], row["expires_at"]
        )
        if state.expires_at and state.expires_at <= (now or datetime.now(self.tz)):
            return LiveState(paused_until=state.paused_until)
        return state

    def set_live_state(self, state: LiveState, actor: str) -> None:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO tenant_state "
                "(tenant_id, sold_out, wait_minutes, paused_until, expires_at) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id) DO UPDATE SET "
                "sold_out = excluded.sold_out, wait_minutes = excluded.wait_minutes, "
                "paused_until = excluded.paused_until, expires_at = excluded.expires_at",
                (
                    self.id,
                    sorted(state.sold_out),
                    state.wait_minutes,
                    state.paused_until,
                    state.expires_at,
                ),
            )
            detail = (
                f"sold_out={','.join(sorted(state.sold_out))} wait={state.wait_minutes} "
                f"paused_until={state.paused_until.isoformat() if state.paused_until else ''}"
            )
            cur.execute("SELECT audit_append(%s, %s, 'switches', %s)", (self.id, actor, detail))

    # ------------------------------------------------ Ausgangs-Warteschlange

    def _enqueue(self, cur, messages: list[Message]) -> None:
        """Muss in derselben Transaktion wie das Ergebnis laufen."""
        for message in messages:
            if message.kind == "print":
                cur.execute(
                    "INSERT INTO print_jobs (tenant_id, content) VALUES (%s, %s)",
                    (self.id, self._cipher.encrypt(message.text, "print_jobs")),
                )
            else:
                payload = {"to": message.to, "text": message.text, "subject": message.subject}
                cur.execute(
                    "INSERT INTO outbox (tenant_id, kind, payload) VALUES (%s, %s, %s)",
                    (self.id, message.kind, self._cipher.encrypt(payload, "outbox")),
                )

    def enqueue(self, messages: list[Message]) -> None:
        with self._tx() as cur:
            self._enqueue(cur, messages)

    def claim_messages(self, now: datetime, limit: int = 20) -> list[tuple[str, Message, int]]:
        """Reserviert fällige Nachrichten. Stürzt der Worker ab, kommen sie später erneut."""
        claimed = []
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT id, kind, payload, attempts FROM outbox WHERE status = 'pending' "
                "AND next_try_at <= %s ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, limit),
            ).fetchall()
            for row in rows:
                attempt = row["attempts"] + 1
                delay = RETRY_SECONDS[min(attempt, len(RETRY_SECONDS)) - 1]
                cur.execute(
                    "UPDATE outbox SET attempts = %s, next_try_at = %s WHERE id = %s",
                    (attempt, now + timedelta(seconds=delay), row["id"]),
                )
                data = self._cipher.decrypt(row["payload"], "outbox")
                claimed.append((str(row["id"]), Message(row["kind"], **data), attempt))
        return claimed

    def finish_message(self, message_id: str, error: str = "") -> bool:
        """True, wenn die Nachricht jetzt endgültig gescheitert ist."""
        key = uuid.UUID(message_id)
        with self._tx() as cur:
            if not error:
                # Inhalt sofort löschen.
                cur.execute(
                    "UPDATE outbox SET status = 'sent', payload = NULL, last_error = '' "
                    "WHERE id = %s",
                    (key,),
                )
                return False
            row = cur.execute(
                "UPDATE outbox SET last_error = %s, status = CASE WHEN attempts >= %s "
                "THEN 'failed' ELSE status END WHERE id = %s RETURNING status",
                (error[:100], len(RETRY_SECONDS), key),
            ).fetchone()
        return bool(row and row["status"] == "failed")

    def undelivered(self) -> int:
        with self._tx() as cur:
            return cur.execute(
                "SELECT count(*) AS n FROM outbox WHERE status = 'failed' "
                "OR (status = 'pending' AND attempts > 1)"
            ).fetchone()["n"]

    # ------------------------------------------------ Bestellungen

    def _order(self, row: dict) -> Order:
        pii = self._cipher.decrypt(row["pii"], "orders")
        return Order(
            lines=[OrderLine(**line) for line in row["lines"]],
            pickup_at=row["pickup_at"].astimezone(self.tz),
            name=pii["name"],
            phone=pii["phone"],
            note=pii["note"],
            needs_callback=row["needs_callback"],
            sms_consent=row["sms_consent"],
            id=str(row["id"]),
            number=row["number"],
            status=row["status"],
            created_at=row["created_at"].astimezone(self.tz),
        )

    def count_open_orders(self, now: datetime) -> int:
        with self._tx() as cur:
            return cur.execute(
                "SELECT count(*) AS n FROM orders WHERE status = 'open' "
                "AND pickup_at BETWEEN %s AND %s",
                (now, now + timedelta(hours=3)),
            ).fetchone()["n"]

    def count_orders_by_phone(self, phone: str, since: datetime) -> int:
        key = self._cipher.lookup(phone)
        with self._tx() as cur:
            return cur.execute(
                "SELECT count(*) AS n FROM orders WHERE phone_hmac = %s AND created_at >= %s "
                "AND status = 'open'",
                (key, since),
            ).fetchone()["n"]

    def create_order(self, order: Order, messages: Planner | None = None) -> Order:
        with self._tx() as cur:
            saved = self._insert_order(cur, order)
            if messages:
                self._enqueue(cur, messages(saved))
        return saved

    def change_order(
        self, order_id: str, order: Order, messages: Planner | None = None
    ) -> Order | None:
        """Ersetzt eine offene Bestellung; die alte bleibt als "replaced" nachvollziehbar."""
        with self._tx() as cur:
            replaced = cur.execute(
                "UPDATE orders SET status = 'replaced' WHERE id = %s AND status = 'open'",
                (uuid.UUID(order_id),),
            ).rowcount
            if not replaced:
                return None
            saved = self._insert_order(cur, order)
            if messages:
                self._enqueue(cur, messages(saved))
        return saved

    def _insert_order(self, cur, order: Order) -> Order:
        pii = self._cipher.encrypt(
            {"name": order.name, "phone": order.phone, "note": order.note}, "orders"
        )
        key = self._cipher.lookup(order.phone)
        day: date = order.pickup_at.astimezone(self.tz).date()
        number = cur.execute(
            "INSERT INTO order_counters (tenant_id, day, last) VALUES (%s, %s, 1) "
            "ON CONFLICT (tenant_id, day) DO UPDATE SET last = order_counters.last + 1 "
            "RETURNING last",
            (self.id, day),
        ).fetchone()["last"]
        row = cur.execute(
            "INSERT INTO orders (tenant_id, number, pickup_at, total_cents, lines, "
            "needs_callback, sms_consent, phone_hmac, pii, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s, now())) RETURNING *",
            (
                self.id,
                number,
                order.pickup_at,
                order.total_cents,
                Jsonb([asdict(line) for line in order.lines]),
                order.needs_callback,
                order.sms_consent,
                key,
                pii,
                order.created_at,
            ),
        ).fetchone()
        return self._order(row)

    def find_open_order(self, phone: str, now: datetime) -> Order | None:
        key = self._cipher.lookup(phone)
        with self._tx() as cur:
            row = cur.execute(
                "SELECT * FROM orders WHERE phone_hmac = %s AND status = 'open' "
                "AND pickup_at > %s ORDER BY created_at DESC LIMIT 1",
                (key, now),
            ).fetchone()
        return self._order(row) if row else None

    def cancel_order(self, order_id: str, messages: Planner | None = None) -> bool:
        with self._tx() as cur:
            row = cur.execute(
                "UPDATE orders SET status = 'cancelled' WHERE id = %s AND status = 'open' "
                "RETURNING *",
                (uuid.UUID(order_id),),
            ).fetchone()
            if row and messages:
                self._enqueue(cur, messages(self._order(row)))
        return bool(row)

    def recent_orders(self, since: datetime) -> list[Order]:
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT * FROM orders WHERE pickup_at >= %s ORDER BY pickup_at", (since,)
            ).fetchall()
        return [self._order(row) for row in rows]

    # ------------------------------------------------ Reservierungen

    def _reservation(self, row: dict) -> Reservation:
        pii = self._cipher.decrypt(row["pii"], "reservations")
        return Reservation(
            at=row["at"].astimezone(self.tz),
            party=row["party"],
            name=pii["name"],
            phone=pii["phone"],
            note=pii["note"],
            id=str(row["id"]),
            status=row["status"],
            sms_consent=row["sms_consent"],
        )

    def reserved_guests(self, start: datetime, end: datetime, without: str = "") -> int:
        with self._tx() as cur:
            return self._guests(cur, start, end, without)

    def _guests(self, cur, start: datetime, end: datetime, without: str) -> int:
        length = timedelta(minutes=self.reservation_minutes)
        return cur.execute(
            "SELECT coalesce(sum(party), 0) AS n FROM reservations "
            "WHERE status = 'open' AND at < %s AND at > %s AND id::text <> %s",
            (end, start - length, without),
        ).fetchone()["n"]

    def create_reservation(
        self,
        reservation: Reservation,
        messages: Planner | None = None,
        capacity: int | None = None,
        replaces: str = "",
    ) -> Reservation | None:
        """None, wenn kein Platz mehr ist. Prüfen und Anlegen sind gegeneinander gesperrt."""
        pii = self._cipher.encrypt(
            {"name": reservation.name, "phone": reservation.phone, "note": reservation.note},
            "reservations",
        )
        key = self._cipher.lookup(reservation.phone)
        with self._tx() as cur:
            if capacity is not None:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"res:{self.id}",))
                end = reservation.at + timedelta(minutes=self.reservation_minutes)
                taken = self._guests(cur, reservation.at, end, replaces)
                if taken + reservation.party > capacity:
                    return None
            if replaces:
                replaced = cur.execute(
                    "UPDATE reservations SET status = 'replaced' WHERE id = %s AND status = 'open'",
                    (uuid.UUID(replaces),),
                ).rowcount
                if not replaced:
                    return None
            row = cur.execute(
                "INSERT INTO reservations (tenant_id, at, party, phone_hmac, pii, sms_consent) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
                (
                    self.id,
                    reservation.at,
                    reservation.party,
                    key,
                    pii,
                    reservation.sms_consent,
                ),
            ).fetchone()
            saved = self._reservation(row)
            if messages:
                self._enqueue(cur, messages(saved))
        return saved

    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None:
        key = self._cipher.lookup(phone)
        with self._tx() as cur:
            row = cur.execute(
                "SELECT * FROM reservations WHERE phone_hmac = %s AND status = 'open' "
                "AND at > %s ORDER BY at LIMIT 1",
                (key, now),
            ).fetchone()
        return self._reservation(row) if row else None

    def cancel_reservation(self, reservation_id: str, messages: Planner | None = None) -> bool:
        with self._tx() as cur:
            row = cur.execute(
                "UPDATE reservations SET status = 'cancelled' "
                "WHERE id = %s AND status = 'open' RETURNING *",
                (uuid.UUID(reservation_id),),
            ).fetchone()
            if row and messages:
                self._enqueue(cur, messages(self._reservation(row)))
        return bool(row)

    # ------------------------------------------------ Anliegen und Anrufe

    def create_ticket(self, ticket: Ticket, messages: Planner | None = None) -> Ticket:
        pii = self._cipher.encrypt(
            {"text": ticket.text, "name": ticket.name, "phone": ticket.phone}, "tickets"
        )
        with self._tx() as cur:
            row = cur.execute(
                "INSERT INTO tickets (tenant_id, kind, pii) VALUES (%s, %s, %s) RETURNING id",
                (self.id, ticket.kind, pii),
            ).fetchone()
            saved = Ticket(ticket.kind, ticket.text, ticket.name, ticket.phone, str(row["id"]))
            if messages:
                self._enqueue(cur, messages(saved))
        return saved

    def record_call(self, record: CallRecord) -> None:
        day = record.started_at.astimezone(self.tz).date()
        values = (
            record.duration_s,
            record.sms_count,
            record.llm_in,
            record.llm_out,
            record.cost_cents,
        )
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO calls (tenant_id, started_at, outcome, duration_s, sms_count, "
                "llm_in, llm_out, cost_cents) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (self.id, record.started_at, record.outcome, *values),
            )
            cur.execute(
                "INSERT INTO usage_daily AS u (tenant_id, day, calls, seconds, sms_count, llm_in, "
                "llm_out, cost_cents) VALUES (%s, %s, 1, %s, %s, %s, %s, %s) "
                "ON CONFLICT (tenant_id, day) DO UPDATE SET calls = u.calls + 1, "
                "seconds = u.seconds + excluded.seconds, "
                "sms_count = u.sms_count + excluded.sms_count, "
                "llm_in = u.llm_in + excluded.llm_in, llm_out = u.llm_out + excluded.llm_out, "
                "cost_cents = u.cost_cents + excluded.cost_cents",
                (self.id, day, *values),
            )

    def add_usage(self, day: date, sms_count: int, cost_cents: float) -> None:
        """Kosten, die nach dem Anruf entstehen (z. B. Ersatz-SMS bei Druckerausfall)."""
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO usage_daily AS u (tenant_id, day, sms_count, cost_cents) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (tenant_id, day) DO UPDATE SET "
                "sms_count = u.sms_count + excluded.sms_count, "
                "cost_cents = u.cost_cents + excluded.cost_cents",
                (self.id, day, sms_count, cost_cents),
            )

    def calls(self, limit: int = 100) -> list[dict]:
        with self._tx() as cur:
            return cur.execute(
                "SELECT started_at, duration_s, outcome, sms_count, cost_cents FROM calls "
                "ORDER BY started_at DESC LIMIT %s",
                (limit,),
            ).fetchall()

    def usage(self, first: date, last: date) -> dict:
        with self._tx() as cur:
            return cur.execute(
                "SELECT coalesce(sum(calls), 0) AS calls, coalesce(sum(seconds), 0) AS seconds, "
                "coalesce(sum(sms_count), 0) AS sms_count, coalesce(sum(llm_in), 0) AS llm_in, "
                "coalesce(sum(llm_out), 0) AS llm_out, "
                "coalesce(sum(cost_cents), 0) AS cost_cents "
                "FROM usage_daily WHERE day BETWEEN %s AND %s",
                (first, last),
            ).fetchone()

    def recent_reservations(self, since: datetime) -> list[Reservation]:
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT * FROM reservations WHERE at >= %s ORDER BY at", (since,)
            ).fetchall()
        return [self._reservation(row) for row in rows]

    def claim_day_list(self, day: date) -> bool:
        """True nur beim ersten Aufruf für diesen Tag (auch bei zwei Workern)."""
        with self._tx() as cur:
            return bool(
                cur.execute(
                    "INSERT INTO order_counters (tenant_id, day, last) VALUES (%s, %s, 0) "
                    "ON CONFLICT DO NOTHING",
                    (self.id, date(1900, 1, 1) + (day - date(2000, 1, 1))),
                ).rowcount
            )

    def recent_tickets(self, since: datetime) -> list[Ticket]:
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT id, kind, pii FROM tickets WHERE created_at >= %s ORDER BY created_at",
                (since,),
            ).fetchall()
        return [
            Ticket(row["kind"], id=str(row["id"]), **self._cipher.decrypt(row["pii"], "tickets"))
            for row in rows
        ]

    # ------------------------------------------------ Druckaufträge

    def enqueue_print(self, text: str) -> str:
        content = self._cipher.encrypt(text, "print_jobs")
        with self._tx() as cur:
            row = cur.execute(
                "INSERT INTO print_jobs (tenant_id, content) VALUES (%s, %s) RETURNING id",
                (self.id, content),
            ).fetchone()
        return str(row["id"])

    def next_print_job(self) -> str | None:
        with self._tx() as cur:
            row = cur.execute(
                "SELECT id FROM print_jobs WHERE status IN ('pending', 'sent') "
                "AND content IS NOT NULL ORDER BY created_at LIMIT 1"
            ).fetchone()
        return str(row["id"]) if row else None

    def print_content(self, job_id: str) -> str | None:
        with self._tx() as cur:
            row = cur.execute(
                "UPDATE print_jobs SET status = 'sent', sent_at = now(), attempts = attempts + 1 "
                "WHERE id = %s AND status IN ('pending', 'sent') RETURNING content",
                (uuid.UUID(job_id),),
            ).fetchone()
        if not row or row["content"] is None:
            return None
        return self._cipher.decrypt(row["content"], "print_jobs")

    def mark_printed(self, job_id: str) -> bool:
        # Inhalt sofort löschen: nach dem Druck wird er nicht mehr gebraucht.
        with self._tx() as cur:
            return bool(
                cur.execute(
                    "UPDATE print_jobs SET status = 'printed', printed_at = now(), content = NULL "
                    "WHERE id = %s AND status IN ('pending', 'sent')",
                    (uuid.UUID(job_id),),
                ).rowcount
            )

    def fallback_print_jobs(
        self, older_than: datetime, messages: Callable[[str], list[Message]]
    ) -> list[str]:
        """Überfällige Bons wandern in einer Transaktion in die Warteschlange.

        Der Inhalt wird erst gelöscht, wenn die Ersatznachrichten gespeichert sind.
        """
        moved = []
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT id, content FROM print_jobs WHERE status IN ('pending', 'sent') "
                "AND coalesce(sent_at, created_at) < %s AND content IS NOT NULL "
                "ORDER BY created_at FOR UPDATE SKIP LOCKED",
                (older_than,),
            ).fetchall()
            for row in rows:
                planned = messages(self._cipher.decrypt(row["content"], "print_jobs"))
                if not planned:
                    continue  # ohne Ersatzweg bleibt der Bon in der Druckschlange
                self._enqueue(cur, planned)
                cur.execute(
                    "UPDATE print_jobs SET status = 'fallback', content = NULL WHERE id = %s",
                    (row["id"],),
                )
                moved.append(str(row["id"]))
        return moved

    def printer_polled(self, status_code: str) -> None:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO printer_status (tenant_id, last_poll, status_code) "
                "VALUES (%s, now(), %s) ON CONFLICT (tenant_id) DO UPDATE SET "
                "last_poll = now(), status_code = excluded.status_code",
                (self.id, status_code[:100]),
            )

    def printer_status(self) -> dict | None:
        with self._tx() as cur:
            return cur.execute(
                "SELECT last_poll, status_code, alerted FROM printer_status"
            ).fetchone()

    def set_printer_alerted(self, previous: str, problem: str) -> bool:
        """True, wenn diese Instanz die Meldung übernimmt (verhindert doppelte Warnungen)."""
        with self._tx() as cur:
            # Auch ein Drucker, der sich nie gemeldet hat, braucht eine Zeile.
            cur.execute(
                "INSERT INTO printer_status (tenant_id) VALUES (%s) ON CONFLICT DO NOTHING",
                (self.id,),
            )
            return bool(
                cur.execute(
                    "UPDATE printer_status SET alerted = %s WHERE alerted = %s", (problem, previous)
                ).rowcount
            )

    # ------------------------------------------------ Löschfristen und Audit

    def purge(self, retention_days: int, now: datetime, ticket_days: int | None = None) -> int:
        limit = now - timedelta(days=retention_days)
        # Anliegen enthalten gesprochene Sätze und werden früher gelöscht.
        tickets = now - timedelta(days=min(ticket_days or retention_days, retention_days))
        removed = 0
        with self._tx() as cur:
            for statement, before in (
                ("DELETE FROM orders WHERE pickup_at < %s", limit),
                ("DELETE FROM reservations WHERE at < %s", limit),
                ("DELETE FROM tickets WHERE created_at < %s", tickets),
                ("DELETE FROM calls WHERE started_at < %s", limit),
                ("DELETE FROM print_jobs WHERE created_at < %s", limit),
                ("DELETE FROM outbox WHERE created_at < %s", tickets),
            ):
                removed += cur.execute(statement, (before,)).rowcount
            if removed:
                cur.execute(
                    "SELECT audit_append(%s, 'worker', 'purge', %s)",
                    (self.id, f"rows={removed} older_than_days={retention_days}"),
                )
        return removed

    def audit(self, actor: str, action: str, detail: str = "") -> None:
        with self._tx() as cur:
            cur.execute("SELECT audit_append(%s, %s, %s, %s)", (self.id, actor, action, detail))

    def audit_ok(self) -> bool:
        with self._tx() as cur:
            return (
                cur.execute("SELECT audit_verify(%s) AS bad", (self.id,)).fetchone()["bad"] is None
            )
