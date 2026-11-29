"""Simulierte Gespräche mit erfundenen Daten."""

from datetime import timedelta

from cofon.engine.core import AI_DISCLOSURE
from cofon.models import LiveState
from conftest import NOON


async def test_order_complete(make_call, store):
    call = await make_call(caller="+491710000000")
    assert AI_DISCLOSURE in call.reply.text
    await call.say("Ich möchte zwei Döner und eine Cola bestellen")
    assert "klein oder groß" in call.reply.text, call.transcript
    await call.say("groß", "das war's")
    assert "18 Euro 50" in call.reply.text, call.transcript
    await call.say("ja", "so schnell wie möglich", "Mein Name ist Muster")
    assert "Nummer" in call.reply.text, call.transcript
    await call.say("ja")
    assert "SMS" in call.reply.text, call.transcript
    await call.say("ja")
    assert call.reply.done, call.transcript

    [order] = store.orders
    assert order.total_cents == 1850
    assert order.phone == "+491710000000"
    assert order.name == "Muster"
    assert order.sms_consent
    assert order.pickup_at == NOON + timedelta(minutes=20)
    assert [(line.item_id, line.qty, line.variant_id) for line in order.lines] == [
        ("cola", 1, None),
        ("doener", 2, "gross"),
    ]


async def test_order_extras_removal_and_change(make_call, store):
    call = await make_call(caller="+491710000001")
    await call.say(
        "Einen großen Döner mit extra Käse ohne Zwiebeln und eine kleine Pommes mit Mayo"
    )
    await call.say("nein danke")
    assert "ohne Zwiebeln" in call.reply.text, call.transcript
    assert "12 Euro 50" in call.reply.text, call.transcript
    await call.say("nein")
    assert "ändern" in call.reply.text, call.transcript
    await call.say("Die Pommes bitte streichen", "nein, das war's")
    assert "9 Euro" in call.reply.text, call.transcript
    await call.say("ja", "in 40 Minuten", "Beispiel", "ja", "nein")
    [order] = store.orders
    assert order.total_cents == 900
    assert order.pickup_at == NOON + timedelta(minutes=40)
    assert not order.sms_consent
    assert order.lines[0].removed == ["Zwiebeln"]
    assert order.lines[0].extras == ["Käse"]


async def test_sold_out_and_wait_override(make_call, store):
    store.state = LiveState(sold_out={"pommes"}, wait_minutes=45)
    call = await make_call()
    await call.say("Ich hätte gern eine große Pommes und eine Currywurst")
    assert "ausverkauft" in call.reply.text, call.transcript
    await call.say("nein danke", "ja")
    assert "um 12 Uhr 45" in call.reply.text, call.transcript


async def test_paused_rejects_orders(make_call, store):
    store.state = LiveState(paused_until=NOON + timedelta(minutes=30))
    call = await make_call()
    await call.say("Ich möchte etwas bestellen")
    assert "zurückrufen" in call.reply.text, call.transcript
    assert not store.orders


async def test_closed_offers_preorder(make_call):
    call = await make_call(at=NOON.replace(hour=15))
    await call.say("Ich möchte bestellen")
    assert "Vorbestellung" in call.reply.text, call.transcript


async def test_too_early_pickup_is_rejected(make_call):
    call = await make_call()
    await call.say("eine Currywurst", "das war's", "ja", "in 5 Minuten")
    assert "Frühestens" in call.reply.text, call.transcript


async def test_allergy_is_noted_but_not_judged(make_call, store):
    call = await make_call(caller="+491710000002")
    await call.say("eine Currywurst", "Ich habe eine Nussallergie")
    assert "nicht zusagen" in call.reply.text, call.transcript
    await call.say("das war's", "ja", "gleich", "Muster", "ja", "nein")
    assert "Nussallergie" in store.orders[0].note


async def test_large_order_needs_callback(make_call, store):
    call = await make_call(caller="+491710000003")
    await call.say("zwölf Currywurst", "das war's", "ja")
    assert "größere Bestellung" in call.reply.text, call.transcript
    await call.say("gleich", "Muster", "ja", "nein")
    assert store.orders[0].needs_callback


async def test_reservation(make_call, store):
    call = await make_call(caller="+491710000004")
    await call.say("Ich möchte einen Tisch reservieren")
    await call.say("am Freitag", "um 19 Uhr", "vier Personen", "Beispiel", "ja")
    assert "Soll ich so reservieren" in call.reply.text, call.transcript
    await call.say("ja", "nein")
    [res] = store.reservations
    assert (res.at.day, res.at.hour, res.party) == (4, 19, 4), call.transcript


