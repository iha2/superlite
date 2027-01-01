"""report.py: projected vs actual build report, the saved projection, n/a where nothing is projected, delta math."""
from __future__ import annotations

import json

import sys

import pytest

from test_plan_tools import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import report  # noqa: E402
from test_metrics_history import setup_run
from test_plan_tools import SCRIPTS, run
from test_routing import mech_plan

REPORT = SCRIPTS / "report.py"


def go(tmp_path, p, *extra):
    cp = run(REPORT, "--plan", p, "--dir", tmp_path / ".superlite", *extra, cwd=tmp_path)
    assert cp.returncode == 0, cp.both
    return cp.out


def fixture(tmp_path):
    p = mech_plan(tmp_path, 2)
    setup_run(tmp_path)
    return p


@pytest.mark.usefixtures("claude_prices")  # without prices every cost is unknown (None), not $0
def test_normal_run_with_saved_projection_and_tests(tmp_path):
    p = fixture(tmp_path)
    sl = tmp_path / ".superlite"
    assert run(SCRIPTS / "plan_tools.py", "lint", "--stable", "--plan", p, cwd=tmp_path).returncode in (0, 1)
    assert (sl / "projection.json").is_file()  # written by the stable lint
    (sl / "test-summary.json").write_text(json.dumps({"passed": 9, "failed": 1, "skipped": 0}), encoding="utf-8")
    c = json.loads(go(tmp_path, p, "--json"))
    assert c["projection_note"].startswith("projection: fixed forecast")
    h = c["headline"]
    assert h["wall_min"]["projected"] and h["wall_min"]["actual"] is not None and h["agents"]["actual"] == 2
    assert c["quality"]["tests"]["failed"] == 1 and c["quality"]["first_time_n"] == 3 and c["quality"]["first_time_pass"] == 2
    assert c["concurrency"]["peak"] >= 1 and c["cost_split"]["total_usd"] >= c["cost_split"]["agents_usd"]
    txt = go(tmp_path, p)  # the default is the summary
    assert "tests 9 passed, 1 failed" in txt and "takeaway: " in txt and "model mix:" not in txt and len(txt.splitlines()) <= 10
    assert txt.rstrip().splitlines()[-1] == "Full report: " + (p.with_name(p.stem + ".report.md")).as_posix()
    full = go(tmp_path, p, "--full")
    assert "Projected" in full and "model mix:" in full and full.splitlines() == (sl / "report.md").read_text(encoding="utf-8").splitlines() == p.with_name(p.stem + ".report.md").read_text(encoding="utf-8").splitlines()
    assert json.loads((sl / "report.json").read_text(encoding="utf-8"))["quality"]["tests"]["failed"] == 1


def test_missing_projection_recomputes_with_a_note_and_stays_fixed_once_saved(tmp_path):
    p = fixture(tmp_path)
    txt = go(tmp_path, p, "--full")
    assert "no saved forecast, recomputed" in txt
    sl = tmp_path / ".superlite"
    report.save_projection(p, sl)
    first = (sl / "projection.json").read_text(encoding="utf-8")
    p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert report.save_projection(p, sl) is None and (sl / "projection.json").read_text(encoding="utf-8") == first
    assert "(plan edited since)" in go(tmp_path, p, "--full")


def test_unreadable_plan_gives_na_never_invented_numbers(tmp_path):
    fixture(tmp_path)
    bad = tmp_path / "missing-plan.md"
    proj, note = report.load_projection(bad, tmp_path / ".superlite")
    assert proj is None and "n/a" in note
    h = {"wall_min": {"projected": None, "actual": 3.0}}
    assert report.delta(None, 3.0) == {"abs": None, "pct": None}
    assert report.delta(0, 3.0) == {"abs": 3.0, "pct": None} and h


def test_missing_test_summary_is_na(tmp_path):
    p = fixture(tmp_path)
    assert "tests n/a (no test-summary.json)" in go(tmp_path, p, "--full") and "  tests n/a;" in go(tmp_path, p)


def test_delta_math_and_takeaway(tmp_path):
    assert report.delta(10.0, 8.2) == {"abs": -1.8, "pct": -18.0}
    assert report.delta(2.0, 3.0) == {"abs": 1.0, "pct": 50.0}
    c = {"headline": {"wall_min": {"projected": 10.0, "actual": 8.2}, "cost_usd_agents": {"projected": 2.0, "actual": 2.18}},
         "tasks": [{"task": "T13", "delta": {"abs": 2.0, "pct": 90.0}}]}
    assert report.takeaway(c) == "ran 18% faster than projected; cost 9% over; biggest miss T13"
    c["headline"]["wall_min"]["projected"] = None
    assert report.takeaway(c).startswith("cost 9% over")
    rows = [{"start_s": 0, "done_s": 60}, {"start_s": 60, "done_s": 120}, {"start_s": 30, "done_s": 90}]
    assert report.peak_concurrency(rows) == 2  # an end and a start at the same second do not overlap


