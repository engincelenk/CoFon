"""Kommandozeile: Konfiguration prüfen, Textmodus, Betrieb."""

from __future__ import annotations

import argparse
import asyncio
import csv
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TextIO

from cofon.config import ConfigError, flows_dir, load_flows, load_tenant, tenant_ids
from cofon.engine import DialogEngine
from cofon.engine.blocks import BLOCKS
from cofon.secrets import optional, required


def project_root(value: str | None = None) -> Path:
    return Path(value or os.environ.get("COFON_ROOT") or ".").resolve()


def _check_flows(package: str, flows: dict) -> list[str]:
    errors: list[str] = []
    for flow in flows.values():
        if flow.start not in flow.states:
            errors.append(f"{package}/{flow.id}: Startzustand '{flow.start}' fehlt")
        for name, state in flow.states.items():
            where = f"{package}/{flow.id}.{name}"
            if state.block not in BLOCKS:
                errors.append(f"{where}: unbekannter Block '{state.block}'")
            targets = [state.next, state.get("back")]
            if state.block == "confirm":
                targets.append(state.get("on_no"))
            if state.block in ("find_booking", "order_status"):
                targets.append(state.get("fallback"))
            for target in targets:
                if not target or target == "end":
                    continue
                if target.startswith("flow:"):
                    if target.removeprefix("flow:") not in flows:
                        errors.append(f"{where}: Flow '{target}' fehlt")
                elif target not in flow.states:
                    errors.append(f"{where}: Zustand '{target}' fehlt")
            for target in (state.get("routes") or {}).values():
                if target not in flows:
                    errors.append(f"{where}: Flow '{target}' fehlt")
    return errors


def validate(root: Path) -> list[str]:
    """Gibt alle gefundenen Fehler zurück."""
    errors: list[str] = []
    packages = sorted(p.parent.name for p in (root / "packages").glob("*/flows"))
    for package in packages:
        try:
            errors += _check_flows(package, load_flows(flows_dir(root, package)))
        except ConfigError as exc:
            errors.append(str(exc))
    if not packages:
        errors.append(f"keine Branchenpakete unter {root / 'packages'}")
    ids = tenant_ids(root)
    if not ids:
        errors.append(f"keine Mandanten unter {root / 'tenants'}")
    for tenant_id in ids:
        try:
            load_tenant(root, tenant_id)
        except ConfigError as exc:
            errors.append(str(exc))
    return errors


