"""Bon, CloudPRNT-Protokoll, SMS/E-Mail und Drucker-Wächter."""

import hashlib
import hmac
import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from cofon.api.app import create_app
from cofon.api.context import AppContext
from cofon.engine import DialogEngine
from cofon.models import Message, Order, OrderLine, Ticket
from cofon.outputs import receipt
from cofon.outputs.channels import SendError, SevenSms, WebhookSender
from cofon.outputs.events import Notifier, TenantOutputs
from cofon.worker import Worker
from conftest import NOON, ROOT, Call

URL = "/cloudprnt/demo-imbiss"
AUTH = ("demo-imbiss", "printer-test-token-0123456789")


class Outbox:
    def __init__(self, fail=False):
        self.sms: list[tuple[str, str]] = []
        self.mails: list[tuple[str, str, str]] = []
        self.fail = fail

    async def send(self, to, *parts):
        if self.fail:
            raise SendError("down")
        (self.sms if len(parts) == 1 else self.mails).append((to, *parts))


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("DEMO_IMBISS_PRINTER_TOKEN", AUTH[1])
    monkeypatch.setenv("DEMO_IMBISS_OWNER_SMS", "+491700000001")
    monkeypatch.setenv("DEMO_IMBISS_OWNER_EMAIL", "chef@example.test")
    monkeypatch.setenv("COFON_ALERT_EMAIL", "betrieb@example.test")
    monkeypatch.delenv("COFON_ALERT_SMS", raising=False)


@pytest.fixture
def client(bundle, store, env):
    context = AppContext({"demo-imbiss": bundle}, lambda _id: store)
    return TestClient(create_app(context))


def _order(**kwargs):
    line = OrderLine("doener", "Döner im Brot", 2, 900, "gross", "groß", ["Käse"], ["Zwiebeln"])
    values = dict(
        lines=[line],
        pickup_at=NOON,
        name="Müller",
        phone="+491710000300",
        note="Nussallergie",
        number=7,
        created_at=NOON,
    )
    return Order(**{**values, **kwargs})


def _worker(bundle, store, outbox, clock):
    notifier = Notifier(outbox, outbox)
    return Worker({"demo-imbiss": bundle}, lambda _id: store, notifier, clock=clock)


def test_receipt_layout():
    text = receipt.order("Demo Imbiss", _order(), width=48)
    assert all(len(line) <= 48 for line in text.splitlines())
    for part in ("Nr. 7", "12:00", "OHNE Zwiebeln", "+ Käse", "18,00", "ALLERGIE"):
        assert part in text
    printable = receipt.to_printable(text, umlauts=False)
    assert "Mueller" in printable and printable.isascii()


async def test_dialog_to_printer(bundle, store, client):
    """Vom Anruf bis zum bestätigten Druck."""
    outbox = Outbox()
    engine = DialogEngine(bundle, store, outputs=TenantOutputs(bundle.tenant), clock=lambda: NOON)
    call = await Call(engine).start("+491710000301")
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "ja")
    await engine.finish(call.session)
    assert outbox.sms == [], "im Anruf selbst wird nichts versendet"
    store.print_jobs[0]["at"] = NOON  # sonst wäre der Testbon schon überfällig
    await _worker(bundle, store, outbox, lambda _t: NOON).tick()
    assert [s[0] for s in outbox.sms] == ["+491710000301"]

    poll = client.post(URL, json={"statusCode": "200%20OK"}, auth=AUTH).json()
    assert poll["jobReady"] and poll["mediaTypes"] == ["text/plain"]
    token = poll["jobToken"]
    job = client.get(URL, params={"token": token, "type": "text/plain", "mac": "x"}, auth=AUTH)
    assert job.headers["content-type"].startswith("text/plain")
    assert "Currywurst" in job.text
    done = client.delete(URL, params={"code": "200 OK", "token": token, "mac": "x"}, auth=AUTH)
    assert done.status_code == 200
    assert client.post(URL, json={"statusCode": "200 OK"}, auth=AUTH).json() == {"jobReady": False}


def test_printer_without_paper_gets_no_job(client, store):
    store.enqueue_print("x")
    reply = client.post(URL, json={"statusCode": "410%20Out%20of%20paper"}, auth=AUTH)
    assert reply.json() == {"jobReady": False}
    assert store.printer["status_code"] == "410 Out of paper"


def test_confirm_without_token_is_ignored(client, store):
    job = store.enqueue_print("x")
    client.delete(URL, params={"code": "200 OK"}, auth=AUTH)
    assert store.next_print_job() == job


