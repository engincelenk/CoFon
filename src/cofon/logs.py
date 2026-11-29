"""Technisches Logging mit Positivliste: Gesprächsinhalte können nicht hineinrutschen."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

ALLOWED_FIELDS = (
    "tenant",
    "call_id",
    "outcome",
    "duration_s",
    "error",
    "job_id",
    "status",
    "count",
    "path",
    "channel",
    "latency_ms",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
        }
        # Nur cofon-Meldungen sind feste Ereignisnamen. Fremde Meldungen können Inhalte tragen.
        if record.name.startswith("cofon"):
            data["event"] = record.msg if isinstance(record.msg, str) else "?"
        for name in ALLOWED_FIELDS:
            if name in record.__dict__:
                data[name] = record.__dict__[name]
        if record.exc_info and record.exc_info[0]:
            data["error"] = record.exc_info[0].__name__
        return json.dumps(data, ensure_ascii=False, default=str)


def setup(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
