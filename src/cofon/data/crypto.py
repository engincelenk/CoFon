"""Umschlagverschlüsselung: Hauptschlüssel -> Mandantenschlüssel -> Felder (AES-256-GCM)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE = 12


def new_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def parse_master_key(encoded: str) -> bytes:
    key = base64.b64decode(encoded, validate=True)
    if len(key) != 32:
        raise ValueError("COFON_MASTER_KEY muss 32 Byte (base64) sein")
    return key


def seal(key: bytes, plain: bytes, context: str) -> bytes:
    nonce = os.urandom(_NONCE)
    return nonce + AESGCM(key).encrypt(nonce, plain, context.encode())


def open_sealed(key: bytes, blob: bytes, context: str) -> bytes:
    return AESGCM(key).decrypt(blob[:_NONCE], blob[_NONCE:], context.encode())


class TenantCipher:
    """Verschlüsselt für genau einen Mandanten; der Kontext verhindert Vertauschen."""

    def __init__(self, tenant_id: str, dek: bytes) -> None:
        self.tenant_id = tenant_id
        self._enc = hmac.digest(dek, b"cofon:enc", hashlib.sha256)
        self._mac = hmac.digest(dek, b"cofon:lookup", hashlib.sha256)

    def encrypt(self, data: Any, table: str) -> bytes:
        raw = json.dumps(data, ensure_ascii=False).encode()
        return seal(self._enc, raw, f"{self.tenant_id}:{table}")

    def decrypt(self, blob: bytes, table: str) -> Any:
        return json.loads(open_sealed(self._enc, bytes(blob), f"{self.tenant_id}:{table}"))

    def lookup(self, value: str) -> bytes:
        return hmac.digest(self._mac, value.encode(), hashlib.sha256)


def wrap_dek(master: bytes, tenant_id: str) -> bytes:
    return seal(master, os.urandom(32), f"dek:{tenant_id}")


def unwrap_dek(master: bytes, tenant_id: str, wrapped: bytes) -> bytes:
    return open_sealed(master, bytes(wrapped), f"dek:{tenant_id}")
