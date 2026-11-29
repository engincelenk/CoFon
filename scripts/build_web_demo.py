"""Baut web/demo/bundle.json: die Teile von CoFon, die die Browser-Demo braucht.

Aufruf:  python scripts/build_web_demo.py
Achtung: Alles in diesem Bündel ist für Besucher der Seite lesbar.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "web" / "demo" / "bundle.json"

SOURCES = [
    "src/cofon/__init__.py",
    "src/cofon/config.py",
    "src/cofon/models.py",
    "src/cofon/speech.py",
    "src/cofon/data/__init__.py",
    "src/cofon/data/memory.py",
    "src/cofon/engine/__init__.py",
    "src/cofon/engine/core.py",
    "src/cofon/engine/blocks.py",
    "src/cofon/nlu/__init__.py",
    "src/cofon/nlu/base.py",
    "src/cofon/nlu/rules.py",
    "src/cofon/outputs/__init__.py",
    "src/cofon/outputs/receipt.py",
]
# Nur der erfundene Demo-Mandant, niemals echte Betriebe.
CONFIG = ["tenants/demo-imbiss/tenant.yaml", "tenants/demo-imbiss/menu.yaml"]


def build() -> dict[str, str]:
    flows = sorted((ROOT / "packages" / "gastro" / "flows").glob("*.yaml"))
    paths = SOURCES + CONFIG + [f"packages/gastro/flows/{p.name}" for p in flows]
    files = {path: (ROOT / path).read_text(encoding="utf-8") for path in paths}
    files["demo.py"] = (ROOT / "web" / "demo" / "demo.py").read_text(encoding="utf-8")
    return files


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, sort_keys=True, indent=0) + "\n"


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8", newline="\n")
    print(f"{TARGET} ({TARGET.stat().st_size // 1024} KB)")
