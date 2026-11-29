"""Läuft gegen echtes Postgres: COFON_TEST_DATABASE_URL oder (lokal) pgserver."""

import os
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from psycopg import conninfo

from cofon import cli
from cofon.data import crypto
from cofon.data.postgres import Database, delete_tenant, migrate, provision_tenant
from cofon.engine import DialogEngine
from cofon.models import LiveState, Message, Order, OrderLine, Reservation, Ticket
from conftest import NOON, ROOT, Call

APP_PASSWORD = "test-only-password"


@pytest.fixture(scope="module")
def owner_url(tmp_path_factory):
    server = None
    base = os.environ.get("COFON_TEST_DATABASE_URL")
    if not base:
        pgserver = pytest.importorskip("pgserver")
        server = pgserver.get_server(tmp_path_factory.mktemp("pg"))
        base = server.get_uri()
    name = f"cofon_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    url = conninfo.make_conninfo(base, dbname=name)
    migrate(url, APP_PASSWORD)
    yield url
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")
    if server:
        server.cleanup()


@pytest.fixture(scope="module")
def master():
    return crypto.parse_master_key(crypto.new_key())


@pytest.fixture(scope="module")
def app_url(owner_url):
    return conninfo.make_conninfo(owner_url, user="cofon_app", password=APP_PASSWORD)


@pytest.fixture(scope="module")
def db(owner_url, app_url, master):
    for tenant in ("alpha", "beta"):
        provision_tenant(owner_url, master, tenant)
    database = Database(app_url, master)
    yield database
    database.close()


@pytest.fixture
def alpha(db):
    return db.tenant("alpha", "Europe/Berlin")


@pytest.fixture
def beta(db):
    return db.tenant("beta", "Europe/Berlin")


def _order(phone="+491710000100", name="Geheimname"):
    return Order(
        lines=[OrderLine("cola", "Cola", 2, 250)],
        pickup_at=NOON + timedelta(minutes=30),
        name=name,
        phone=phone,
        note="Nussallergie",
        created_at=NOON,
    )


def test_migration_is_idempotent(owner_url):
    assert migrate(owner_url) == []


def test_orders_are_isolated_and_encrypted(owner_url, db, alpha, beta):
    saved = alpha.create_order(_order())
    assert saved.number >= 1 and saved.total_cents == 500
    assert alpha.find_open_order("+491710000100", NOON).name == "Geheimname"
    assert beta.find_open_order("+491710000100", NOON) is None
    assert not beta.cancel_order(saved.id)

    # Ohne Mandantenkontext sieht die App-Rolle nichts.
    with db.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
    with db.tenant_tx("beta") as cur:
        assert cur.execute("SELECT count(*) AS n FROM orders").fetchone()["n"] == 0

    # Selbst der Datenbank-Eigentümer sieht keine Klartext-Namen.
    with psycopg.connect(owner_url) as conn:
        conn.execute("SELECT set_config('app.tenant_id', 'alpha', true)")
        dump = repr(conn.execute("SELECT * FROM orders").fetchall())
    assert "Geheimname" not in dump and "1710000100" not in dump and "Nuss" not in dump


def test_app_cannot_write_into_other_tenant(db, alpha):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant_tx("alpha") as cur:
            cur.execute("INSERT INTO tickets (tenant_id, kind, pii) VALUES ('beta', 'x', 'x')")


def test_ciphertext_cannot_be_moved_between_tenants(db, alpha):
    blob = db.cipher("alpha").encrypt({"a": 1}, "orders")
    with pytest.raises(Exception, match=r".*"):
        db.cipher("beta").decrypt(blob, "orders")


