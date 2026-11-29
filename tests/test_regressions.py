"""Fehler aus der Fachprüfung (docs/spec). Jeder Test zeigte den Fehler vor der Korrektur."""

from datetime import timedelta

import pytest

from cofon.engine.blocks import normalize_phone
from cofon.models import Order, OrderLine, Reservation
from cofon.nlu import rules
from cofon.outputs.events import TenantOutputs
from conftest import NOON

CALLER = "+491710000900"


def _parse(bundle, text, expect="items"):
    return rules.parse(text, expect, bundle.menu, NOON)


def _cart(call):
    return [(x.item_id, x.qty, x.variant_id) for x in call.session.cart]


async def test_modify_with_article_does_not_add(make_call):
    call = await make_call()
    await call.say("einen Dürüm", "den Dürüm ohne Zwiebeln")
    assert _cart(call) == [("dueruem", 1, None)], call.transcript
    assert call.session.cart[0].removed == ["Zwiebeln"]
    await call.say("mit Käse bitte")
    assert call.session.cart[0].extras == ["Käse"] and call.session.cart[0].unit_cents == 850


async def test_detail_without_item_applies_to_last(make_call):
    call = await make_call()
    await call.say("einen Dürüm", "ohne Zwiebeln bitte")
    assert call.session.cart[0].removed == ["Zwiebeln"], call.transcript


async def test_replace_and_set_quantity(make_call):
    call = await make_call()
    await call.say("zwei Cola", "Ayran statt Cola")
    assert _cart(call) == [("ayran", 2, None)], call.transcript
    await call.say("doch nur einen")
    assert _cart(call) == [("ayran", 1, None)], call.transcript


async def test_two_sizes_in_one_sentence(make_call):
    for text in ("einmal klein einmal groß Döner", "einen kleinen und einen großen Döner"):
        call = await make_call()
        await call.say(text)
        assert sorted(_cart(call)) == [("doener", 1, "gross"), ("doener", 1, "klein")], text


async def test_other_items_survive_size_question(make_call):
    call = await make_call()
    await call.say("einen Döner", "groß und noch eine Cola")
    assert sorted(_cart(call)) == [("cola", 1, None), ("doener", 1, "gross")], call.transcript


async def test_remove_only_named_size(make_call):
    call = await make_call()
    await call.say("einen großen Döner und einen kleinen Döner", "streich den großen Döner")
    assert _cart(call) == [("doener", 1, "klein")], call.transcript


async def test_questions_do_not_fill_the_cart(make_call):
    call = await make_call()
    await call.say("eine Currywurst", "Was kostet eine Cola?")
    assert "2 Euro 50" in call.reply.text and _cart(call) == [("currywurst", 1, None)]
    await call.say("Ist im Döner Gluten?")
    assert "keine Auskunft" in call.reply.text and len(call.session.cart) == 1


async def test_nochmal_is_not_repeat_when_ordering(make_call):
    call = await make_call()
    await call.say("eine Currywurst", "nochmal eine Cola")
    assert len(call.session.cart) == 2, call.transcript


def test_quantities_and_decimals(bundle):
    assert _parse(bundle, "500 Döner").too_many
    assert [m.item_id for m in _parse(bundle, "eine Cola 0,33").items] == ["cola"]


@pytest.mark.parametrize(
    "text",
    [
        "Ich vertrage keine Nüsse",
        "Ich darf keinen Sesam essen",
        "Ich habe eine Laktoseintoleranz",
        "Milch vertrage ich nicht",
    ],
)
def test_allergy_phrases(bundle, text):
    assert _parse(bundle, text).allergy


def test_emergency_phrases(bundle):
    assert _parse(bundle, "Er atmet nicht mehr").emergency
    assert not _parse(bundle, "Die Currywurst brennt auf der Zunge").emergency


async def test_emergency_has_caller_number_once_and_names_both_numbers(make_call, store):
    call = await make_call(caller=CALLER)
    await call.say("Notfall, er atmet nicht")
    assert "112" in call.reply.text and "116 117" in call.reply.text
    await call.say("Notfall!")
    [ticket] = store.tickets
    assert ticket.phone == CALLER


async def test_emergency_text_survives_storage_failure(make_call, store, monkeypatch):
    def broken(*_args):
        raise OSError("db down")

    monkeypatch.setattr(store, "create_ticket", broken)
    call = await make_call(caller=CALLER)
    await call.say("Notfall, hier brennt es")
    assert "112" in call.reply.text


async def test_goodbye_with_cart_keeps_the_order(make_call):
    call = await make_call()
    await call.say("eine Currywurst", "das war's, tschüss")
    assert not call.reply.done and "Zusammen" in call.reply.text, call.transcript


async def test_flow_goodbye_text_is_spoken(make_call):
    call = await make_call(caller=CALLER)
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "nein")
    assert "Bis gleich" in call.reply.text, call.transcript


async def test_hangup_at_sms_question_saves_order(make_call, store):
    call = await make_call(caller=CALLER)
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja")
    assert "SMS" in call.reply.text and not store.orders
    record = await call.engine.finish(call.session)
    assert len(store.orders) == 1 and record.outcome == "ordered"


async def test_no_sms_to_a_merely_spoken_number(make_call, store):
    call = await make_call(caller=CALLER)
    await call.say("eine Currywurst", "das war's", "ja", "gleich", "Muster", "nein")
    await call.say("0171 000 0999", "ja")
    assert call.reply.done and not store.orders[0].sms_consent, call.transcript


def _existing_order(store, phone=CALLER, minutes=60):
    return store.create_order(
        Order(
            [OrderLine("cola", "Cola 0,33 l", 1, 250)],
            NOON + timedelta(minutes=minutes),
            "Muster",
            phone,
            created_at=NOON,
        )
    )


