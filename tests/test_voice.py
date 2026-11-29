"""Pipeline-Test mit simulierten Sprach-Ereignissen, ohne Telefon und ohne Modelle."""

import asyncio

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import (  # noqa: E402
    BotStoppedSpeakingFrame,
    Frame,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.worker import PipelineWorker  # noqa: E402
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor  # noqa: E402
from pipecat.workers.runner import WorkerRunner  # noqa: E402

from cofon.engine import DialogEngine  # noqa: E402
from cofon.engine.core import AI_DISCLOSURE  # noqa: E402
from cofon.voice.dialog import DialogProcessor, caller_number  # noqa: E402
from conftest import NOON  # noqa: E402


def test_caller_number():
    assert caller_number("sip:+491710000000@sipgate.de") == "+491710000000"
    assert caller_number('"X" <sip:01710000000@sipgate.de;user=phone>') == "+491710000000"
    assert caller_number("sip:anonymous@anonymous.invalid") is None
    assert caller_number(None) is None


class FakePhone(FrameProcessor):
    """Steht für Lautsprecher: merkt sich Gesagtes und meldet "fertig gesprochen"."""

    def __init__(self):
        super().__init__()
        self.spoken: list[str] = []
        self.transcripts_leaked = 0
        self.heard = asyncio.Event()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            self.transcripts_leaked += 1
        if isinstance(frame, TTSSpeakFrame):
            self.spoken.append(frame.text)
            await self.push_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
            self.heard.set()
        await self.push_frame(frame, direction)


async def test_call_through_pipeline(bundle, store):
    hung_up = asyncio.Event()

    async def hangup():
        hung_up.set()

    engine = DialogEngine(bundle, store, clock=lambda: NOON)
    dialog = DialogProcessor(engine, hangup=hangup, silence_seconds=30)
    phone = FakePhone()
    worker = PipelineWorker(Pipeline([dialog, phone]), idle_timeout_secs=None)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())

    async def next_reply():
        await asyncio.wait_for(phone.heard.wait(), 5)
        phone.heard.clear()
        return phone.spoken[-1]

    await asyncio.sleep(0.2)
    await dialog.call_started("+491710000200")
    assert AI_DISCLOSURE in await next_reply()

    for sentence in ["eine Currywurst", "das war's", "ja", "gleich", "Muster", "ja", "nein"]:
        await worker.queue_frame(TranscriptionFrame(sentence, "caller", "now"))
        reply = await next_reply()
    assert "Bestellnummer" in reply
    await asyncio.wait_for(hung_up.wait(), 5)
    await dialog.call_ended()

    assert len(store.orders) == 1
    assert store.calls_made[0].outcome == "ordered"
    assert phone.transcripts_leaked == 0
    await worker.cancel()
    await asyncio.wait_for(running, 10)


async def test_silence_prompts_again(bundle, store):
    async def hangup():
        pass

    engine = DialogEngine(bundle, store, clock=lambda: NOON)
    dialog = DialogProcessor(engine, hangup=hangup, silence_seconds=0.2)
    phone = FakePhone()
    worker = PipelineWorker(Pipeline([dialog, phone]), idle_timeout_secs=None)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    await asyncio.sleep(0.2)
    await dialog.call_started(None)
    for _ in range(100):
        if len(phone.spoken) >= 2:
            break
        await asyncio.sleep(0.05)
    assert "nicht verstanden" in phone.spoken[1]
    await dialog.call_ended()
    await worker.cancel()
    await asyncio.wait_for(running, 10)


def test_services_can_be_built(bundle, monkeypatch):
    from cofon.voice import bot

    monkeypatch.setenv("COFON_STT_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("COFON_STT_MODEL", "test-model")
    assert bot.build_stt(bundle)
    assert "Döner" in bot.stt_prompt(bundle)


def test_sip_settings_hook_still_exists(monkeypatch):
    """Läuft nur, wo die SIP-Bibliothek installiert ist (Linux, CI)."""
    pytest.importorskip("baresip")
    from pipecat.transports.sip import connection

    from cofon.voice import bot

    original = connection._RuntimeSettings._jitter_buffer_config
    monkeypatch.setattr(connection._RuntimeSettings, "_jitter_buffer_config", original)
    bot.require_server_certificate_check()
    sip = connection.SIPConnection(
        user="u",
        domain="example.test",
        password="p",
        transport="tls",
        extra_params=("mediaenc=srtp-mand",),
    )
    assert "sip_verify_server yes" in sip._settings._jitter_buffer_config()


async def test_technical_error_creates_callback(bundle, store, monkeypatch):
    engine = DialogEngine(bundle, store, clock=lambda: NOON)

    async def hangup():
        pass

    dialog = DialogProcessor(engine, hangup=hangup)
    spoken = []

    async def speak(reply):
        spoken.append(reply)

    monkeypatch.setattr(dialog, "_speak", speak)
    monkeypatch.setattr(dialog, "create_task", lambda coro: coro.close())
    await dialog.call_started("+491710000600")

    async def broken(*_args):
        raise OSError("db")

    monkeypatch.setattr(engine, "handle", broken)
    await dialog._turn("eine Currywurst")
    assert "ruft Sie zurück" in spoken[-1].text and spoken[-1].done
    assert store.tickets[0].phone == "+491710000600"


async def test_hangup_during_greeting_leaves_no_session(bundle, store, monkeypatch):
    engine = DialogEngine(bundle, store, clock=lambda: NOON)

    async def hangup():
        pass

    dialog = DialogProcessor(engine, hangup=hangup)
    original = engine.start
    release = asyncio.Event()

    async def slow_start(caller):
        await release.wait()
        return await original(caller)

    monkeypatch.setattr(engine, "start", slow_start)
    starting = asyncio.create_task(dialog.call_started(None))
    await asyncio.sleep(0)
    ending = asyncio.create_task(dialog.call_ended())
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(starting, ending)
    assert dialog._session is None