def test_two_builds_in_one_project_keep_two_reports_and_list_and_show_them(tmp_path):
    p1 = fixture(tmp_path)
    go(tmp_path, p1)
    p2 = mech_plan(tmp_path, 1, name="second.md")
    go(tmp_path, p2)  # the same .superlite, a second plan: the latest copy changes, the first build's pair stays
    assert p1.with_name("plan.report.md").is_file() and p2.with_name("second.report.md").is_file()
    assert p1.with_name("plan.report.json").is_file() and p2.with_name("second.report.json").is_file()
    assert (tmp_path / ".superlite" / "report.md").read_bytes() == p2.with_name("second.report.md").read_bytes()
    lst = run(REPORT, "--list", "--plans", tmp_path, cwd=tmp_path).out
    assert "plan  " in lst and "second  " in lst
    assert len(lst.strip().splitlines()) == 2 and "time " in lst and "cost " in lst
    shown = run(REPORT, "--show", "plan", "--plans", tmp_path, cwd=tmp_path).out
    assert shown.startswith("build report (projected -> actual)") and "plan.report.md" in shown
    assert "model mix:" in run(REPORT, "--show", "plan.md", "--full", "--plans", tmp_path, cwd=tmp_path).out
    assert "no stored report for nope" in run(REPORT, "--show", "nope", "--plans", tmp_path, cwd=tmp_path).out


def test_post_finish_report_uses_the_matching_archive(tmp_path):
    p = fixture(tmp_path)
    sl = tmp_path / ".superlite"
    import run_archive
    archived = run_archive.archive(sl, "done", plan=p.as_posix(), rid="finished")
    assert archived is not None and not (sl / "metrics.jsonl").exists()
    out = go(tmp_path, p)
    assert "build report (projected -> actual)" in out
    assert (archived / "report.json").is_file()
    assert p.with_name("plan.report.json").is_file()


def test_report_rechecks_read_the_cache_only_for_the_plans_harness(tmp_path, monkeypatch):
    """F-A-2: no mock in report.py; cached_only findings under the plan's harness; nothing fetched or written."""
    import prices
    import providers
    import recheck
    assert "unittest" not in (SCRIPTS / "report.py").read_text(encoding="utf-8")
    home = tmp_path / "home"
    monkeypatch.setenv("SUPERLITE_HOME", str(home))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    monkeypatch.chdir(tmp_path)
    plan = tmp_path / "plan.md"
    plan.write_text("# P\n\n**Execution:** host=codex\n", encoding="utf-8")
    assert report.plan_harness(plan) == "codex" and report.plan_harness(None) == "claude-code"
    monkeypatch.setattr(recheck, "list_models", lambda *a, **k: pytest.fail("fetched a model list"))
    monkeypatch.setattr(prices, "fetch_json", lambda *a, **k: pytest.fail("fetched a price list"))
    assert report.recheck_lines("claude-code") == []  # Claude with no settings: nothing
    home.mkdir()
    (home / "model-checks.json").write_text(json.dumps({recheck.cache_key("openai", providers.load("openai")): {"confirmed": "2020-01-01", "models": ["gpt-x"]}}))
    prices.remember("gpt-6.2-sol", 1.0, 2.0, "user")
    rows = json.loads((home / "model-prices.json").read_text())
    rows["gpt-6.2-sol"]["date"] = "2020-01-01"
    (home / "model-prices.json").write_text(json.dumps(rows))
    before = {p.name: p.read_bytes() for p in home.iterdir()}
    lines = report.recheck_lines("codex")
    assert "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)" in lines
    assert any(l.startswith("PRICE RECHECK: model=gpt-6.2-sol") for l in lines)
    assert {p.name: p.read_bytes() for p in home.iterdir()} == before


