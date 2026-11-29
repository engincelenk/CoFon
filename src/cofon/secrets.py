"""Geheimnisse aus Umgebungsvariablen oder Dateien (Docker-Secrets) lesen."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse


class MissingSecret(Exception):
    pass


def optional(name: str) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    path = os.environ.get(f"{name}_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return None


def required(name: str) -> str:
    value = optional(name)
    if not value:
        raise MissingSecret(f"Umgebungsvariable {name} fehlt (siehe .env.example)")
    return value


def require_secure_url(url: str, name: str) -> str:
    parts = urlparse(url)
    if parts.scheme == "https" or parts.hostname in ("127.0.0.1", "localhost", "::1"):
        return url
    raise MissingSecret(f"{name} muss https verwenden")
