"""Admin-Anmeldung: Argon2-Passwort plus TOTP, signierte Sitzungs-Cookies, Login-Bremse."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Protocol

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

SESSION_SECONDS = 30 * 60
# Spätestens dann neu anmelden, auch bei durchgehender Nutzung.
MAX_SESSION_SECONDS = 8 * 60 * 60
MAX_TRACKED_KEYS = 10_000
ROLES = ("owner", "support")
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60
MIN_PASSWORD = 14

hasher = PasswordHasher()
# Gleiche Rechenzeit für unbekannte Benutzer.
_DUMMY_HASH = hasher.hash(secrets.token_urlsafe(24))


@dataclass
class AdminUser:
    username: str
    password_hash: str
    totp_secret: str
    role: str = "owner"
    session_version: int = 1


class AdminUsers(Protocol):
    def get(self, username: str) -> AdminUser | None: ...
    def use_totp_step(self, username: str, step: int) -> bool:
        """False, wenn dieser Code (oder ein neuerer) schon benutzt wurde."""
        ...

    def end_sessions(self, username: str) -> None:
        """Alle ausgegebenen Sitzungen ungültig machen."""
        ...


class MemoryAdminUsers:
    def __init__(self, *users: AdminUser) -> None:
        self.users = {u.username: u for u in users}
        self.steps: dict[str, int] = {}

    def get(self, username: str) -> AdminUser | None:
        return self.users.get(username)

    def use_totp_step(self, username: str, step: int) -> bool:
        if step <= self.steps.get(username, 0):
            return False
        self.steps[username] = step
        return True

    def end_sessions(self, username: str) -> None:
        self.users[username].session_version += 1


class Throttle:
    def __init__(self, now=time.monotonic) -> None:
        self.now = now
        self.failures: dict[str, list[float]] = {}

    def blocked(self, key: str) -> bool:
        recent = [t for t in self.failures.get(key, []) if self.now() - t < LOCK_SECONDS]
        if recent:
            self.failures[key] = recent
        else:
            self.failures.pop(key, None)
        return len(recent) >= MAX_FAILURES

    def fail(self, key: str) -> None:
        if len(self.failures) >= MAX_TRACKED_KEYS:
            self.failures.pop(next(iter(self.failures)))
        self.failures.setdefault(key, []).append(self.now())

    def clear(self, key: str) -> None:
        self.failures.pop(key, None)


def verify_login(users: AdminUsers, username: str, password: str, code: str, at=None) -> bool:
    user = users.get(username)
    try:
        hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except (Argon2Error, InvalidHashError):
        return False
    if user is None:
        return False
    digits = code.replace(" ", "")
    if len(digits) != 6 or not (digits.isascii() and digits.isdigit()):
        return False
    totp = pyotp.TOTP(user.totp_secret)
    now = int(at if at is not None else time.time())
    for offset in (0, -1, 1):
        moment = now + offset * totp.interval
        if hmac.compare_digest(totp.at(moment), digits):
            return users.use_totp_step(username, moment // totp.interval)
    return False


class Sessions:
    def __init__(self, secret: str, now=time.time) -> None:
        if len(secret) < 32:
            raise ValueError("COFON_SESSION_SECRET ist zu kurz (cofon keygen benutzen)")
        self.key = secret.encode()
        self.now = now

    def _sign(self, body: str) -> str:
        return hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()

    def issue(
        self, username: str, version: int = 1, csrf: str | None = None, since: int | None = None
    ) -> str:
        now = int(self.now())
        since = since or now
        data = {
            "u": username,
            "v": version,
            "c": csrf or secrets.token_urlsafe(24),
            "s": since,
            "e": min(now + SESSION_SECONDS, since + MAX_SESSION_SECONDS),
        }
        body = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
        return f"{body}.{self._sign(body)}"

    def read(self, token: str | None) -> dict | None:
        if not token or "." not in token:
            return None
        body, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature.encode(), self._sign(body).encode()):
            return None
        data = json.loads(base64.urlsafe_b64decode(body))
        return data if data["e"] > self.now() else None
