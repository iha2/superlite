import json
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


# ---- F-Q-1: lookups use the run's provider profile and the real model id ----

def use_provider(monkeypatch, tmp_path, name, base_url=None):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    (tmp_path / ".superlite").mkdir(exist_ok=True)
    prov = {"name": name, **({"base_url": base_url} if base_url else {})}
    (tmp_path / ".superlite" / "agents.json").write_text(json.dumps({"provider": prov}))


def recording_prices(monkeypatch, table):
    calls = []

    def price_for(model, profile=None, base_url=None):
        calls.append((model, (profile or {}).get("name"), base_url))
        return table.get(model)
    fake = types.SimpleNamespace(price_for=price_for, needed_line=lambda m, p: f"PRICE NEEDED: model={m} provider={p}")
    monkeypatch.setitem(sys.modules, "prices", fake)
    return calls


def test_lookup_passes_profile_base_url_and_the_real_model_id(monkeypatch, tmp_path):
    use_provider(monkeypatch, tmp_path, "openai-compatible")
    calls = recording_prices(monkeypatch, {"deepseek/deepseek-v4.1-flash": SONNET})
    m = predict.load_models(models_file(tmp_path))
    assert ("deepseek/deepseek-v4.1-flash", "openai-compatible", "https://openrouter.ai/api/v1") in calls
    assert m["models"]["sonnet"]["input"] == 2.0 and m["models"]["sonnet"]["model_id"] == "deepseek/deepseek-v4.1-flash"
    assert all(model != "sonnet" for model, _, _ in calls)
    assert "input" not in m["models"]["haiku"]  # qwen/qwen3.8-27b has no price


def test_remembered_claude_price_never_prices_an_openai_compatible_model(monkeypatch, tmp_path):
    use_provider(monkeypatch, tmp_path, "openai-compatible")
    recording_prices(monkeypatch, {"sonnet": SONNET, "haiku": SONNET})
    m = predict.load_models(models_file(tmp_path))
    c = predict.cost_from({"loc": 100}, 40000, "sonnet", m, predict.load_coef())
    assert c["usd"] is None and c["unpriced"] == ["deepseek/deepseek-v4.1-flash"]


def test_anthropic_keeps_the_size_alias_key(monkeypatch, tmp_path):
    use_provider(monkeypatch, tmp_path, "anthropic")
    calls = recording_prices(monkeypatch, {"sonnet": SONNET})
    m = predict.load_models(models_file(tmp_path))
    assert m["models"]["sonnet"]["input"] == 2.0 and ("sonnet", "anthropic", None) in calls


def test_local_base_url_maps_to_the_local_ids(monkeypatch, tmp_path):
    use_provider(monkeypatch, tmp_path, "openai-compatible", "http://localhost:11434/v1")
    calls = recording_prices(monkeypatch, {})
    predict.load_models(models_file(tmp_path))
    assert {c[0] for c in calls} == {"deepseek-v4.1-flash:cloud", "qwen3.8:27b"}
    assert all(c[2] == "http://localhost:11434/v1" for c in calls)


def test_price_needed_line_names_the_real_model_id(monkeypatch, tmp_path):
    import plan_lint
    use_provider(monkeypatch, tmp_path, "openai-compatible")
    recording_prices(monkeypatch, {})
    lines = plan_lint._price_needed(["sonnet"], str(tmp_path / "none.md"))
    assert lines == ["PRICE NEEDED: model=deepseek/deepseek-v4.1-flash provider=openai-compatible"]
    assert "sonnet" not in lines[0]
    use_provider(monkeypatch, tmp_path, "anthropic")
    assert "model=sonnet " in plan_lint._price_needed(["sonnet"])[0]


def test_lint_line_under_openai_compatible_names_the_real_model(monkeypatch, tmp_path):
    from test_routing import mech_plan
    import plan_lint
    import plan_tools as pt
    use_provider(monkeypatch, tmp_path, "openai-compatible")
    recording_prices(monkeypatch, {})
    plan = pt.Plan.load(str(mech_plan(tmp_path, 2)))
    args = pt.build_parser().parse_args(["schedule", "--plan", "x"])
    _, _, line = plan_lint._tiers(plan, args, tmp_path / "run", [])
    first, *needed = line.split("\n")
    assert "no price for:" in first and "sonnet" not in line and "haiku" not in line
    assert needed and all(n.startswith("PRICE NEEDED: model=") for n in needed)


# ---- F-C-1: P98 P99 P105 ----

OPUS = {"input": 15.0, "output": 75.0, "cache_read": 1.5, "cache_write": 18.75, "source": "user", "date": "2026-12-27"}


def test_p98_a_role_model_override_prices_the_execution_model_and_keeps_the_tier_timing(monkeypatch, tmp_path):
    use_provider(monkeypatch, tmp_path, "anthropic")
    (tmp_path / ".superlite" / "agents.json").write_text(json.dumps(
        {"provider": {"name": "anthropic"}, "agents": {"implement.standard": {"model": "opus"}}}))
    calls = recording_prices(monkeypatch, {"sonnet": SONNET, "opus": OPUS, "haiku": SONNET})
    m = predict.load_models(models_file(tmp_path))
    assert m["models"]["sonnet"]["input"] == 15.0 and m["models"]["sonnet"]["model_id"] == "opus"  # opus price
    assert m["models"]["haiku"]["input"] == 2.0  # implement.mechanical is not overridden
    assert m["models"]["sonnet"]["output_tps"] == 80  # timing stays the routing tier's
    assert ("sonnet", "anthropic", None) not in calls


def test_p99_the_plan_host_prices_predict_main_and_the_projection(monkeypatch, tmp_path):
    from test_routing import mech_plan
    use_provider(monkeypatch, tmp_path, "anthropic")
    (tmp_path / ".superlite" / "agents.json").unlink()  # no settings: the plan's host picks the provider
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    plan = mech_plan(tmp_path, 2)
    plan.write_text(plan.read_text() + "\n**Execution:** host=codex\n")
    seen = []
    real = predict.load_models
    monkeypatch.setattr(predict, "load_models", lambda path=None, plan_path="", recheck=False:
                        seen.append(plan_path) or real(path, plan_path, recheck))
    recording_prices(monkeypatch, {})
    predict.main(["--plan", str(plan)])
    report.build_projection(plan)
    assert seen.count(str(plan)) == 2  # predict.main and build_projection (load_coef may load models too)
    calls = recording_prices(monkeypatch, {})
    predict.load_models(plan_path=str(plan))
    assert calls and all(c[1] == "openai" for c in calls)


def test_p105_rates_profile_keeps_the_configured_key_env(monkeypatch, tmp_path):
    import rates
    use_provider(monkeypatch, tmp_path, "openai-compatible")
    (tmp_path / ".superlite" / "agents.json").write_text(json.dumps(
        {"provider": {"name": "openai-compatible", "api_key_env": "MY_GATEWAY_KEY"}}))
    _, profile, _ = rates.provider_ctx()
    assert profile["api_key_env"] == "MY_GATEWAY_KEY" and "api_key_explicit" in profile


def test_p113_cache_write_1h_defaults_to_twice_input_and_explicit_wins(monkeypatch, tmp_path):
    fake_prices(monkeypatch, {"sonnet": SONNET, "haiku": dict(SONNET, cache_write_1h=7.0)})
    m = predict.load_models(models_file(tmp_path))["models"]
    assert m["sonnet"]["cache_write_5m"] == 2.5 and m["sonnet"]["cache_write_1h"] == 4.0  # input x 2, not the 5m rate
    assert m["haiku"]["cache_write_1h"] == 7.0