async def test_foreign_booking_cannot_be_cancelled(make_call, store):
    _existing_order(store, phone="+491710000111")
    call = await make_call(caller=CALLER)
    await call.say("Ich möchte stornieren", "0171 000 0111", "ja")
    assert store.orders[0].status == "open", call.transcript


async def test_anonymous_caller_gets_callback_instead_of_cancel(make_call, store):
    _existing_order(store)
    call = await make_call()
    await call.say("Ich möchte stornieren")
    assert "zurückrufen" in call.reply.text and store.orders[0].status == "open"


async def test_choose_between_order_and_reservation(make_call, store):
    _existing_order(store)
    store.create_reservation(
        Reservation(NOON + timedelta(days=2), 2, "Muster", CALLER), capacity=30
    )
    call = await make_call(caller=CALLER)
    await call.say("Ich möchte stornieren")
    assert "oder" in call.reply.text, call.transcript
    await call.say("die Reservierung", "ja")
    assert store.reservations[0].status == "cancelled" and store.orders[0].status == "open"


async def test_change_order(make_call, store, bundle):
    _existing_order(store)
    call = await make_call(caller=CALLER, outputs=TenantOutputs(bundle.tenant))
    await call.say("Ich möchte meine Bestellung ändern", "ja")
    await call.say("noch eine Currywurst", "das war's", "ja", "gleich")
    assert call.reply.done, call.transcript
    assert [o.status for o in store.orders] == ["replaced", "open"]
    assert [x.item_id for x in store.orders[1].lines] == ["cola", "currywurst"]
    assert any("AENDERUNG" in job["text"] for job in store.print_jobs)


async def test_change_reservation(make_call, store):
    store.create_reservation(
        Reservation(NOON.replace(day=4, hour=19), 4, "Muster", CALLER), capacity=30
    )
    call = await make_call(caller=CALLER)
    await call.say("Ich möchte meine Reservierung ändern", "ja")
    await call.say("Freitag", "um 20 Uhr", "ja", "nein")
    assert [r.status for r in store.reservations] == ["replaced", "open"], call.transcript
    assert store.reservations[1].at.hour == 20 and store.reservations[1].party == 4


async def test_order_status(make_call, store):
    _existing_order(store)
    call = await make_call(caller=CALLER)
    await call.say("Ist meine Bestellung schon fertig?")
    assert "13 Uhr" in call.reply.text and len(store.orders) == 1, call.transcript


async def test_party_size_can_be_corrected(make_call, store):
    call = await make_call(caller=CALLER)
    await call.say("Tisch reservieren", "Freitag", "19 Uhr", "vier Personen", "Muster", "ja")
    await call.say("nein, wir sind sechs")
    assert "6 Personen" in call.reply.text, call.transcript
    await call.say("ja", "nein")
    assert store.reservations[0].party == 6


async def test_no_overbooking_with_parallel_calls(make_call, store):
    calls = []
    for number in range(5):
        call = await make_call(caller=f"+49171000092{number}")
        await call.say("Tisch reservieren", "Freitag", "19 Uhr", "sieben Personen", "Muster", "ja")
        calls.append(call)
    for call in calls:
        await call.say("ja", "nein")
    assert sum(r.party for r in store.reservations) <= 30
    assert any("vergeben" in c.transcript for c in calls)


def test_family_and_next_week(bundle):
    assert _parse(bundle, "2 Erwachsene und 3 Kinder", "any").party == 5
    assert rules.parse_day("naechste woche mittwoch", NOON.date()) == NOON.date() + timedelta(7)
    assert rules.parse_clock(rules.fold("um 7 Uhr 30")).hour == 19


@pytest.mark.parametrize("text", ["Auf Wiederhören", "Warum brauchen Sie den", "Abbrechen"])
def test_commands_are_not_names(text):
    assert rules.parse_name(text) is None


def test_phone_with_zero_in_brackets():
    assert normalize_phone("+49 (0) 171 0000000") == "+491710000000"


async def test_existing_order_is_mentioned_and_change_is_offered(make_call, store):
    _existing_order(store)
    call = await make_call(caller=CALLER)
    await call.say("Ich möchte etwas bestellen")
    assert "schon eine Bestellung" in call.reply.text, call.transcript
    await call.say("Bestellung ändern")
    assert "Möchten Sie das ändern" in call.reply.text, call.transcript


def test_opening_hours_past_midnight(bundle):
    tenant = bundle.tenant.model_copy(update={"opening_hours": {"fri": ["18:00-02:00"]}})
    assert tenant.is_open(NOON.replace(day=5, hour=1))  # Samstag, 1 Uhr
    assert not tenant.is_open(NOON.replace(day=5, hour=3))


async def test_day_list_is_printed_once_at_opening(bundle, store, monkeypatch):
    from cofon.outputs.events import Notifier
    from cofon.worker import Worker

    store.create_reservation(Reservation(NOON.replace(hour=19), 4, "Muster", CALLER), capacity=30)
    opening = NOON.replace(hour=11, minute=1)
    for _ in range(2):  # zwei Worker
        worker = Worker(
            {"demo-imbiss": bundle},
            lambda _i: store,
            Notifier(None, None),
            clock=lambda _t: opening,
        )
        await worker.tick()
        await worker.tick()
    lists = [j for j in store.print_jobs if "RESERVIERUNGEN HEUTE" in j["text"]]
    assert len(lists) == 1 and "19:00" in lists[0]["text"]


def test_external_services_need_https():
    from cofon.secrets import MissingSecret, require_secure_url

    assert require_secure_url("http://127.0.0.1:8000/v1", "X")
    with pytest.raises(MissingSecret):
        require_secure_url("http://llm.example.test/v1", "X")
