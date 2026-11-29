"""Die echte Admin-Oberfläche lokal ansehen: ohne Datenbank, nur mit erfundenen Daten.

Aufruf:  python scripts/admin_demo.py
Nur auf diesem Rechner erreichbar (127.0.0.1). Beim Beenden ist alles weg.
"""

from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pyotp
import uvicorn

from cofon.api.admin import Admin
from cofon.api.app import create_app
from cofon.api.auth import AdminUser, MemoryAdminUsers, Sessions, Throttle, hasher
from cofon.api.context import AppContext, load_bundles
from cofon.data.memory import MemoryStore
from cofon.models import CallRecord

ROOT = Path(__file__).resolve().parents[1]
PORT = 8090
USER = "demo"


def sample_store(bundle) -> MemoryStore:
    store = MemoryStore(bundle.tenant.reservations.slot_minutes)
    now = datetime.now(bundle.tenant.tz)
    samples = [
        (170, 95, "ordered", 1),
        (122, 40, "info", 0),
        (75, 130, "reserved", 0),
        (31, 20, "abandoned", 0),
        (9, 110, "ordered", 1),
    ]
    for minutes_ago, seconds, outcome, sms in samples:
        cost = seconds / 60 * 2.5 + sms * 8
        started = now - timedelta(minutes=minutes_ago)
        store.record_call(CallRecord(started, seconds, outcome, sms, 0, 0, cost))
    return store


def show_codes(totp: pyotp.TOTP) -> None:
    last = ""
    while True:
        code = totp.now()
        if code != last:
            print(f"  Aktueller Code: {code}", flush=True)
            last = code
        time.sleep(1)


def main() -> None:
    bundles = load_bundles(ROOT)
    stores = {tenant_id: sample_store(bundle) for tenant_id, bundle in bundles.items()}
    password = secrets.token_urlsafe(12)
    secret = pyotp.random_base32()
    admin = Admin(
        users=MemoryAdminUsers(AdminUser(USER, hasher.hash(password), secret)),
        sessions=Sessions(secrets.token_urlsafe(32)),
        throttle=Throttle(),
        secure_cookie=False,  # lokal ohne HTTPS
    )
    app = create_app(AppContext(bundles, stores.__getitem__), admin)

    print(f"\nAdmin-Demo:  http://127.0.0.1:{PORT}/admin")
    print(f"  Benutzer:  {USER}")
    print(f"  Passwort:  {password}")
    print("  Der Code ersetzt hier die Authenticator-App und erscheint alle 30 Sekunden neu.")
    print("  Ein Code gilt nur für eine Anmeldung. Beenden mit Strg+C.\n")
    threading.Thread(target=show_codes, args=(pyotp.TOTP(secret),), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