def test_failed_print_stays_open(client, store):
    job = store.enqueue_print("x")
    client.delete(URL, params={"code": "511", "token": job}, auth=AUTH)
    assert store.next_print_job() == job


@pytest.mark.parametrize(
    ("path", "auth"),
    [
        (URL, None),
        (URL, ("demo-imbiss", "falsch")),
        (URL, ("anderer", AUTH[1])),
        ("/cloudprnt/unbekannt", ("unbekannt", AUTH[1])),
    ],
)
def test_printer_auth(client, path, auth):
    assert client.post(path, json={"statusCode": "200 OK"}, auth=auth).status_code == 401


def test_bad_job_token(client):
    assert client.get(URL, params={"token": "1' OR 1=1"}, auth=AUTH).status_code == 404
    assert client.get(URL, params={"token": str(uuid.uuid4())}, auth=AUTH).status_code == 404


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


async def test_unprinted_job_falls_back_and_survives_send_failure(bundle, store, env):
    outbox = Outbox(fail=True)
    clock = {"now": NOON}
    worker = _worker(bundle, store, outbox, lambda _t: clock["now"])
    store.enqueue_print("BON 7\n" + "!" * 40 + "\nALLERGIE-HINWEIS: Nuss\n" + "!" * 40)
    store.print_jobs[0]["at"] = NOON - timedelta(minutes=5)
    await worker.tick()
    # Versand scheitert: der Bon liegt weiter in der Warteschlange, nichts ist verloren.
    assert len(store.outbox) == 2 and all(e["status"] == "pending" for e in store.outbox)
    assert any("BON 7" in e["message"].text for e in store.outbox)

    outbox.fail = False
    clock["now"] = NOON + timedelta(hours=1)
    await worker.tick()
    [(number, text)] = [s for s in outbox.sms if s[0] == "+491700000001"]
    assert "BON 7" in text and "Nuss" not in text and "bitte Gast anrufen" in text
    assert any("Nuss" in m[2] for m in outbox.mails)
    assert all(e["status"] == "sent" for e in store.outbox)


async def test_permanent_failure_alerts_operator(bundle, store, env):
    outbox = Outbox()
    clock = {"now": NOON}

    class OnlySmsFails(Outbox):
        async def send(self, to, *parts):
            if to == "+491700000001":
                raise SendError("down")
            await outbox.send(to, *parts)

    notifier = Notifier(OnlySmsFails(), OnlySmsFails())
    worker = Worker(
        {"demo-imbiss": bundle}, lambda _i: store, notifier, clock=lambda _t: clock["now"]
    )
    store.printer_polled("200 OK")
    store.printer["last_poll"] = NOON
    store.enqueue([Message("sms", "x", "+491700000001")])
    for hour in range(8):
        clock["now"] = NOON + timedelta(minutes=10 * hour)
        store.printer["last_poll"] = clock["now"]
        await worker.tick()
    assert store.outbox[0]["status"] == "failed"
    assert sum("endgültig nicht zugestellt" in m[1] for m in outbox.mails) == 1


async def test_offline_printer_alerts_once_and_recovers(bundle, store, env):
    outbox = Outbox()
    worker = _worker(bundle, store, outbox, lambda _t: NOON)
    await worker.tick()
    await worker.tick()
    alerts = [m for m in outbox.mails if m[0] == "betrieb@example.test"]
    assert len(alerts) == 1 and "meldet sich nicht" in alerts[0][1]
    store.printer_polled("200 OK")
    store.printer["last_poll"] = NOON
    await worker.tick()
    assert "arbeitet wieder" in outbox.mails[-1][1]


async def test_silent_voice_service_is_reported(bundle, store, env):
    outbox = Outbox()
    beats = {}
    worker = Worker(
        {"demo-imbiss": bundle},
        lambda _i: store,
        Notifier(outbox, outbox),
        clock=lambda _t: NOON,
        beats=lambda: beats,
    )
    await worker.tick()
    await worker.tick()
    assert sum("Telefondienst meldet sich nicht" in m[1] for m in outbox.mails) == 1
    beats["voice:demo-imbiss"] = NOON
    await worker.tick()
    assert "Telefondienst arbeitet wieder" in outbox.mails[-1][1]


