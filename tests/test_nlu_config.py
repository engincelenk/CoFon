import json
from datetime import date, time
from pathlib import Path

import httpx
import pytest

from cofon.cli import validate
from cofon.config import ConfigError, load_tenant
from cofon.nlu import rules
from cofon.nlu.llm import LlmNlu
from conftest import NOON, ROOT


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("um halb eins", time(12, 30)),
        ("halb sieben", time(18, 30)),
        ("viertel nach zwölf", time(12, 15)),
        ("viertel vor acht", time(19, 45)),
        ("um 19 Uhr", time(19, 0)),
        ("12:45", time(12, 45)),
        ("18 Uhr 30", time(18, 30)),
        ("so um sieben", time(19, 0)),
        ("zwei Döner", None),
    ],
)
def test_clock(text, expected):
    assert rules.parse_clock(rules.fold(text)) == expected


def test_day_and_phone():
    today = date(2026, 12, 2)
    assert rules.parse_day("morgen", today) == date(2026, 12, 3)
    assert rules.parse_day("am freitag", today) == date(2026, 12, 4)
    assert rules.parse_day("am 3.1.", today) == date(2027, 1, 3)
    assert rules.parse_day("am 24. dezember", today) == date(2026, 12, 24)
    assert rules.parse_phone("null eins sieben eins 000 000 0") == "01710000000"
    assert rules.parse_phone("zwei döner") is None


def test_quantities(bundle):
    mentions = rules.match_items(rules.fold("drei Döner, 2 Cola und Pommes zweimal"), bundle.menu)
    assert [(m.item_id, m.qty) for m in mentions] == [("doener", 3), ("cola", 2), ("pommes", 2)]


def test_example_config_is_valid():
    assert validate(ROOT) == []


def test_config_typo_is_reported(tmp_path: Path):
    import shutil

    shutil.copytree(ROOT / "packages", tmp_path / "packages")
    shutil.copytree(ROOT / "tenants", tmp_path / "tenants")
    path = tmp_path / "tenants" / "demo-imbiss" / "tenant.yaml"
    path.write_text(path.read_text("utf-8") + "\nretention_day: 5\n", "utf-8")
    with pytest.raises(ConfigError, match="retention_day"):
        load_tenant(tmp_path, "demo-imbiss")


def test_tenant_id_cannot_escape_folder():
    with pytest.raises(ValueError):
        load_tenant(ROOT, "../x")


def _llm(content: dict, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LlmNlu("https://llm.invalid/v1", "test", "test-model", client=client)


async def test_llm_output_is_validated_against_menu(bundle):
    seen: list = []
    nlu = _llm(
        {
            "items": [
                {"id": "doener", "qty": 1, "variant": "riesig", "extras": ["gold"]},
                {"id": "hummer", "qty": 1},
            ]
        },
        seen,
    )
    parse = await nlu.parse("so ein Teil vom Spieß", "items", bundle.menu, NOON)
    assert [(m.item_id, m.variant_id, m.extras) for m in parse.items] == [("doener", None, [])]
    assert parse.llm_in == 100 and len(seen) == 1


async def test_llm_not_called_when_rules_suffice(bundle):
    seen: list = []
    nlu = _llm({}, seen)
    await nlu.parse("zwei Cola", "items", bundle.menu, NOON)
    assert seen == []


async def test_llm_failure_falls_back(bundle):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    nlu = LlmNlu("https://llm.invalid/v1", "test", "m", client=client)
    parse = await nlu.parse("etwas Unklares", "items", bundle.menu, NOON)
    assert parse.items == []
