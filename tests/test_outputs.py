"""Bon, CloudPRNT-Protokoll, SMS/E-Mail und Drucker-Wächter."""

import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from cofon.api.app import create_app
from cofon.api.context import AppContext
from cofon.engine import DialogEngine
from cofon.models import Order, OrderLine, Ticket
from cofon.outputs import receipt
from cofon.outputs.channels import SendError, SevenSms
from cofon.outputs.events import Notifier, TenantEvents
from cofon.worker import Worker
from conftest import NOON, Call

URL = "/cloudprnt/demo-imbiss"
AUTH = ("demo-imbiss", "printer-test-token")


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
    events = TenantEvents(bundle.tenant, store, Notifier(outbox, outbox))
    engine = DialogEngine(bundle, store, events=events, clock=lambda: NOON)
    call = await Call(engine).start("+491710000301")
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "ja")
    record = await engine.finish(call.session)
    assert record.sms_count == 1
    assert outbox.sms[0][0] == "+491710000301"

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


async def test_unprinted_job_falls_back_to_sms(bundle, store, env):
    outbox = Outbox()
    worker = _worker(bundle, store, outbox, lambda _t: NOON)
    store.enqueue_print("BON 7")
    store.print_jobs[0]["at"] = NOON - timedelta(minutes=5)
    await worker.tick()
    await worker.tick()
    assert [s for s in outbox.sms if s[1] == "BON 7"] == [("+491700000001", "BON 7")]
    assert any("Bon nicht gedruckt" in m[1] for m in outbox.mails)
    assert store.extra_sms == 1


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


async def test_send_failure_does_not_break_call(bundle, store, env):
    outbox = Outbox(fail=True)
    events = TenantEvents(bundle.tenant, store, Notifier(outbox, outbox))
    assert await events.ticket_created(Ticket("callback", "t", "N", "+49170")) == 0
    assert await events.order_created(_order(sms_consent=True)) == 0
    assert store.print_jobs


async def test_ticket_sms_is_minimal_when_mail_works(bundle, store, env):
    outbox = Outbox()
    events = TenantEvents(bundle.tenant, store, Notifier(outbox, outbox))
    await events.ticket_created(Ticket("complaint", "Geheime Details", "Muster", "+49170000"))
    assert "Geheime Details" not in outbox.sms[0][1]
    assert "Geheime Details" in outbox.mails[0][2]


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
