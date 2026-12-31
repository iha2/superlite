"""The forecast helpers moved out of plan_lint keep their behaviour and stay importable from it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import forecast_lines  # noqa: E402
import plan_lint  # noqa: E402


def test_helpers_are_the_same_objects_in_plan_lint():
    assert plan_lint._price_needed is forecast_lines._price_needed
    assert plan_lint._run_provider is forecast_lines._run_provider


def test_price_needed_one_line_per_model(monkeypatch):
    monkeypatch.setattr(forecast_lines, "_run_provider", lambda p: "x")
    lines = forecast_lines._price_needed(["m1", "m2"])
    assert len(lines) == 2
    assert all("PRICE NEEDED" in ln for ln in lines)
    assert "m1" in lines[0] and "m2" in lines[1]


def test_skipped_models_read_forecast_skipped_by_user(monkeypatch, tmp_path):
    import prices
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(forecast_lines, "_run_provider", lambda p: "x")
    monkeypatch.setattr(forecast_lines, "run_context", lambda p="": (_ for _ in ()).throw(ValueError("no settings")))
    prices.skip("m2", 10)
    lines = forecast_lines._price_needed(["m1", "m2"])
    assert lines[0].startswith("PRICE NEEDED: model=m1") and lines[1].startswith("PRICE SKIPPED: model=m2")
    assert "forecast skipped by user" in lines[1]
    assert forecast_lines._unpriced_text(["m1", "m2"]) == (
        "forecast unavailable (no price for: m1), forecast skipped by user (m2)")
