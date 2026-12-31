"""Forecast prices end to end: nothing between the plan lint and the price list is mocked except the fetch helper."""
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_lint  # noqa: E402
import plan_tools as pt  # noqa: E402
import predict  # noqa: E402
import prices  # noqa: E402

MID, LARGE = "deepseek/deepseek-v4.1-flash", "deepseek/deepseek-v4-pro-0813"
LIST = {"data": [{"id": MID, "pricing": {"prompt": "0.0000003", "completion": "0.0000012",
                                         "input_cache_read": "0.00000003"}}]}


@pytest.fixture()
def flow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "sekret")
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "agents.json").write_text('{"provider": {"name": "openai-compatible"}}')
    seen = []

    def fetch(req, timeout=5):
        seen.append((req.full_url, dict(req.header_items())))
        return LIST
    monkeypatch.setattr(prices, "fetch_json", fetch)
    return seen


def _lint(tmp_path):
    from test_routing import mech_plan
    plan = pt.Plan.load(str(mech_plan(tmp_path, 2)))
    args = pt.build_parser().parse_args(["schedule", "--plan", "x"])
    return plan_lint._tiers(plan, args, tmp_path / "run", [])[2]


def test_openrouter_list_prices_the_forecast(flow, tmp_path):
    models = predict.load_models()
    assert models["models"]["sonnet"]["model_id"] == MID
    assert models["models"]["sonnet"]["input"] == pytest.approx(0.3)
    assert models["models"]["sonnet"]["cache_read"] == pytest.approx(0.03)
    assert flow and flow[0][0] == "https://openrouter.ai/api/v1/models"
    assert flow[0][1]["Authorization"] == "Bearer sekret"  # the profile's own host gets its key
    assert "input" not in models["models"]["opus"]  # not in the list: unpriced, never another model's price


def test_lint_prices_the_plan_from_the_list(flow, tmp_path):
    line = _lint(tmp_path)
    assert "$" in line and "forecast unavailable" not in line and "PRICE NEEDED" not in line


def test_lint_names_the_real_id_when_the_list_lacks_it(flow, tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "fetch_json", lambda req, timeout=5: {"data": []})
    line = _lint(tmp_path)
    assert f"no price for: {MID}" in line and "sonnet" not in line
    assert f"PRICE NEEDED: model={MID} provider=openai-compatible" in line


def test_remembered_claude_price_is_ignored_under_openai_compatible(flow, tmp_path):
    prices.remember("sonnet", 3.0, 15.0, "user")
    models = predict.load_models()
    assert models["models"]["sonnet"]["input"] == pytest.approx(0.3)  # the list's price of the real id
    flow.clear()
    prices.remember(MID, 9.0, 9.0, "user")
    assert predict.load_models()["models"]["sonnet"]["input"] == 9.0  # a remembered price of the real id wins


def test_stale_remembered_price_is_rechecked_against_the_list(flow, tmp_path):
    prices.remember(MID, 1.0, 2.0, "https://openrouter.ai/api/v1/models")
    data = json.loads((tmp_path / "home" / "model-prices.json").read_text())
    data[MID]["date"] = "2020-01-01"
    (tmp_path / "home" / "model-prices.json").write_text(json.dumps(data))
    line = _lint(tmp_path)
    assert f"PRICE CHANGED: model={MID} old=1/2 new=0.3/1.2 source=https://openrouter.ai/api/v1/models" in line
    assert prices.price_for(MID)["input"] == pytest.approx(0.3)


def test_local_openai_compatible_is_free_but_cloud_tags_are_billed(flow, tmp_path):
    (tmp_path / ".superlite" / "agents.json").write_text(
        '{"provider": {"name": "openai-compatible", "base_url": "http://localhost:11434/v1"}}')
    models = predict.load_models()["models"]
    assert models["haiku"]["model_id"] == "qwen3.8:27b" and models["haiku"]["input"] == 0.0
    assert models["sonnet"]["model_id"] == "deepseek-v4.1-flash:cloud" and "input" not in models["sonnet"]
    assert all("Authorization" not in h for _, h in flow)  # the OpenRouter key never reaches localhost