def test_audit_log_is_append_only(owner_url, db, alpha):
    alpha.audit("test", "something")
    alpha.audit("test", "else")
    assert alpha.audit_ok()
    for url_statement in ("UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(psycopg.Error):
            with db.tenant_tx("alpha") as cur:
                cur.execute(url_statement)
        with pytest.raises(psycopg.Error):
            with psycopg.connect(owner_url) as conn:
                conn.execute("SELECT set_config('app.tenant_id', 'alpha', true)")
                conn.execute(url_statement)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant_tx("alpha") as cur:
            cur.execute(
                "INSERT INTO audit_log (tenant_id, at, actor, action, detail, prev_hash, hash) "
                "VALUES ('alpha', now(), 'x', 'x', '', 'x', 'x')"
            )
    assert alpha.audit_ok()


def test_retention_and_usage(alpha):
    old = _order(phone="+491710000101")
    old.pickup_at = NOON - timedelta(days=40)
    alpha.create_order(old)
    alpha.create_reservation(
        Reservation(at=NOON + timedelta(days=3), party=2, name="N", phone="+491710000102")
    )
    removed = alpha.purge(30, NOON)
    assert removed >= 1
    assert alpha.find_open_reservation("+491710000102", NOON)
    assert alpha.reserved_guests(NOON + timedelta(days=3), NOON + timedelta(days=3, hours=2)) == 2


def test_switches(alpha, beta):
    alpha.set_live_state(LiveState({"pommes"}, 30, None), "test")
    assert alpha.live_state().sold_out == {"pommes"}
    assert beta.live_state().sold_out == set()


def test_print_queue(alpha, beta):
    job = alpha.enqueue_print("BON Geheimname")
    assert beta.next_print_job() is None
    assert alpha.next_print_job() == job
    assert alpha.print_content(job) == "BON Geheimname"
    assert alpha.mark_printed(job)
    assert alpha.next_print_job() is None
    late = alpha.enqueue_print("zu spät")
    future = NOON + timedelta(days=3650)
    plan = lambda bon: [Message("sms", bon, "+49170")]  # noqa: E731
    assert alpha.fallback_print_jobs(future, lambda _b: []) == []
    assert alpha.fallback_print_jobs(future, plan) == [late]
    assert alpha.fallback_print_jobs(future, plan) == []
    [(message_id, message, attempt)] = alpha.claim_messages(future)
    assert (message.text, message.to, attempt) == ("zu spät", "+49170", 1)
    assert alpha.claim_messages(future) == []  # schon reserviert
    assert not alpha.finish_message(message_id, "down")
    assert alpha.claim_messages(future + timedelta(minutes=2))[0][2] == 2
    alpha.finish_message(message_id)
    assert alpha.claim_messages(future + timedelta(days=1)) == []


async def test_dialog_against_postgres(bundle, owner_url, db, master):
    provision_tenant(owner_url, master, bundle.tenant.id)
    store = db.tenant(bundle.tenant.id, bundle.tenant.timezone)
    engine = DialogEngine(bundle, store, clock=lambda: NOON)
    call = await Call(engine).start("+491710000103")
    await call.say("zwei Cola", "das war's", "ja", "gleich", "Muster", "ja", "nein")
    record = await engine.finish(call.session)
    assert record.outcome == "ordered", call.transcript
    assert store.find_open_order("+491710000103", NOON).total_cents == 500
    usage = store.usage(date(2026, 12, 1), date(2026, 12, 31))
    assert usage["calls"] == 1
    store.create_ticket(Ticket("callback", "x", "y", "+49170"))
    assert store.calls()[0]["outcome"] == "ordered"


def test_tenant_deletion_removes_data(owner_url, db, master):
    provision_tenant(owner_url, master, "gamma")
    db.tenant("gamma", "Europe/Berlin").create_order(_order())
    assert delete_tenant(owner_url, "gamma")
    with db.tenant_tx("gamma") as cur:
        assert cur.execute("SELECT count(*) AS n FROM orders").fetchone()["n"] == 0


def test_cli_setup_usage_and_break_glass(owner_url, app_url, monkeypatch, capsys):
    monkeypatch.setenv("COFON_ADMIN_DATABASE_URL", owner_url)
    monkeypatch.setenv("COFON_DATABASE_URL", app_url)
    monkeypatch.setenv("COFON_MASTER_KEY", crypto.new_key())
    monkeypatch.setenv("COFON_DB_APP_PASSWORD", APP_PASSWORD)
    # Frisch anlegen: der Hauptschlüssel dieses Tests ist ein anderer.
    delete_tenant(owner_url, "demo-imbiss")
    base = ["--root", str(ROOT)]
    assert cli.main([*base, "db", "setup"]) == 0
    assert cli.main([*base, "usage", "2026-12"]) == 0
    assert "demo-imbiss;2026-12;" in capsys.readouterr().out
    assert cli.main([*base, "db", "purge"]) == 0
    assert cli.main([*base, "tenant-delete", "demo-imbiss"]) == 2
    reason = "Test der Einsicht"
    assert cli.main([*base, "break-glass", "demo-imbiss", "--reason", reason]) == 0


def test_admin_user_and_system_audit(owner_url, db, master):
    from cofon.data.postgres import save_admin_user

    save_admin_user(owner_url, master, "chef", "hash", "JBSWY3DPEHPK3PXP")
    users = db.admin_users()
    assert users.get("chef").totp_secret == "JBSWY3DPEHPK3PXP"
    assert users.get("nobody") is None
    assert users.use_totp_step("chef", 10)
    assert not users.use_totp_step("chef", 10)
    db.audit_system("admin:chef", "login")
    with psycopg.connect(owner_url) as conn:
        stored = conn.execute("SELECT totp_secret FROM admin_users").fetchone()[0]
    assert b"JBSWY3DP" not in bytes(stored)


def test_result_and_messages_are_one_transaction(alpha):
    def broken(_saved):
        raise RuntimeError("Planung fehlgeschlagen")

    before = len(alpha.recent_orders(NOON - timedelta(days=1)))
    with pytest.raises(RuntimeError):
        alpha.create_order(_order(phone="+491710000150"), broken)
    assert len(alpha.recent_orders(NOON - timedelta(days=1))) == before


def test_capacity_and_replacement(alpha):
    at = NOON + timedelta(days=20)
    first = alpha.create_reservation(
        Reservation(at=at, party=6, name="A", phone="+491710000151"), capacity=8
    )
    other = Reservation(at=at, party=3, name="B", phone="+491710000152")
    assert alpha.create_reservation(other, capacity=8) is None
    changed = alpha.create_reservation(
        Reservation(at=at, party=8, name="A", phone="+491710000151"),
        capacity=8,
        replaces=first.id,
    )
    assert changed and alpha.find_open_reservation("+491710000151", NOON).party == 8
    saved = alpha.create_order(_order(phone="+491710000153"))
    newer = alpha.change_order(saved.id, _order(phone="+491710000153", name="Neu"))
    assert newer.name == "Neu" and alpha.change_order(saved.id, _order()) is None


def test_app_role_cannot_create_temporary_objects(db):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.tenant_tx("alpha") as cur:
            cur.execute("CREATE TEMPORARY TABLE audit_log (x int)")


def test_day_list_claim(alpha):
    assert alpha.claim_day_list(date(2026, 12, 2))
    assert not alpha.claim_day_list(date(2026, 12, 2))
    assert alpha.recent_reservations(NOON) is not None
    assert alpha.recent_tickets(NOON - timedelta(days=1)) is not None