async def chat(root: Path, tenant_id: str, caller: str | None, at: datetime | None) -> None:
    from cofon.data.memory import MemoryStore
    from cofon.nlu.llm import from_env

    bundle = load_tenant(root, tenant_id)
    store = MemoryStore(bundle.tenant.reservations.slot_minutes)
    clock = (lambda: at.replace(tzinfo=bundle.tenant.tz)) if at else None
    engine = DialogEngine(bundle, store, nlu=from_env(), clock=clock)
    session, reply = await engine.start(caller)
    print("Textmodus ohne Telefonie. Leere Zeile = Stille, Strg+C beendet.\n")
    while True:
        print(f"CoFon: {reply.text}")
        if reply.done:
            break
        try:
            line = input("Du:    ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        reply = await engine.handle(session, line)
    record = await engine.finish(session)
    print(f"\n[Ergebnis: {record.outcome}]")
    for order in store.orders:
        print(
            f"[Bestellung {order.number}: {order.name}, {order.pickup_at:%H:%M}, "
            f"{order.total_cents / 100:.2f} EUR]"
        )
    for res in store.reservations:
        print(f"[Reservierung: {res.name}, {res.at:%d.%m. %H:%M}, {res.party} Personen]")
    for ticket in store.tickets:
        print(f"[Anliegen {ticket.kind}: {ticket.name or 'ohne Name'}]")


def open_database():
    from cofon.data.crypto import parse_master_key
    from cofon.data.postgres import Database

    master = parse_master_key(required("COFON_MASTER_KEY"))
    return Database(required("COFON_DATABASE_URL"), master)


def db_setup(root: Path) -> None:
    """Schema anlegen und für jeden Mandantenordner einen Schlüssel erzeugen."""
    from cofon.data.crypto import parse_master_key
    from cofon.data.postgres import migrate, provision_tenant

    owner = required("COFON_ADMIN_DATABASE_URL")
    applied = migrate(owner, optional("COFON_DB_APP_PASSWORD"))
    print(f"Migrationen: {', '.join(applied) or 'nichts zu tun'}")
    master = parse_master_key(required("COFON_MASTER_KEY"))
    for tenant_id in tenant_ids(root):
        created = provision_tenant(owner, master, tenant_id)
        print(f"Mandant {tenant_id}: {'angelegt' if created else 'vorhanden'}")


def purge(root: Path) -> None:
    database = open_database()
    for tenant_id in tenant_ids(root):
        tenant = load_tenant(root, tenant_id).tenant
        store = database.tenant(tenant_id, tenant.timezone)
        removed = store.purge(
            tenant.retention_days, datetime.now(tenant.tz), tenant.ticket_retention_days
        )
        print(f"{tenant_id}: {removed} Datensätze gelöscht")
    database.close()


def usage_csv(root: Path, month: str, out: TextIO) -> None:
    """Abrechnung eines Monats (JJJJ-MM) für alle Mandanten als CSV."""
    first = date.fromisoformat(f"{month}-01")
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    database = open_database()
    writer = csv.writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(["mandant", "monat", "anrufe", "minuten", "sms", "llm_tokens", "kosten_eur"])
    for tenant_id in tenant_ids(root):
        tenant = load_tenant(root, tenant_id).tenant
        row = database.tenant(tenant_id, tenant.timezone).usage(first, last)
        writer.writerow(
            [
                tenant_id,
                month,
                row["calls"],
                f"{int(row['seconds']) / 60:.1f}".replace(".", ","),
                row["sms_count"],
                int(row["llm_in"]) + int(row["llm_out"]),
                f"{float(row['cost_cents']) / 100:.2f}".replace(".", ","),
            ]
        )
    database.close()


def break_glass(root: Path, tenant_id: str, reason: str) -> None:
    """Notfalleinsicht in Inhalte. Jeder Zugriff steht unveränderlich im Audit-Log."""
    if len(reason.strip()) < 10:
        raise SystemExit("Bitte eine nachvollziehbare Begründung angeben (mind. 10 Zeichen).")
    tenant = load_tenant(root, tenant_id).tenant
    database = open_database()
    store = database.tenant(tenant_id, tenant.timezone)
    user = os.environ.get("USER") or os.environ.get("USERNAME") or "unbekannt"
    store.audit(f"cli:{user}", "break_glass", reason.strip()[:200])
    since = datetime.now(tenant.tz) - timedelta(days=1)
    for order in store.recent_orders(since):
        print(
            f"Bestellung #{order.number} {order.pickup_at:%d.%m. %H:%M} {order.status} "
            f"{order.name} {order.phone} {order.note}"
        )
    for res in store.recent_reservations(since):
        print(
            f"Reservierung {res.at:%d.%m. %H:%M} {res.status} {res.party} Pers. "
            f"{res.name} {res.phone} {res.note}"
        )
    for ticket in store.recent_tickets(since):
        print(f"Anliegen {ticket.kind}: {ticket.name} {ticket.phone} {ticket.text}")
    database.close()


def admin_add(username: str, role: str = "owner") -> None:
    """Admin-Benutzer anlegen oder Passwort und TOTP neu setzen."""
    import getpass

    import pyotp

    from cofon.api.auth import MIN_PASSWORD, hasher
    from cofon.data.crypto import parse_master_key
    from cofon.data.postgres import save_admin_user

    owner = required("COFON_ADMIN_DATABASE_URL")
    master = parse_master_key(required("COFON_MASTER_KEY"))
    password = getpass.getpass(f"Neues Passwort (mind. {MIN_PASSWORD} Zeichen): ")
    if len(password) < MIN_PASSWORD:
        raise SystemExit("Passwort zu kurz.")
    if password != getpass.getpass("Wiederholen: "):
        raise SystemExit("Passwörter stimmen nicht überein.")
    secret = pyotp.random_base32()
    save_admin_user(owner, master, username, hasher.hash(password), secret, role)
    uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="CoFon")
    print("In der Authenticator-App als Schlüssel eingeben (wird nur jetzt angezeigt):")
    print(f"  {secret}")
    print(f"  {uri}")