async def test_reservation_full_offers_alternative(make_call, store, bundle):
    from cofon.models import Reservation

    friday_19 = NOON.replace(day=4, hour=19)
    for _ in range(4):
        store.create_reservation(Reservation(at=friday_19, party=7, name="X", phone="+49170"))
    call = await make_call(caller="+491710000005")
    await call.say("Tisch reservieren", "Freitag", "19 Uhr", "fünf Personen")
    assert "belegt" in call.reply.text and "Frei wäre" in call.reply.text, call.transcript


async def test_group_becomes_ticket(make_call, store):
    call = await make_call(caller="+491710000006")
    await call.say("Tisch reservieren", "Freitag", "19 Uhr", "zwölf Personen")
    assert "Chef" in call.reply.text, call.transcript
    await call.say("Geburtstag am Freitag", "Muster", "ja")
    assert not store.reservations
    [ticket] = store.tickets
    assert ticket.kind == "group"
    assert "Personen: 12" in ticket.text


async def test_cancel_order(make_call, store):
    first = await make_call(caller="+491710000007")
    await first.say("eine Currywurst", "das war's", "ja", "in 60 Minuten", "Muster", "ja", "nein")
    call = await make_call(caller="+491710000007")
    await call.say("Ich möchte stornieren")
    assert "Bestellung" in call.reply.text, call.transcript
    await call.say("ja")
    assert store.orders[0].status == "cancelled"


async def test_info_hours_price_faq(make_call):
    call = await make_call()
    await call.say("Wann habt ihr geöffnet?")
    assert "von 11 bis 14:30 Uhr" in call.reply.text, call.transcript
    await call.say("Was kostet ein Döner?")
    assert "groß 8 Euro" in call.reply.text, call.transcript
    await call.say("Kann man bei euch parken?")
    assert "vor dem Laden" in call.reply.text, call.transcript
    await call.say("nein danke")
    assert call.reply.done, call.transcript


async def test_complaint(make_call, store):
    call = await make_call(caller="+491710000008")
    await call.say(
        "Ich möchte mich beschweren", "Der Chef hat mein Essen vergessen", "Muster", "ja"
    )
    [ticket] = store.tickets
    assert ticket.kind == "complaint"
    assert "vergessen" in ticket.text


async def test_not_understood_leads_to_callback(make_call, store):
    call = await make_call(caller="+491710000009")
    await call.say("blubb", "blubb", "blubb")
    assert "zurückrufen" in call.reply.text, call.transcript
    await call.say("Frage zu einer Rechnung", "Muster", "ja")
    assert store.tickets[0].kind == "callback"


async def test_emergency(make_call, store):
    call = await make_call()
    await call.say("Hilfe, ein Notfall, jemand bekommt keine Luft")
    assert "112" in call.reply.text
    assert store.tickets[0].kind == "emergency"


async def test_daily_limit(make_call, store):
    for _ in range(3):
        call = await make_call(caller="+491710000010")
        await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "nein")
    call = await make_call(caller="+491710000010")
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "nein")
    assert len(store.orders) == 3
    assert store.tickets[-1].kind == "callback"


async def test_call_record_has_only_technical_data(make_call, store):
    call = await make_call()
    await call.say("Wann habt ihr offen?")
    await call.engine.finish(call.session)
    await call.engine.finish(call.session)
    [record] = store.calls_made
    assert record.outcome == "info"
    assert "offen" not in repr(record)


async def test_allergy_sentence_is_not_a_misunderstanding(make_call):
    call = await make_call()
    await call.say("eine Currywurst", "Ich habe eine Nussallergie")
    assert "nicht gefunden" not in call.reply.text, call.transcript
    assert "noch etwas" in call.reply.text
    assert call.session.failures == 0


async def test_reservation_in_one_sentence(make_call, store):
    call = await make_call(caller="+491710000011")
    await call.say("Ich möchte einen Tisch am Freitag um sieben für vier Personen reservieren")
    await call.say("Muster, Max", "ja")
    assert "Soll ich so reservieren" in call.reply.text, call.transcript
    await call.say("ja", "nein")
    [res] = store.reservations
    assert (res.party, res.at.hour, res.name) == (4, 19, "Muster Max"), call.transcript
