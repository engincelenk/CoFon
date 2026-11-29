"""Bindeglied für die Browser-Demo: dieselbe Dialog-Engine, ohne Server und ohne Speicherung."""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cofon.config import load_tenant
from cofon.data.memory import MemoryStore
from cofon.engine import DialogEngine
from cofon.outputs import receipt


class BrowserEngine(DialogEngine):
    async def db(self, method, *args):
        # Im Browser gibt es keine Threads.
        return getattr(self.store, method)(*args)


class Demo:
    def __init__(self, root: str, tenant: str = "demo-imbiss") -> None:
        self.bundle = load_tenant(Path(root), tenant)
        self.started = datetime.now()

    def _clock(self) -> datetime:
        # Immer ein Mittwochmittag, damit der Demo-Imbiss geöffnet hat.
        base = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        return base + (datetime.now() - self.started)

    async def start(self) -> dict:
        self.started = datetime.now()
        self.store = MemoryStore(self.bundle.tenant.reservations.slot_minutes)
        self.engine = BrowserEngine(self.bundle, self.store, clock=self._clock)
        self.session, reply = await self.engine.start(None)
        return self._result(reply)

    async def say(self, text: str) -> dict:
        return self._result(await self.engine.handle(self.session, text))

    def _result(self, reply) -> dict:
        slips = [
            receipt.order(self.bundle.tenant.name, o, 32, cancelled=o.status != "open")
            for o in self.store.orders
        ]
        slips += [
            receipt.reservation(r, 32, cancelled=r.status != "open")
            for r in self.store.reservations
        ]
        slips += [
            f"ANLIEGEN ({t.kind})\n{t.name}\n{t.phone}\n{t.text}\n" for t in self.store.tickets
        ]
        return {"text": reply.text, "done": reply.done, "slips": slips}