def serve(root: Path, part: str) -> None:
    """Dienste für den Betrieb: api, worker, voice."""
    from cofon import logs
    from cofon.api.context import AppContext, load_bundles
    from cofon.outputs.channels import WebhookSender, mail_from_env, sms_from_env
    from cofon.outputs.events import Notifier, TenantOutputs

    logs.setup()
    errors = validate(root)
    if errors:
        raise SystemExit("Konfiguration fehlerhaft: " + "; ".join(errors))
    bundles = load_bundles(root)
    database = open_database()

    def store(tenant_id: str):
        tenant = bundles[tenant_id].tenant
        return database.tenant(tenant_id, tenant.timezone, tenant.reservations.slot_minutes)

    if part == "api":
        import uvicorn

        from cofon.api.admin import Admin
        from cofon.api.app import create_app
        from cofon.api.auth import Sessions, Throttle

        admin = Admin(
            users=database.admin_users(),
            sessions=Sessions(required("COFON_SESSION_SECRET")),
            throttle=Throttle(),
            audit=database.audit_system,
            beats=database.beats,
        )
        app = create_app(AppContext(bundles, store, database.ping), admin)

        # Nur lokal erreichbar; davor steht Caddy mit TLS.
        host = os.environ.get("COFON_API_HOST", "127.0.0.1")
        uvicorn.run(app, host=host, port=8080, log_config=None, proxy_headers=True)
        return

    if part == "worker":
        from cofon.worker import Worker

        def webhook_secret(tenant_id: str) -> str:
            name = bundles[tenant_id].tenant.notifications.webhook_secret_env
            return os.environ.get(name, "") if name else ""

        notifier = Notifier(sms_from_env(), mail_from_env(), WebhookSender(webhook_secret))
        worker = Worker(bundles, store, notifier, beats=database.beats, beat=database.beat)
        asyncio.run(worker.run())
        return

    from cofon.voice import bot

    asyncio.run(
        bot.serve(
            list(bundles.values()),
            lambda bundle: store(bundle.tenant.id),
            lambda bundle: TenantOutputs(bundle.tenant),
            database.beat,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cofon")
    parser.add_argument("--root", help="Projektordner mit tenants/ und flows/")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="alle Konfigurationen prüfen")
    sim = commands.add_parser("chat", help="Gespräch im Textmodus simulieren")
    sim.add_argument("--tenant", default="demo-imbiss")
    sim.add_argument("--caller", default=None, help="Rufnummer des Anrufers (erfunden)")
    sim.add_argument("--at", type=datetime.fromisoformat, help="Uhrzeit simulieren")
    commands.add_parser("keygen", help="neuen Zufallsschlüssel ausgeben")
    database = commands.add_parser("db", help="Datenbank einrichten oder aufräumen")
    database.add_argument("action", choices=["setup", "purge"])
    usage = commands.add_parser("usage", help="Abrechnung als CSV")
    usage.add_argument("month", help="JJJJ-MM")
    delete = commands.add_parser("tenant-delete", help="Mandant und Schlüssel löschen")
    delete.add_argument("tenant")
    delete.add_argument("--yes", action="store_true", help="wirklich unwiderruflich löschen")
    glass = commands.add_parser("break-glass", help="Notfalleinsicht, wird protokolliert")
    glass.add_argument("tenant")
    glass.add_argument("--reason", required=True)
    admin = commands.add_parser("admin", help="Admin-Benutzer anlegen")
    admin.add_argument("username")
    admin.add_argument("--role", choices=["owner", "support"], default="owner")
    run = commands.add_parser("serve", help="Dienst starten")
    run.add_argument("part", choices=["api", "worker", "voice"])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    root = project_root(args.root)

    if args.command == "validate":
        errors = validate(root)
        for error in errors:
            print(f"FEHLER: {error}", file=sys.stderr)
        if not errors:
            print(f"OK: {len(tenant_ids(root))} Mandant(en), Flows gültig")
        return 1 if errors else 0
    if args.command == "chat":
        asyncio.run(chat(root, args.tenant, args.caller, args.at))
    elif args.command == "keygen":
        from cofon.data.crypto import new_key

        print(new_key())
    elif args.command == "db":
        db_setup(root) if args.action == "setup" else purge(root)
    elif args.command == "usage":
        usage_csv(root, args.month, sys.stdout)
    elif args.command == "tenant-delete":
        from cofon.data.postgres import delete_tenant

        if not args.yes:
            print("Abbruch: Löschen ist unwiderruflich. Mit --yes bestätigen.", file=sys.stderr)
            return 2
        deleted = delete_tenant(required("COFON_ADMIN_DATABASE_URL"), args.tenant)
        print("gelöscht" if deleted else "nicht gefunden")
    elif args.command == "break-glass":
        break_glass(root, args.tenant, args.reason)
    elif args.command == "admin":
        admin_add(args.username, args.role)
    elif args.command == "serve":
        serve(root, args.part)
    return 0


if __name__ == "__main__":
    sys.exit(main())