def test_ticket_sms_never_carries_free_text(bundle, env):
    messages = TenantOutputs(bundle.tenant).ticket_created(
        Ticket("complaint", "Geheime Details, Nussallergie", "Muster", "+49170000")
    )
    by_kind = {m.kind: m.text for m in messages}
    assert "Geheime" not in by_kind["sms"] and "Geheime Details" in by_kind["email"]


def test_missing_owner_contacts_go_to_operator(bundle, env, monkeypatch):
    monkeypatch.delenv("DEMO_IMBISS_OWNER_SMS")
    monkeypatch.delenv("DEMO_IMBISS_OWNER_EMAIL")
    [message] = TenantOutputs(bundle.tenant).ticket_created(Ticket("callback", "t"))
    assert message.to == "betrieb@example.test"


def test_large_order_sms_says_unconfirmed(bundle, env):
    messages = TenantOutputs(bundle.tenant).order_created(
        _order(needs_callback=True, sms_consent=True)
    )
    guest = [m for m in messages if m.to == "+491710000300"]
    assert "Noch nicht bestätigt" in guest[0].text and "02.12." in guest[0].text


def test_cancel_slip_and_line_width():
    cancelled = receipt.order("Demo", _order(), width=32, cancelled=True)
    assert "nicht zubereiten" in cancelled and "zahlt bei" not in cancelled
    long = receipt.fit(receipt.order("Demo", _order(name="Ayşe Ümüt " * 4), 32), 32, False)
    assert max(len(line) for line in long.splitlines()) <= 32
    assert "Ayse" in long


async def test_seven_sms_request():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"success": "100"})

    sms = SevenSms("key", "CoFon", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await sms.send("+491700000000", "Hallo")
    assert seen[0].headers["x-api-key"] == "key"
    assert b"to=%2B491700000000" in seen[0].content

    rejected = httpx.MockTransport(lambda r: httpx.Response(200, json={"success": "900"}))
    failing = SevenSms("key", "CoFon", httpx.AsyncClient(transport=rejected))
    with pytest.raises(SendError):
        await failing.send("+491700000000", "x")


async def test_preorder_waits_for_opening(bundle, store, env):
    outbox = Outbox()
    clock = {"now": NOON.replace(hour=9)}
    worker = _worker(bundle, store, outbox, lambda _t: clock["now"])
    store.enqueue_print("VORBESTELLUNG")
    store.print_jobs[0]["at"] = NOON.replace(hour=8)
    for moment in (NOON.replace(hour=9), NOON.replace(hour=11, minute=1)):
        clock["now"] = moment
        await worker.tick()
    assert store.next_print_job()
    clock["now"] = NOON.replace(hour=11, minute=10)
    await worker.tick()
    assert store.next_print_job() is None


def test_short_printer_token_is_refused(client, monkeypatch):
    monkeypatch.setenv("DEMO_IMBISS_PRINTER_TOKEN", "kurz")
    reply = client.post(URL, json={"statusCode": "200 OK"}, auth=("demo-imbiss", "kurz"))
    assert reply.status_code == 401


async def test_webhook_is_signed_and_has_no_content(bundle, env, monkeypatch):
    tenant = bundle.tenant.model_copy(deep=True)
    tenant.notifications.webhook_url_env = "DEMO_HOOK"
    monkeypatch.setenv("DEMO_HOOK", "https://example.test/hook")
    [hook] = [
        m for m in TenantOutputs(tenant).order_created(_order(id="abc")) if m.kind == "webhook"
    ]
    assert "Müller" not in hook.text and "1710000300" not in hook.text

    seen = []
    transport = httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(204))
    sender = WebhookSender(
        lambda _t: "geheim", httpx.AsyncClient(transport=transport), now=lambda: 5
    )
    await Notifier(None, None, sender).deliver(hook)
    expected = hmac.new(b"geheim", f"5.{hook.text}".encode(), hashlib.sha256).hexdigest()
    assert seen[0].headers["cofon-signature"] == f"v1={expected}"
    with pytest.raises(SendError):
        await sender.send("http://example.test/hook", "demo-imbiss", "{}")


def test_tenant_texts_can_only_replace_texts():
    from cofon.config import ConfigError, apply_texts, flows_dir, load_flows

    flows = load_flows(flows_dir(ROOT, "gastro"))
    apply_texts(flows, {"router.ask.prompt": "Hallo, was darf es sein?"}, "t")
    assert flows["router"].states["ask"].prompt.startswith("Hallo")
    for bad in ("router.ask.block", "router.ask.routes", "router.nix.prompt"):
        with pytest.raises(ConfigError):
            apply_texts(flows, {bad: "x"}, "t")
