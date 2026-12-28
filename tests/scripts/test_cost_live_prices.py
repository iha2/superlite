import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cost  # noqa: E402
import metrics  # noqa: E402


def fake_prices(monkeypatch, table):
    mod = types.ModuleType("prices")
    mod.price_for = lambda model, profile=None, base_url=None: table.get(model)
    mod.needed_line = lambda model, provider: f"PRICE NEEDED: model={model} provider={provider}: ask"
    monkeypatch.setitem(sys.modules, "prices", mod)


def rows(tmp_path, *items):
    (tmp_path / "metrics.jsonl").write_text(
        "\n".join(json.dumps({"ev": "host_usage", **i}) for i in items) + "\n", encoding="utf-8")
    return tmp_path


def test_host_usd_used_as_is(tmp_path, monkeypatch):
    fake_prices(monkeypatch, {})
    run = rows(tmp_path, {"agent_id": "a", "agent_type": "x", "model": "gpt-6.2-sol", "usd": 1.5, "host": "codex"})
    s = cost.summary(run)
    assert s["usd"] == 1.5 and s["source"] == "host"
    assert s["unpriced_models"] == ["coordinator (codex session)"]  # agent rows only: the coordinator share is unknown, not $0
    assert not any(x.startswith("PRICE NEEDED") for x in s["price_needed"])  # no price fixes it


def test_rates_from_price_for_not_file(tmp_path, monkeypatch):
    fake_prices(monkeypatch, {"gpt-6.2-sol": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5}})
    run = rows(tmp_path, {"agent_id": "a", "model": "gpt-6.2-sol", "input": 1_000_000, "output": 100_000,
                          "host": "codex"})
    s = cost.summary(run)
    assert s["usd"] == pytest.approx(3.0) and s["source"] == "host+rates"


def test_claude_family_fallback(tmp_path, monkeypatch):
    fake_prices(monkeypatch, {"sonnet": {"input": 2.0, "output": 10.0, "cache_read": 0.1}})
    assert metrics.load_prices()["sonnet"][0] == pytest.approx(2.0 / 1e6)
    assert "haiku" not in metrics.load_prices()
    run = rows(tmp_path, {"agent_id": "a", "model": "claude-sonnet-x", "input": 1_000_000, "host": "claude-code"})
    assert cost.summary(run)["usd"] == pytest.approx(2.0)


def test_unpriced_row_reports_tokens(tmp_path, monkeypatch):
    fake_prices(monkeypatch, {})
    run = rows(tmp_path, {"agent_id": "a", "agent_type": "b", "model": "gpt-6.2-sol", "input": 500, "output": 5,
                          "host": "codex"})
    s = cost.summary(run)
    assert s["agents"][0]["usd"] is None and s["agents"][0]["tokens"] == 505
    assert s["agents"][0]["source"] == "not reported by openai"
    assert s["usd"] is None and s["unpriced_models"] == ["coordinator (codex session)", "gpt-6.2-sol"]  # unpriced is not $0
    assert "no price: coordinator (codex session), gpt-6.2-sol" in cost.line(run).splitlines()[0]
    assert s["price_needed"][0].startswith("PRICE NEEDED: model=gpt-6.2-sol provider=openai")
    assert "n/a (not reported by openai)" in cost.line(run)


def test_models_json_has_no_prices():
    m = json.loads((ROOT / "skills/swarm/config/models.json").read_text(encoding="utf-8"))
    assert m["reference_model"] == "sonnet"
    for v in m["models"].values():
        assert set(v) == {"output_tps"}


def test_unpriced_row_names_the_settings_provider(tmp_path, monkeypatch):
    fake_prices(monkeypatch, {})
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "agents.json").write_text('{"provider": {"name": "google"}}')
    run = tmp_path
    (run / "metrics.jsonl").write_text(json.dumps(
        {"ev": "host_usage", "agent_id": "a", "agent_type": "b", "model": "m-x", "input": 5, "output": 5,
         "host": "claude-code"}) + "\n")
    s = cost.summary(run)
    assert s["agents"][0]["source"] == "not reported by google"
