"""Postgres-Speicher mit Row-Level-Security und verschlüsselten Feldern."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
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
from cofon.models import CallRecord, LiveState, Order, OrderLine, Reservation, Ticket

APP_ROLE = "cofon_app"


# ---------------------------------------------------------------- Einrichtung (Eigentümer)


def migrate(owner_url: str, app_password: str | None = None) -> list[str]:
    applied: list[str] = []
    with psycopg.connect(owner_url, autocommit=True) as conn:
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
                "SELECT password_hash, totp_secret FROM admin_users WHERE username = %s",
                (username,),
            ).fetchone()
        if not row:
            return None
        secret = open_sealed(self.db._master, bytes(row[1]), f"totp:{username}").decode()
        return AdminUser(username, row[0], secret)

    def use_totp_step(self, username: str, step: int) -> bool:
        with self.db.pool.connection() as conn:
            return bool(
                conn.execute(
                    "UPDATE admin_users SET last_totp = %s WHERE username = %s AND last_totp < %s",
                    (step, username, step),
                ).rowcount
            )


def save_admin_user(
    owner_url: str, master_key: bytes, username: str, password_hash: str, totp_secret: str
) -> None:
    sealed = seal(master_key, totp_secret.encode(), f"totp:{username}")
    with psycopg.connect(owner_url) as conn:
        conn.execute(
            "INSERT INTO admin_users (username, password_hash, totp_secret) VALUES (%s, %s, %s) "
            "ON CONFLICT (username) DO UPDATE SET password_hash = excluded.password_hash, "
            "totp_secret = excluded.totp_secret, last_totp = 0",
            (username, password_hash, sealed),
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

    def live_state(self) -> LiveState:
        with self._tx() as cur:
            row = cur.execute(
                "SELECT sold_out, wait_minutes, paused_until FROM tenant_state"
            ).fetchone()
        if not row:
            return LiveState()
        return LiveState(set(row["sold_out"]), row["wait_minutes"], row["paused_until"])

    def set_live_state(self, state: LiveState, actor: str) -> None:
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO tenant_state (tenant_id, sold_out, wait_minutes, paused_until) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (tenant_id) DO UPDATE SET "
                "sold_out = excluded.sold_out, wait_minutes = excluded.wait_minutes, "
                "paused_until = excluded.paused_until",
                (self.id, sorted(state.sold_out), state.wait_minutes, state.paused_until),
            )
            detail = (
                f"sold_out={','.join(sorted(state.sold_out))} wait={state.wait_minutes} "
                f"paused_until={state.paused_until.isoformat() if state.paused_until else ''}"
            )
            cur.execute("SELECT audit_append(%s, %s, 'switches', %s)", (self.id, actor, detail))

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
                "SELECT count(*) AS n FROM orders WHERE phone_hmac = %s AND created_at >= %s",
                (key, since),
            ).fetchone()["n"]

    def create_order(self, order: Order) -> Order:
        pii = self._cipher.encrypt(
            {"name": order.name, "phone": order.phone, "note": order.note}, "orders"
        )
        key = self._cipher.lookup(order.phone)
        day: date = order.pickup_at.astimezone(self.tz).date()
        with self._tx() as cur:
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

    def cancel_order(self, order_id: str) -> bool:
        with self._tx() as cur:
            return bool(
                cur.execute(
                    "UPDATE orders SET status = 'cancelled' WHERE id = %s AND status = 'open'",
                    (uuid.UUID(order_id),),
                ).rowcount
            )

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
        )

    def reserved_guests(self, start: datetime, end: datetime) -> int:
        length = timedelta(minutes=self.reservation_minutes)
        with self._tx() as cur:
            return cur.execute(
                "SELECT coalesce(sum(party), 0) AS n FROM reservations "
                "WHERE status = 'open' AND at < %s AND at > %s",
                (end, start - length),
            ).fetchone()["n"]

    def create_reservation(self, reservation: Reservation) -> Reservation:
        pii = self._cipher.encrypt(
            {"name": reservation.name, "phone": reservation.phone, "note": reservation.note},
            "reservations",
        )
        with self._tx() as cur:
            row = cur.execute(
                "INSERT INTO reservations (tenant_id, at, party, phone_hmac, pii) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                (
                    self.id,
                    reservation.at,
                    reservation.party,
                    self._cipher.lookup(reservation.phone),
                    pii,
                ),
            ).fetchone()
        return self._reservation(row)

    def find_open_reservation(self, phone: str, now: datetime) -> Reservation | None:
        key = self._cipher.lookup(phone)
        with self._tx() as cur:
            row = cur.execute(
                "SELECT * FROM reservations WHERE phone_hmac = %s AND status = 'open' "
                "AND at > %s ORDER BY at LIMIT 1",
                (key, now),
            ).fetchone()
        return self._reservation(row) if row else None

    def cancel_reservation(self, reservation_id: str) -> bool:
        with self._tx() as cur:
            return bool(
                cur.execute(
                    "UPDATE reservations SET status = 'cancelled' "
                    "WHERE id = %s AND status = 'open'",
                    (uuid.UUID(reservation_id),),
                ).rowcount
            )

    # ------------------------------------------------ Anliegen und Anrufe

    def create_ticket(self, ticket: Ticket) -> Ticket:
        pii = self._cipher.encrypt(
            {"text": ticket.text, "name": ticket.name, "phone": ticket.phone}, "tickets"
        )
        with self._tx() as cur:
            row = cur.execute(
                "INSERT INTO tickets (tenant_id, kind, pii) VALUES (%s, %s, %s) RETURNING id",
                (self.id, ticket.kind, pii),
            ).fetchone()
        return Ticket(ticket.kind, ticket.text, ticket.name, ticket.phone, str(row["id"]))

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

    def overdue_print_jobs(self, older_than: datetime) -> list[tuple[str, str]]:
        """Übergibt überfällige Aufträge genau einmal an den Ersatzweg."""
        with self._tx() as cur:
            rows = cur.execute(
                "SELECT id, content FROM print_jobs WHERE status IN ('pending', 'sent') "
                "AND created_at < %s AND content IS NOT NULL ORDER BY created_at "
                "FOR UPDATE SKIP LOCKED",
                (older_than,),
            ).fetchall()
            for row in rows:
                cur.execute(
                    "UPDATE print_jobs SET status = 'fallback', content = NULL WHERE id = %s",
                    (row["id"],),
                )
        return [
            (str(row["id"]), self._cipher.decrypt(row["content"], "print_jobs")) for row in rows
        ]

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

    def purge(self, retention_days: int, now: datetime) -> int:
        limit = now - timedelta(days=retention_days)
        removed = 0
        with self._tx() as cur:
            for statement in (
                "DELETE FROM orders WHERE pickup_at < %s",
                "DELETE FROM reservations WHERE at < %s",
                "DELETE FROM tickets WHERE created_at < %s",
                "DELETE FROM calls WHERE started_at < %s",
                "DELETE FROM print_jobs WHERE created_at < %s",
            ):
                removed += cur.execute(statement, (limit,)).rowcount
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
