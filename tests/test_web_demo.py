"""Das Bündel der Browser-Demo ist aktuell und läuft ohne den Rest des Pakets."""

import subprocess
import sys

from conftest import ROOT


def test_bundle_is_current():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_web_demo
    finally:
        sys.path.pop(0)
    stored = build_web_demo.TARGET.read_text(encoding="utf-8")
    assert stored == build_web_demo.render(), "python scripts/build_web_demo.py ausführen"


def test_bundle_runs_standalone(tmp_path):
    import json

    files = json.loads((ROOT / "web" / "demo" / "bundle.json").read_text(encoding="utf-8"))
    for name, content in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    script = (
        "import sys, asyncio\n"
        f"sys.path[:0] = [{str(tmp_path)!r}, {str(tmp_path / 'src')!r}]\n"
        "from demo import Demo\n"
        f"demo = Demo({str(tmp_path)!r})\n"
        "async def run():\n"
        "    await demo.start()\n"
        "    for t in ['eine Currywurst', \"das war's\", 'ja', 'gleich', 'Muster',\n"
        "              '0171 0000000', 'ja', 'nein']:\n"
        "        result = await demo.say(t)\n"
        "    assert result['done'] and 'BESTELLUNG' in result['slips'][0], result\n"
        "    import cofon\n"
        f"    assert cofon.__file__.startswith({str(tmp_path)!r}), cofon.__file__\n"
        "asyncio.run(run())\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True, cwd=tmp_path)
