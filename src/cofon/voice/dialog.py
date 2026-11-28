"""Bindeglied zwischen Pipecat und der Dialog-Engine."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    Frame,
    TranscriptionFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from cofon.engine import DialogEngine, Reply, Session

log = logging.getLogger("cofon.voice")

SILENCE_SECONDS = 8.0
MAX_CALL_SECONDS = 600.0


def caller_number(sip_from: str | None) -> str | None:
    """Rufnummer aus dem SIP-From; anonyme Anrufe ergeben None."""
    match = re.search(r"sips?:(\+?\d{6,15})@", sip_from or "")
    if not match:
        return None
    number = match.group(1)
    if number.startswith("+"):
        return number
    if number.startswith("00"):
        return "+" + number[2:]
    if number.startswith("0"):
        return "+49" + number[1:]
    return "+" + number


class DialogProcessor(FrameProcessor):
    def __init__(
        self,
        engine: DialogEngine,
        hangup: Callable[[], Awaitable[None]],
        transfer: Callable[[str], Awaitable[str | None]] | None = None,
        silence_seconds: float = SILENCE_SECONDS,
        max_call_seconds: float = MAX_CALL_SECONDS,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.engine = engine
        self._hangup = hangup
        self._transfer = transfer
        self._silence_seconds = silence_seconds
        self._max_call_seconds = max_call_seconds
        self._lock = asyncio.Lock()
        self._session: Session | None = None
        self._reply: Reply | None = None
        self._bot_speaking = False
        self._protected = False
        self._silence_task: asyncio.Task | None = None
        self._limit_task: asyncio.Task | None = None

    # ------------------------------------------------ Anrufbeginn und -ende

    async def call_started(self, caller: str | None) -> None:
        async with self._lock:
            self._session, reply = await self.engine.start(caller)
            # Den KI-Hinweis darf der Anrufer nicht wegunterbrechen.
            self._protected = True
            await self._speak(reply)
        self._limit_task = self.create_task(self._limit())

    async def call_ended(self) -> None:
        self._stop_timers()
        session, self._session = self._session, None
        self._bot_speaking = False
        if session is None:
            return
        try:
            record = await self.engine.finish(session)
        except Exception as exc:  # Speicherfehler dürfen die Leitung nicht blockieren.
            log.error("call_record_failed", extra={"error": type(exc).__name__})
            return
        if record:
            log.info(
                "call_finished",
                extra={
                    "tenant": self.engine.tenant.id,
                    "outcome": record.outcome,
                    "duration_s": record.duration_s,
                },
            )

    # ------------------------------------------------ Frames

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, TranscriptionFrame):
            self._cancel_silence()
            await self._turn(frame.text)
            return  # Transkript nicht weiterreichen.

        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._cancel_silence()
            if self._bot_speaking and not self._protected:
                await self.broadcast_interruption()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._restart_silence()
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            self._cancel_silence()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            self._protected = False
            await self._after_speaking()
        elif isinstance(frame, EndFrame | CancelFrame):
            self._stop_timers()

        await self.push_frame(frame, direction)

    async def _turn(self, text: str) -> None:
        async with self._lock:
            if self._session is None or self._session.done:
                return
            try:
                reply = await self.engine.handle(self._session, text)
            except Exception as exc:
                log.error("dialog_failed", extra={"error": type(exc).__name__})
                self._session.done = True
                self._session.outcome = "error"
                reply = Reply(
                    ["Es gibt gerade eine technische Störung. Bitte rufen Sie noch einmal an."],
                    done=True,
                )
            await self._speak(reply)

    async def _speak(self, reply: Reply) -> None:
        self._reply = reply
        if reply.says:
            await self.push_frame(TTSSpeakFrame(reply.text))

    async def _after_speaking(self) -> None:
        reply = self._reply
        if self._session is None or reply is None:
            return
        if reply.transfer_to and self._transfer:
            self._reply = None
            error = await self._transfer(reply.transfer_to)
            if error:
                log.error("transfer_failed", extra={"error": "refer"})
                await self._hangup()
        elif reply.done:
            self._reply = None
            await self._hangup()
        else:
            self._restart_silence()

    # ------------------------------------------------ Zeitwächter

    def _restart_silence(self) -> None:
        self._cancel_silence()
        if self._session and not self._session.done:
            self._silence_task = self.create_task(self._silence())

    def _cancel_silence(self) -> None:
        task, self._silence_task = self._silence_task, None
        if task and task is not asyncio.current_task():
            task.cancel()

    def _stop_timers(self) -> None:
        self._cancel_silence()
        task, self._limit_task = self._limit_task, None
        if task and task is not asyncio.current_task():
            task.cancel()

    async def _silence(self) -> None:
        await asyncio.sleep(self._silence_seconds)
        self._silence_task = None
        await self._turn("")

    async def _limit(self) -> None:
        await asyncio.sleep(self._max_call_seconds)
        log.warning("call_too_long", extra={"tenant": self.engine.tenant.id})
        await self._hangup()
