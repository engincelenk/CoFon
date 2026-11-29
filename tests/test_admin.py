"""Admin-Oberfläche: Anmeldung nur mit TOTP, CSRF, Schalter wirken."""

import re
from datetime import datetime

import pyotp
import pytest
from fastapi.testclient import TestClient

from cofon.api.admin import Admin
from cofon.api.app import create_app
from cofon.api.auth import AdminUser, MemoryAdminUsers, Sessions, Throttle, hasher, verify_login
from cofon.api.context import AppContext
from cofon.models import CallRecord

PASSWORD = "test-passwort-nur-fuer-tests"
SECRET = pyotp.random_base32()


@pytest.fixture
def users():
    return MemoryAdminUsers(AdminUser("chef", hasher.hash(PASSWORD), SECRET))


@pytest.fixture
def audit():
    return []


@pytest.fixture
def client(bundle, store, users, audit):
    admin = Admin(
        users=users,
        sessions=Sessions("x" * 44),
        throttle=Throttle(),
        audit=lambda *args: audit.append(args),
    )
    app = create_app(AppContext({"demo-imbiss": bundle}, lambda _id: store), admin)
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


def login(client, password=PASSWORD, code=None):
    data = {"username": "chef", "password": password, "code": code or pyotp.TOTP(SECRET).now()}
    return client.post("/admin/login", data=data)


def csrf(client):
    page = client.get("/admin/tenant/demo-imbiss").text
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def test_pages_require_login(client):
    for path in ("/admin", "/admin/tenant/demo-imbiss"):
        reply = client.get(path)
        assert reply.status_code == 303 and reply.headers["location"] == "/admin/login"
    reply = client.post("/admin/tenant/demo-imbiss/switches", data={"csrf": "x"})
    assert reply.status_code == 303


def test_password_alone_is_not_enough(client):
    assert login(client, code="000000").status_code == 401
    assert login(client, password="falsch-falsch-falsch").status_code == 401


def test_login_and_overview(client, audit, store):
    store.record_call(CallRecord(datetime.now().astimezone(), 90, "ordered", 1, 0, 0, 9.5))
    reply = login(client)
    assert reply.status_code == 303
    cookie = reply.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    page = client.get("/admin")
    assert "Demo Imbiss" in page.text and "Anrufe heute: 1" in page.text
    assert page.headers["content-security-policy"].startswith("default-src 'none'")
    assert "ordered" in client.get("/admin/tenant/demo-imbiss").text
    assert audit == [("admin:chef", "login", "")]


def test_totp_code_cannot_be_reused(users):
    code = pyotp.TOTP(SECRET).at(1_000_000)
    assert verify_login(users, "chef", PASSWORD, code, at=1_000_000)
    assert not verify_login(users, "chef", PASSWORD, code, at=1_000_000)
    assert not verify_login(users, "niemand", PASSWORD, code, at=1_000_000)


def test_login_throttle(client):
    for _ in range(5):
        assert login(client, password="falsch-falsch-falsch").status_code == 401
    assert login(client).status_code == 429


def test_switches_take_effect(client, store):
    login(client)
    data = {
        "csrf": csrf(client),
        "sold_out": ["pommes", "erfunden"],
        "wait_minutes": "45",
        "pause": "20",
    }
    assert client.post("/admin/tenant/demo-imbiss/switches", data=data).status_code == 303
    state = store.live_state()
    assert state.sold_out == {"pommes"} and state.wait_minutes == 45 and state.paused_until
    data = {"csrf": csrf(client), "pause": "resume"}
    client.post("/admin/tenant/demo-imbiss/switches", data=data)
    assert store.live_state().paused_until is None and not store.live_state().sold_out


def test_csrf_is_required(client, store):
    login(client)
    reply = client.post("/admin/tenant/demo-imbiss/switches", data={"csrf": "falsch"})
    assert reply.status_code == 403
    assert not store.live_state().sold_out


def test_forged_cookie_is_rejected(client):
    forged = Sessions("y" * 44).issue("chef")
    client.cookies.set("cofon_admin", forged)
    assert client.get("/admin").status_code == 303


def test_logout_invalidates_the_old_cookie(client, users):
    login(client)
    old = client.cookies.get("cofon_admin")
    client.post("/admin/logout", data={"csrf": csrf(client)})
    client.cookies.set("cofon_admin", old)
    assert client.get("/admin").status_code == 303


def test_session_has_a_maximum_lifetime():
    now = {"t": 1_000_000}
    sessions = Sessions("x" * 44, now=lambda: now["t"])
    token = sessions.issue("chef")
    first = sessions.read(token)
    for _ in range(30):
        now["t"] += 20 * 60
        session = sessions.read(token)
        if session is None:
            break
        token = sessions.issue("chef", 1, session["c"], session["s"])
    assert sessions.read(token) is None
    assert now["t"] - first["s"] <= 9 * 60 * 60


def test_strangers_cannot_lock_out_the_operator(users):
    throttle = Throttle()
    for _ in range(5):
        throttle.fail("user:chef:203.0.113.9")
    assert not throttle.blocked("user:chef:198.51.100.1")


def test_totp_rejects_unicode_digits(users):
    assert not verify_login(users, "chef", PASSWORD, "١٢٣٤٥٦")


def test_config_view_shows_no_secrets_and_only_for_owner(client, users, monkeypatch):
    monkeypatch.setenv("DEMO_IMBISS_PRINTER_TOKEN", "streng-geheimer-wert-1234567890")
    login(client)
    page = client.get("/admin/tenant/demo-imbiss/config").text
    assert "DEMO_IMBISS_PRINTER_TOKEN: gesetzt" in page and "30 Tage" in page
    assert "streng-geheimer" not in page
    users.users["chef"].role = "support"
    assert client.get("/admin/tenant/demo-imbiss/config").status_code == 403
    assert client.get("/admin/tenant/demo-imbiss").status_code == 200


def test_switches_expire_unless_permanent(client, store):
    login(client)
    client.post(
        "/admin/tenant/demo-imbiss/switches", data={"csrf": csrf(client), "sold_out": ["pommes"]}
    )
    assert store.state.expires_at is not None
    client.post(
        "/admin/tenant/demo-imbiss/switches",
        data={"csrf": csrf(client), "sold_out": ["pommes"], "permanent": "1"},
    )
    assert store.state.expires_at is None


def test_unknown_tenant(client):
    login(client)
    assert client.get("/admin/tenant/gibtsnicht").status_code == 404
