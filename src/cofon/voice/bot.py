"""Nimmt Anrufe an: SIP (sipgate) -> VAD -> Spracherkennung -> Engine -> Sprachausgabe."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.services.openai.stt import OpenAISTTService
from pipecat.services.piper.tts import PiperTTSService
from pipecat.transcriptions.language import Language
from pipecat.workers.runner import WorkerRunner

from cofon import secrets
from cofon.config import TenantBundle
from cofon.engine import DialogEngine
from cofon.models import Outputs, Store
from cofon.nlu.llm import from_env as nlu_from_env
from cofon.voice.dialog import DialogProcessor, caller_number

log = logging.getLogger("cofon.voice")

CA_FILE = "/etc/ssl/certs/ca-certificates.crt"
BEAT_SECONDS = 20
SIP_ERROR_QUIET_SECONDS = 300
# Enger Portbereich für die Sprachpakete, passend zur Firewall.
RTP_PORTS = "10000-20000"


def quiet_library_logs() -> None:
    """Pipecat loggt Transkripte und Sprechtexte. Das ist bei uns nicht erlaubt."""
    from loguru import logger

    logger.remove()
    logger.disable("pipecat")


def require_server_certificate_check() -> None:
    """Pipecat reicht diese baresip-Optionen nicht durch, deshalb hier ergänzt.

    Greift auf eine private Klasse zu; die Pipecat-Version ist in pyproject festgelegt.
    """
    from pipecat.transports.sip import connection

    original = connection._RuntimeSettings._jitter_buffer_config
    if getattr(original, "_cofon", False):
        return

    def patched(self) -> str:
        return original(self) + (
            f"sip_verify_server yes\nsip_cafile {CA_FILE}\nrtp_ports {RTP_PORTS}\n"
        )

    patched._cofon = True
    connection._RuntimeSettings._jitter_buffer_config = patched


def stt_prompt(bundle: TenantBundle) -> str:
    """Gerichtsnamen als Hinweis für die Spracherkennung."""
    names = ", ".join(dict.fromkeys(n for i in bundle.menu.items for n in [i.name, *i.synonyms]))
    return f"Telefonbestellung bei {bundle.tenant.name}. Mögliche Wörter: {names}."[:800]


def build_stt(bundle: TenantBundle) -> OpenAISTTService:
    return OpenAISTTService(
        base_url=secrets.require_secure_url(
            secrets.required("COFON_STT_BASE_URL"), "COFON_STT_BASE_URL"
        ),
        api_key=secrets.optional("COFON_STT_API_KEY") or "local",
        settings=OpenAISTTService.Settings(
            model=secrets.required("COFON_STT_MODEL"),
            language=Language.DE,
            prompt=stt_prompt(bundle),
        ),
    )


def build_tts() -> PiperTTSService:
    models = Path(os.environ.get("COFON_MODEL_DIR", "models"))
    models.mkdir(parents=True, exist_ok=True)
    voice = os.environ.get("COFON_TTS_VOICE", "de_DE-thorsten-medium")
    return PiperTTSService(download_dir=models, settings=PiperTTSService.Settings(voice=voice))


async def run_line(
    bundle: TenantBundle,
    store: Store,
    outputs: Outputs,
    slot: int,
    runner: WorkerRunner,
    total_lines: int,
    health: dict[str, float],
) -> None:
    """Eine Leitung: eine SIP-Verbindung, die nacheinander Anrufe annimmt."""
    from pipecat.transports.sip.connection import SIPConnection
    from pipecat.transports.sip.transport import SIPParams, SIPTransport

    telephony = bundle.tenant.telephony
    proxy = os.environ.get("COFON_SIP_PROXY")
    connection = SIPConnection(
        user=secrets.required(telephony.sip_user_env),
        domain=os.environ.get("COFON_SIP_DOMAIN", "sipgate.de"),
        password=secrets.required(telephony.sip_password_env),
        transport="tls",
        registrar=f"{proxy};transport=tls" if proxy else None,
        audio_codecs=("pcma", "pcmu"),
        extra_params=("mediaenc=srtp-mand",),  # unverschlüsselte Medien werden abgelehnt
        # Gilt für den ganzen Prozess, muss bei allen Verbindungen gleich sein.
        max_concurrent_calls=total_lines,
    )
    transport = SIPTransport(connection, SIPParams(audio_in_enabled=True, audio_out_enabled=True))
    engine = DialogEngine(bundle, store, outputs=outputs, nlu=nlu_from_env(), env=dict(os.environ))

    async def refer(target: str) -> str | None:
        return await transport.sip_refer({"toEndPoint": target})

    dialog = DialogProcessor(engine, hangup=connection.hangup, transfer=refer)
    pipeline = Pipeline(
        [
            transport.input(),
            VADProcessor(vad_analyzer=SileroVADAnalyzer()),
            build_stt(bundle),
            dialog,
            build_tts(),
            transport.output(),
        ]
    )
    worker = PipelineWorker(
        pipeline,
        name=f"{bundle.tenant.id}-{slot}",
        params=PipelineParams(audio_in_sample_rate=16000),
        idle_timeout_secs=None,  # die Leitung wartet beliebig lange auf Anrufe
    )
    caller: dict[str, str | None] = {"number": None}

    @transport.event_handler("on_dialin_connected")
    async def dialin(_transport, data):
        caller["number"] = caller_number(data.get("sipFrom"))

    @transport.event_handler("on_client_connected")
    async def connected(_transport, _participant):
        await dialog.call_started(caller["number"])

    @transport.event_handler("on_client_disconnected")
    async def disconnected(_transport, _participant):
        caller["number"] = None
        await dialog.call_ended()

    @transport.event_handler("on_error")
    async def failed(_transport, _error):
        # Kein Lebenszeichen mehr: der Worker warnt dann den Betreiber.
        health[bundle.tenant.id] = time.monotonic() + SIP_ERROR_QUIET_SECONDS
        log.error("sip_error", extra={"tenant": bundle.tenant.id})

    await runner.add_workers(worker)


async def serve(bundles: list[TenantBundle], store_for, outputs_for, beat=None) -> None:
    """Alle Leitungen aller Mandanten mit Telefonie in einem Prozess betreiben.

    sipgate trunking nutzt je Anschluss eigene Zugangsdaten; pro Mandant werden
    ``max_parallel_calls`` Leitungen geöffnet.
    """
    quiet_library_logs()
    require_server_certificate_check()
    runner = WorkerRunner(handle_sigterm=True)
    ready = []
    health: dict[str, float] = {}
    for bundle in bundles:
        if bundle.tenant.telephony is None:
            continue
        if not secrets.optional(bundle.tenant.telephony.sip_user_env):
            log.warning("tenant_without_sip_credentials", extra={"tenant": bundle.tenant.id})
            continue
        ready.append(bundle)
    total = sum(b.tenant.telephony.max_parallel_calls for b in ready)
    if not total:
        log.warning("no_lines_configured")
        await asyncio.Event().wait()
    for bundle in ready:
        store, outputs = store_for(bundle), outputs_for(bundle)
        for slot in range(bundle.tenant.telephony.max_parallel_calls):
            await run_line(bundle, store, outputs, slot, runner, total, health)
    beating = asyncio.create_task(_beat(beat, [b.tenant.id for b in ready], health))
    try:
        await runner.run()
    finally:
        beating.cancel()


async def _beat(beat, tenant_ids: list[str], health: dict[str, float]) -> None:
    while beat:
        for tenant_id in tenant_ids:
            if health.get(tenant_id, 0) > time.monotonic():
                continue
            try:
                await asyncio.to_thread(beat, f"voice:{tenant_id}")
            except Exception as exc:
                log.error("heartbeat_failed", extra={"error": type(exc).__name__})
        await asyncio.sleep(BEAT_SECONDS)
