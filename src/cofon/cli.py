"""Kommandozeile: Konfiguration prüfen, Textmodus, Betrieb."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

from cofon.config import ConfigError, load_flows, load_tenant, tenant_ids
from cofon.engine import DialogEngine
from cofon.engine.blocks import BLOCKS


def project_root(value: str | None = None) -> Path:
    return Path(value or os.environ.get("COFON_ROOT") or ".").resolve()


def validate(root: Path) -> list[str]:
    """Gibt alle gefundenen Fehler zurück."""
    errors: list[str] = []
    try:
        flows = load_flows(root / "flows")
    except ConfigError as exc:
        return [str(exc)]
    for flow in flows.values():
        if flow.start not in flow.states:
            errors.append(f"{flow.id}: Startzustand '{flow.start}' fehlt")
        for name, state in flow.states.items():
            where = f"{flow.id}.{name}"
            if state.block not in BLOCKS:
                errors.append(f"{where}: unbekannter Block '{state.block}'")
            targets = [state.next, state.get("back")]
            if state.block == "confirm":
                targets.append(state.get("on_no"))
            if state.block == "find_booking":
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cofon")
    parser.add_argument("--root", help="Projektordner mit tenants/ und flows/")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="alle Konfigurationen prüfen")
    sim = commands.add_parser("chat", help="Gespräch im Textmodus simulieren")
    sim.add_argument("--tenant", default="demo-imbiss")
    sim.add_argument("--caller", default=None, help="Rufnummer des Anrufers (erfunden)")
    sim.add_argument("--at", type=datetime.fromisoformat, help="Uhrzeit simulieren")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
