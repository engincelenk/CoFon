from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from cofon.config import load_tenant
from cofon.data.memory import MemoryStore
from cofon.engine import DialogEngine

ROOT = Path(__file__).resolve().parents[1]
BERLIN = ZoneInfo("Europe/Berlin")
# Mittwoch, mittags: der Demo-Imbiss ist geöffnet.
NOON = datetime(2026, 12, 2, 12, 0, tzinfo=BERLIN)


@pytest.fixture(scope="session")
def bundle():
    return load_tenant(ROOT, "demo-imbiss")


class Call:
    """Ein simuliertes Gespräch."""

    def __init__(self, engine: DialogEngine):
        self.engine = engine
        self.log: list[str] = []

    async def start(self, caller=None):
        self.session, self.reply = await self.engine.start(caller)
        self.log.append(self.reply.text)
        return self

    async def say(self, *utterances):
        for utterance in utterances:
            self.reply = await self.engine.handle(self.session, utterance)
            self.log.append(f"> {utterance}")
            self.log.append(self.reply.text)
        return self.reply.text

    @property
    def transcript(self):
        return "\n".join(self.log)


@pytest.fixture
def store(bundle):
    return MemoryStore(bundle.tenant.reservations.slot_minutes)


@pytest.fixture
def make_call(bundle, store):
    async def make(caller=None, at=NOON, **kwargs):
        engine = DialogEngine(bundle, store, clock=lambda: at, **kwargs)
        return await Call(engine).start(caller)

    return make
