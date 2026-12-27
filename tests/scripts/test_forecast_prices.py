import sys
import types
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import predict  # noqa: E402
import report  # noqa: E402

SONNET = {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5, "source": "user", "date": "2026-12-27"}


def fake_prices(monkeypatch, table):
    fake = types.SimpleNamespace(
        price_for=lambda model, profile=None, base_url=None: table.get(model),
        needed_line=lambda model, provider: f"PRICE NEEDED: model={model} provider={provider}: ask the user")
    monkeypatch.setitem(sys.modules, "prices", fake)


def models_file(tmp_path, with_prices=True):
    p = tmp_path / "models.json"
    extra = '"input": 9, "output": 9, "cache_read": 9, ' if with_prices else ""
    p.write_text('{"models": {"sonnet": {%s"output_tps": 80}, "haiku": {"output_tps": 150}}}' % extra)
    return p


def test_forecast_with_remembered_price(monkeypatch, tmp_path):
    fake_prices(monkeypatch, {"sonnet": SONNET})
    m = predict.load_models(models_file(tmp_path))
    assert m["models"]["sonnet"]["input"] == 2.0 and m["models"]["sonnet"]["output_tps"] == 80
    c = predict.cost_from({"loc": 100}, 40000, "sonnet", m, predict.load_coef())
    assert c["usd"]["total"] > 0 and "unpriced" not in c


def test_forecast_unavailable_prints_price_needed(monkeypatch, tmp_path):
    fake_prices(monkeypatch, {"sonnet": SONNET})
    m = predict.load_models(models_file(tmp_path))  # file prices ignored; haiku has none
    assert "input" not in m["models"]["haiku"]
    c = predict.cost_from({"loc": 100}, 40000, "haiku", m, predict.load_coef())
    assert c["usd"] is None and c["unpriced"] == ["haiku"] and c["tokens"]["output"] > 0
    import plan_lint
    lines = plan_lint._price_needed(["haiku"])
    assert lines[0].startswith("PRICE NEEDED: model=haiku provider=")


def test_lint_line_without_prices(monkeypatch, tmp_path):
    from test_routing import mech_plan
    import plan_lint
    import plan_tools as pt
    fake_prices(monkeypatch, {})
    plan = pt.Plan.load(str(mech_plan(tmp_path, 2)))
    args = pt.build_parser().parse_args(["schedule", "--plan", "x"])
    _, _, line = plan_lint._tiers(plan, args, tmp_path / "run", [])
    first, *needed = line.split("\n")
    assert "forecast unavailable (no price for:" in first and "$" not in first
    assert needed and all(n.startswith("PRICE NEEDED: model=") for n in needed)


def test_report_without_prices(monkeypatch, tmp_path):
    from test_routing import mech_plan
    fake_prices(monkeypatch, {})
    proj = report.build_projection(mech_plan(tmp_path, 2))
    assert proj["cost_usd"] is None and all(t["cost_usd"] is None for t in proj["tasks"].values())
    assert report.delta(proj["cost_usd"], 1.0) == {"abs": None, "pct": None}


def test_price_needed_names_the_runs_real_provider(monkeypatch, tmp_path):
    import plan_lint
    fake_prices(monkeypatch, {})
    plan = tmp_path / "p.md"
    plan.write_text("# P\n\n**Execution:** host=codex\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERLITE_HOST", "gemini")
    assert "provider=google" in plan_lint._price_needed(["m"], str(plan))[0]
    monkeypatch.delenv("SUPERLITE_HOST")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "agents.json").write_text('{"provider": {"name": "openai"}}')
    assert "provider=openai" in plan_lint._price_needed(["m"], str(plan))[0]