def test_report_saves_the_date_each_price_was_set(tmp_path, claude_prices):
    import prices
    prices.confirm("sonnet")
    checked = prices._read("model-prices.json")["sonnet"]["checked"]
    prices._update("model-prices.json", lambda d: [d[m].__setitem__("date", "2026-11-0%d" % i) for i, m in enumerate(d, 1)])
    dates = {m: r["date"] for m, r in prices._read("model-prices.json").items()}
    p = fixture(tmp_path)
    txt = go(tmp_path, p)
    saved = json.loads((tmp_path / ".superlite" / "report.json").read_text(encoding="utf-8"))["prices_used"]
    assert saved and all(r["date"] == dates[r["model"]] and r["source"] == "test" for r in saved)
    assert set(r["model"] for r in saved) >= {"sonnet"}
    cost_line = next(ln for ln in txt.splitlines() if "agent cost USD" in ln)
    assert "(prices set 2026-11-0" in cost_line
    full = go(tmp_path, p, "--full")
    assert f"  sonnet 2/10, cache read 0.1, write 2.5 (5m) 4 (1h), set {dates['sonnet']}, checked {checked} (test)" in full


def test_project_price_has_no_date_and_unpriced_run_lists_none(tmp_path):
    p = fixture(tmp_path)
    assert json.loads(go(tmp_path, p, "--json"))["prices_used"] == []
    assert "prices used" not in go(tmp_path, p, "--full")
    (tmp_path / "superlite.json").write_text(json.dumps({"version": 1, "models": {"sonnet": {"input": 3, "output": 4}}}), encoding="utf-8")
    assert "  sonnet 3/4, cache read 0.3, write 3.75 (5m) 6 (1h), no date (project)" in go(tmp_path, p, "--full")


def test_partly_overridden_price_is_shown_as_billed_and_undated(tmp_path, monkeypatch, claude_prices):
    import metrics
    import rates
    monkeypatch.chdir(tmp_path)
    (tmp_path / "superlite.json").write_text(json.dumps({"version": 1, "models": {"sonnet": {"input": 3}}}), encoding="utf-8")
    with rates.record_used() as used:
        usd, _ = metrics.spend(dict(metrics._empty(), input=1_000_000), metrics.load_prices(), "claude-sonnet-5-6")
    row, = used()
    assert usd == row["input"] == 3 and row["output"] == 10 and row["date"] is None and row["source"] == "project"


def test_built_in_local_model_has_no_set_date(monkeypatch):
    import prices
    import rates
    monkeypatch.setattr(prices, "price_for", lambda *a, **k: prices._entry(0, 0, "local", 0, 0))
    with rates.record_used() as used:
        rates.price_of({}, "qwen3.8:27b")
    assert [(r["model"], r["date"]) for r in used()] == [("qwen3.8:27b", None)]


def test_recorded_price_is_the_billed_one_even_if_the_store_changes(claude_prices):
    import metrics
    import prices
    import rates
    tok = dict(metrics._empty(), cache_write_1h=1_000_000)
    with rates.record_used() as used:
        card = metrics.load_prices()
        prices.remember("sonnet", 50, 60, "other session")  # after the card was read: not what is billed
        assert metrics.spend(tok, card, "sonnet")[0] == pytest.approx(4.0)
        metrics.spend(tok, card, "sonnet")  # a hit in the card
    row, = used()
    assert (row["input"], row["output"], row["source"]) == (2, 10, "test")
    assert (row["cache_read"], row["cache_write"], row["cache_write_1h"]) == (0.1, 2.5, 4)


def test_explicit_cache_rates_are_saved():
    import metrics
    import prices
    import rates
    prices.remember("sonnet", 2, 10, "https://example.test/p", 0.3, 2.6, 4.1)
    with rates.record_used() as used:
        metrics.spend(dict(metrics._empty(), input=1), metrics.load_prices(), "claude-sonnet-5-6")
    row, = used()
    assert (row["cache_read"], row["cache_write"], row["cache_write_1h"]) == (0.3, 2.6, 4.1) and row["estimated"] is False


def test_host_reported_dollars_are_not_dated_by_our_prices(tmp_path, claude_prices):
    p = fixture(tmp_path)
    with open(tmp_path / ".superlite" / "metrics.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ev": "host_usage", "host": "claude-code", "session_id": "s1", "usd": 9.0}) + "\n")
    txt = go(tmp_path, p)
    assert json.loads((tmp_path / ".superlite" / "report.json").read_text(encoding="utf-8"))["cost_source"] == "host"
    assert "prices set" not in txt
    assert "for the per-task estimates only" in go(tmp_path, p, "--full")


def test_summary_says_when_some_prices_have_no_date():
    import report
    rows = [{"date": "2026-11-01"}, {"date": None}]
    assert report._price_dates(rows) == " (prices set 2026-11-01, some without a date)"
    assert report._price_dates(rows[:1]) == " (prices set 2026-11-01)" and report._price_dates(rows[1:]) == ""
