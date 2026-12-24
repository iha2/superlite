import json
from pathlib import Path

MARKET = Path(__file__).resolve().parents[2] / ".claude-plugin" / "marketplace.json"


def test_marketplace_retires_the_plugin():
    market = json.loads(MARKET.read_text(encoding="utf-8"))
    assert "adversary" not in [p["name"] for p in market["plugins"]]
    assert market["renames"] == {"adversary": None}
    assert market["plugins"][0]["name"] == "superlite"
    assert "forceRemoveDeletedPlugins" not in market
