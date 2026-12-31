"""F-Q-2: unknown cost is never $0. A model with no price (a non-Claude model through a proxy, a host row naming none)
is reported as unpriced in metrics, budget, report, history and cost, and one `prices set` fixes all of them."""
from __future__ import annotations

import json
import sys

import pytest

from test_metrics_history import transcript
from test_plan_tools import SCRIPTS, run
from test_routing import mech_plan

sys.path.insert(0, str(SCRIPTS))
import budget  # noqa: E402
import cost  # noqa: E402
import history  # noqa: E402
import metrics  # noqa: E402
import prices  # noqa: E402
import report  # noqa: E402

PROXY = "deepseek/foo-1"
GAP = "coordinator (claude-code session)"  # agent rows only: the coordinator share is unknown, never $0
BUDGET = SCRIPTS / "budget.py"
REPORT = SCRIPTS / "report.py"


def proxy_run(tmp_path, model=PROXY, cap="5"):
    """A plan with a budget cap and one agent per task on `model`, plus a coordinator transcript on the same model."""
    p = mech_plan(tmp_path, 2)
    text = p.read_text(encoding="utf-8").replace("**Goal:** x.", "**Goal:** x.\n**Budget-usd:** " + cap)
    p.write_text(text, encoding="utf-8")
    sl = tmp_path / ".superlite"
    sl.mkdir(exist_ok=True)
    ta, tb, main = tmp_path / "a1.jsonl", tmp_path / "b1.jsonl", tmp_path / "main.jsonl"
    transcript(ta, [("Implement T1 slug", [("Bash", "")], "Status: DONE. ok")], model=model)
    transcript(tb, [("Implement T2 feed", [("Bash", "")], "Status: DONE. ok")], model=model)
    transcript(main, [("go", [("Bash", "")], "done")], model=model)
    rows = [{"ev": "launch", "t": 1_700_000_000_000, "agent_id": "a1", "type": "implementer", "model": model, "desc": "T1 slug"},
            {"ev": "launch", "t": 1_700_000_005_000, "agent_id": "b1", "type": "implementer", "model": model, "desc": "T2 feed"},
            {"ev": "stop", "t": 1_700_000_190_000, "agent_id": "a1", "type": "implementer", "transcript": str(ta), "last": "Status: DONE"},
            {"ev": "stop", "t": 1_700_000_190_000, "agent_id": "b1", "type": "implementer", "transcript": str(tb), "last": "Status: DONE",
             "session_transcript": str(main)}]
    (sl / "metrics.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p, sl


def test_no_family_model_is_unpriced_not_the_sonnet_price(tmp_path, claude_prices):
    _, sl = proxy_run(tmp_path)
    recs = {r["task"]: r for r in metrics.task_records(sl)}
    assert recs["T1"]["cost_usd"] is None and recs["T1"]["unpriced"] == [PROXY]
    assert recs["T1"]["tokens"]["out"] > 0 and recs["T1"]["rework_cost"] == 0.0
    usd, miss = metrics.agents_spend(sl)
    assert usd == 0.0 and miss == [PROXY]
    co = metrics.coordinator_record(sl)
    assert co["cost_usd"] == 0.0 and co["unpriced"] == [PROXY] and co["cost_by_model"] == {PROXY: None}


def test_a_set_price_fixes_metrics_budget_and_report_alike(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path)
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] == "unenforceable" and j["unpriced"] == [PROXY] and j["projected_usd"] is None
    line = run(BUDGET, "--plan", p, "--dir", sl, cwd=tmp_path).out
    assert f"Budget-usd cap cannot be enforced: no price for {PROXY}" in line
    assert line.count("PRICE NEEDED") == 1 and f"model={PROXY} provider=anthropic" in line
    full = run(REPORT, "--plan", p, "--dir", sl, "--full", cwd=tmp_path).out
    assert f"n/a (no price: {PROXY})" in full and "PRICE NEEDED" in full
    assert "coordinator n/a" in full and "coordinator $0.00" not in full and "total $0.00" not in full and "agents $0.00" not in full
    prices.remember(PROXY, 1.0, 2.0, "test")  # what the PRICE NEEDED command does
    recs = {r["task"]: r for r in metrics.task_records(sl)}
    assert recs["T1"]["cost_usd"] > 0 and recs["T1"]["unpriced"] == []
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] == "ok" and j["unpriced"] == [] and j["cost_usd"] > 0
    c = json.loads(run(REPORT, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert c["cost_split"]["unpriced"] == [] and c["cost_split"]["agents_usd"] > 0 and c["price_needed"] == []


def test_priced_part_does_not_hide_the_unpriced_part(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5")
    assert metrics.task_records(sl)[0]["cost_usd"] > 0
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] != "unenforceable" and j["unpriced"] == []


def test_budget_over_cap_still_says_over_when_the_priced_part_exceeds_it(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, cap="0.000001")
    prices.remember(PROXY, 1.0, 2.0, "test")
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] == "over"


def test_history_leaves_unpriced_rows_out_of_the_mean():
    rows = [{"cost_usd": None, "duration_s": 1}, {"cost_usd": 0.5, "duration_s": 1}, {"cost_usd": 1.5, "duration_s": 1}]
    assert history._stat(rows)["mean_cost"] == 1.0
    assert history._stat(rows[:1])["mean_cost"] is None


def test_report_rows_and_mix_show_n_a(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path)
    c = report.collect(p, sl)
    assert c["cost_split"]["agents_usd"] is None and c["headline"]["cost_usd_agents"]["actual"] is None
    assert c["model_mix"][PROXY]["cost_usd"] is None and c["coordinator_cost_by_model"] == {PROXY: None}
    text = report.render(c)
    assert f"{PROXY} 2 tasks n/a (no price: {PROXY})" in text and f"coordinator {PROXY} n/a" in text
    assert report.summary(c, "x").count(f"no price: {PROXY}") >= 1


def host_rows(tmp_path, *items):
    (tmp_path / "metrics.jsonl").write_text("\n".join(json.dumps({"ev": "host_usage", **i}) for i in items) + "\n", encoding="utf-8")
    return tmp_path


def test_cost_headline_all_unpriced_and_partial(tmp_path, claude_prices):
    run_dir = host_rows(tmp_path, {"agent_id": "a", "agent_type": "x", "model": PROXY, "input": 5, "output": 5, "host": "claude-code"})
    head = cost.line(run_dir).splitlines()[0]
    assert head == f"superlite cost (host, claude-code): n/a (no price: {GAP}, {PROXY})" and "$0.0000" not in head
    run_dir = host_rows(tmp_path, {"agent_id": "a", "model": PROXY, "input": 5, "output": 5, "host": "claude-code"},
                        {"agent_id": "b", "model": "claude-sonnet-5-5", "input": 1_000_000, "host": "claude-code", "generation_id": "g2"})
    s = cost.summary(run_dir)
    assert s["usd"] == pytest.approx(2.0) and s["unpriced_models"] == [GAP, PROXY]
    assert cost.line(run_dir).splitlines()[0].endswith(f"partial: $2.0000 priced; unpriced: {GAP}, {PROXY}")


def test_host_row_naming_no_model_is_unpriced_even_when_the_mid_size_model_has_a_price(tmp_path, claude_prices):
    """F-A-1: a usage row naming no model is never priced at the run's mid model (a guess): it stays unpriced as
    `unknown` with a PRICE NEEDED line, so the user decides."""
    run_dir = host_rows(tmp_path, {"agent_id": "a", "input": 1_000_000, "host": "claude-code"})
    s = cost.summary(run_dir)
    assert s["usd"] is None and s["unpriced_models"] == [GAP, "unknown"]
    assert s["agents"][0]["source"] != "host+rates (assumed mid-size sonnet)" and "assumed" not in s["agents"][0]["source"]
    assert any(x.startswith("PRICE NEEDED: model=unknown provider=anthropic") for x in s["price_needed"])
    assert cost.line(run_dir).splitlines()[0] == f"superlite cost (host, claude-code): n/a (no price: {GAP}, unknown)"


def test_host_row_naming_no_model_and_nothing_to_price_it_is_unpriced_and_reported(tmp_path):
    s = cost.summary(host_rows(tmp_path, {"agent_id": "a", "input": 1_000_000, "host": "claude-code"}))
    assert s["usd"] is None and s["unpriced_models"] == [GAP, "unknown"]
    assert any(x.startswith("PRICE NEEDED: model=unknown provider=anthropic") for x in s["price_needed"])
    assert cost.line(tmp_path).splitlines()[0] == f"superlite cost (host, claude-code): n/a (no price: {GAP}, unknown)"


def _snapshot(tmp_path, slots, types):
    run = tmp_path / "snaprun"
    run.mkdir()
    (run / "agent-roles.resolved.json").write_text(json.dumps({"slots": slots, "types": types}), encoding="utf-8")
    return run


def test_type_family_prices_a_size_slot_by_its_model_id_not_the_agent_name(tmp_path):
    """F-A-1: `fix.tier1 model=large` (resolved to an opus id) is opus, not the sonnet of `fixer-sonnet`; a size with no
    resolved id stays unpriced (None) instead of the agent name's family; another provider's id is kept as is."""
    types = {"superlite:fixer-sonnet": "fix.tier1"}
    run = _snapshot(tmp_path, {"fix.tier1": {"model": "large", "model_id": "claude-opus-4-8"}}, types)
    assert metrics.type_family("superlite:fixer-sonnet", run) == "opus"
    run2 = tmp_path / "r2"
    run2.mkdir()
    (run2 / "agent-roles.resolved.json").write_text(json.dumps(
        {"slots": {"fix.tier1": {"model": "large"}}, "types": types}), encoding="utf-8")
    assert metrics.type_family("superlite:fixer-sonnet", run2) is None
    run3 = tmp_path / "r3"
    run3.mkdir()
    (run3 / "agent-roles.resolved.json").write_text(json.dumps(
        {"slots": {"fix.tier1": {"model": "large", "model_id": PROXY}}, "types": types}), encoding="utf-8")
    assert metrics.type_family("superlite:fixer-sonnet", run3) == PROXY
    assert metrics.type_family("superlite:fixer-sonnet", tmp_path / "none") == "sonnet"  # no run model: the name


def test_all_unpriced_coordinator_line_prints_n_a_not_zero_dollars(tmp_path, claude_prices, capsys):
    _, sl = proxy_run(tmp_path)
    assert metrics.main(["--dir", str(sl)]) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("coordinator"))
    assert f"n/a (no price: {PROXY})" in line and "$0.000" not in line


def test_recheck_findings_come_from_the_cache_without_network(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "agents.json").write_text(json.dumps(
        {"provider": {"name": "openai"}, "agents": {"review": {"model": "gpt-6.2-sol"}}}))
    import providers
    import recheck

    def no_network(*a, **k):
        raise AssertionError("the report fetched a model list")
    monkeypatch.setattr(recheck, "_fetch", no_network)
    checks = tmp_path / "home" / "model-checks.json"
    assert report.recheck_lines() == [f"RECHECK: openai could not check models (no cached model list), last confirmed never"]
    assert not checks.exists()  # the report recorded nothing
    checks.parent.mkdir(parents=True, exist_ok=True)
    key = recheck.cache_key("openai", providers.load("openai"))
    checks.write_text(json.dumps({key: {
        "confirmed": "2000-01-01", "models": ["gpt-other"], "error": None}}))
    before = checks.read_text()
    lines = report.recheck_lines()  # a non-Claude provider's default ids are rechecked too (F-A-2)
    assert "RECHECK: openai no longer lists gpt-6.2-sol (review)" in lines and len(lines) > 1
    assert checks.read_text() == before
    ids = ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra"]
    checks.write_text(json.dumps({key: {"confirmed": "2000-01-01", "models": ids, "error": None}}))
    assert report.recheck_lines() == []


def test_budget_line_prints_n_a_not_zero_dollars_when_unpriced(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path)
    out = run(BUDGET, "--plan", p, "--dir", sl, cwd=tmp_path).out
    first = out.splitlines()[0]
    assert "n/a" in first and "$0.00" not in first and "% of cap" not in first


def test_p94_p95_explicit_cache_write_zero_and_1h_are_kept():
    """P94/P95: an explicit cache_write=0 stays 0 (no input x 1.25); a stored cache_write_1h is not replaced by input x 2."""
    t = metrics._tuple({"input": 10, "output": 20, "cache_write": 0, "cache_write_1h": 7}, 1.0, {})
    assert t[2] == 0.0 and t[3] == 7.0
    t = metrics._tuple({"input": 10, "output": 20}, 1.0, {})
    assert t[2] == 12.5 and t[3] == 20.0  # absent: derived from input


def test_p95_live_card_carries_cache_write_1h(monkeypatch):
    monkeypatch.setattr(prices, "price_for", lambda name, *a, **k: {"input": 3, "output": 15, "cache_write": 3.75, "cache_write_1h": 5} if name == "sonnet" else None)
    assert metrics._live_cfg()["models"]["sonnet"]["cache_write_1h"] == 5


def test_p96_cost_rows_use_the_snapshot_not_the_agent_name(tmp_path, monkeypatch):
    """P96: a type whose snapshot slot has a size but no model id is unpriced, not the agent name's family."""
    monkeypatch.chdir(tmp_path)
    run = _snapshot(tmp_path, {"fix.tier1": {"model": "large"}}, {"fixer-sonnet": "fix.tier1"})
    (run / "metrics.jsonl").write_text(json.dumps(
        {"ev": "launch", "t": 1, "agent_id": "a", "type": "fixer-sonnet", "model": "", "desc": "x"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(metrics, "load_prices", lambda *a, **k: {"sonnet": (1, 1, 1, 1, 1)})
    monkeypatch.setattr(metrics, "agent_records", lambda d: [{"agent": "a", "type": "fixer-sonnet", "model": "", "segments": [
        {"model": "", "tok": {**metrics._empty(), "input": 100}}]}])
    assert cost._rows_from_metrics(run)[0]["usd"] is None


def test_p97_reconcile_unpriced_prints_comparison_unavailable(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(metrics, "reconcile", lambda *a, **k: {"diff_usd": None, "unpriced": ["deepseek/foo-1"], "diff_pct": None})
    assert metrics.main(["--dir", str(tmp_path), "--reconcile", str(tmp_path / "log")]) == 0
    out, err = capsys.readouterr()
    assert "comparison unavailable (unpriced: deepseek/foo-1)" in err  # P112: the diagnostic is stderr's
    assert json.loads(out)["unpriced"] == ["deepseek/foo-1"]  # stdout is one JSON document


def test_p97_reconcile_with_unpriced_and_a_stream_total_does_not_crash(tmp_path):
    (tmp_path / "metrics.jsonl").write_text("", encoding="utf-8")
    log = tmp_path / "s.jsonl"
    log.write_text(json.dumps({"total_cost_usd": 1.5}) + "\n", encoding="utf-8")
    monkey = metrics.agents_spend
    metrics.agents_spend = lambda *a, **k: (0.0, ["deepseek/foo-1"])
    try:
        r = metrics.reconcile(tmp_path, log, {})
    finally:
        metrics.agents_spend = monkey
    assert r["diff_usd"] is None and r["diff_pct"] is None


def test_unpriced_rework_is_n_a_not_zero_dollars(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path)
    c = report.collect(p, sl)
    c["cost_split"].update(rework_usd=None, unpriced=[PROXY])
    text = report.render(c)
    assert f"rework n/a (no price: {PROXY})" in text and "rework $0.00" not in text


def test_collect_unpriced_fixer_rework_is_n_a_end_to_end(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5")
    tf = tmp_path / "f1.jsonl"
    transcript(tf, [("Fix T1 slug", [("Bash", "")], "Status: DONE. fixed")], model=PROXY)
    rows = [{"ev": "launch", "t": 1_700_000_200_000, "agent_id": "f1", "type": "fixer", "model": PROXY, "desc": "fix T1 slug"},
            {"ev": "stop", "t": 1_700_000_260_000, "agent_id": "f1", "type": "fixer", "transcript": str(tf), "last": "Status: DONE"}]
    with (sl / "metrics.jsonl").open("a", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    recs = {r["task"]: r for r in metrics.task_records(sl)}
    assert recs["T1"]["rework_dispatches"] == 1 and recs["T1"]["rework_cost"] is None
    c = report.collect(p, sl)
    assert c["cost_split"]["rework_usd"] is None
    text = report.render(c)
    assert f"rework n/a (no price: {PROXY})" in text and "rework $0.00" not in text


def test_p115_a_run_is_priced_with_its_own_snapshot_provider(tmp_path, monkeypatch):
    """P115: the provider and base_url a run recorded in its snapshot decide its price lookup, not the cwd's settings."""
    import rates
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    run = tmp_path / "snaprun"
    run.mkdir()
    (run / "agent-roles.resolved.json").write_text(json.dumps(
        {"slots": {}, "types": {}, "provider": {"name": "openai", "base_url": "https://old.example/v1"}}), encoding="utf-8")
    name, profile, burl = rates.provider_ctx("claude-code", run)
    assert (name, burl) == ("openai", "https://old.example/v1") and profile is not None
    seen = []
    monkeypatch.setattr(prices, "price_for", lambda m, prof=None, url=None: seen.append((prof and prof.get("name"), url)))
    assert rates.price_of({}, "gpt-x", "claude-code", run) is None
    assert seen == [("openai", "https://old.example/v1")]
    assert metrics.provider_ctx("claude-code", tmp_path / "none")[0] != "openai"  # no snapshot: the current provider


def test_p115_snapshot_records_the_provider(tmp_path, monkeypatch):
    import roles
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "agents.json").write_text('{"provider": {"name": "google"}}')
    doc = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))
    assert doc["provider"]["name"] == "google" and "base_url" in doc["provider"]


def test_trend_rework_share_of_an_unpriced_run_is_n_a_not_zero():
    tk = {"in": 10, "out": 5, "cache_read": 0, "cache_write": 0}
    unpriced = {"run": "20260101-000000", "task": "T1", "first_time_pass": True, "findings": 0, "tokens": tk,
                "cost_usd": None, "rework_cost": None, "rework_s": 30.0}
    priced = {"run": "20260102-000000", "task": "T1", "first_time_pass": True, "findings": 0, "tokens": tk,
              "cost_usd": 1.0, "rework_cost": 1.0}
    partial = dict(priced, task="T2", run=unpriced["run"])  # a priced task beside the unpriced rework: old code said 0%
    line = report.trend_line([unpriced, partial, priced])
    assert "rework+fixer cost n/a (no price) -> 50%" in line
    assert "rework+fixer cost n/a (no price)" in report.trend_line([dict(priced, fixer_cost=None)])  # a None fixer cost is unknown


def test_p122_priced_message_survives_an_unpriced_sibling_of_the_same_family(tmp_path):
    prices.remember("claude-sonnet-5-5", 1.0, 2.0, "test")
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5", cap="0.000001")
    main = tmp_path / "main.jsonl"
    other = tmp_path / "other.jsonl"
    transcript(other, [("go", [("Bash", "")], "done")], model="claude-sonnet-9-9")
    lines = [json.loads(x) for x in other.read_text(encoding="utf-8").splitlines()]
    for e in lines:
        if e.get("message", {}).get("id"):
            e["message"]["id"] = "z" + e["message"]["id"]
    with main.open("a", encoding="utf-8") as f:
        f.write("".join(json.dumps(e) + "\n" for e in lines))
    rec = metrics.coordinator_record(sl)
    assert rec["unpriced"] == ["sonnet"]
    assert rec["cost_usd"] > 0
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] == "over"


def add_host_rows(sl, *items):
    with (sl / "metrics.jsonl").open("a", encoding="utf-8") as f:
        f.write("\n".join(json.dumps({"ev": "host_usage", "host": "claude-code", "model": PROXY, **i}) for i in items) + "\n")


def test_p135_host_usd_over_the_cap_is_over_though_the_model_has_no_price(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, cap="1")
    add_host_rows(sl, {"agent_id": "", "generation_id": "g1", "usd": 2.5})  # a session total
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["state"] == "over" and j["cost_usd"] == pytest.approx(2.5) and j["unpriced"] == []
    assert "OVER CAP" in run(BUDGET, "--plan", p, "--dir", sl, cwd=tmp_path).out
    c = report.collect(p, sl)  # the session row covers every agent: nothing is estimated, nothing is unpriced
    assert c["cost_split"]["total_usd"] == pytest.approx(2.5) and c["cost_split"]["unpriced"] == [] and c["price_needed"] == []
    assert c["headline"]["cost_usd_agents"]["actual"] is None and c["cost_split"]["coordinator_usd"] is None  # agents ran: split unknown


def test_p135_agent_rows_cover_their_agents_and_the_rest_is_estimated(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, cap="1")
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4}, {"agent_id": "b1", "generation_id": "g2", "usd": 0.3})
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)  # only the coordinator is left, unpriced
    assert j["agents_usd"] == pytest.approx(0.7) and j["unpriced"] == [PROXY] and j["state"] == "unenforceable"
    add_host_rows(sl, {"agent_id": "b1", "generation_id": "g3", "usd": 0.9})  # an unpriced coordinator's floor still counts
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["cost_usd"] == pytest.approx(1.6) and j["state"] == "over"
    c = report.collect(p, sl)
    assert c["cost_split"]["unpriced"] == [PROXY] and c["cost_split"]["agents_usd"] == pytest.approx(1.6)
    assert c["headline"]["cost_usd_agents"]["actual"] == pytest.approx(1.6) and c["cost_split"]["coordinator_usd"] is None
    assert c["cost_split"]["total_usd"] == pytest.approx(1.6)


def test_p135_mixed_estimates_only_the_agents_the_host_did_not_report(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5", cap="100")
    est = metrics.task_records(sl)[1]["cost_usd"]  # b1's transcript estimate
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 7.0, "model": "claude-sonnet-5-5"})
    hs = budget.host_spend(sl)
    co = metrics.coordinator_record(sl)["cost_usd"]
    assert hs["agents"] == pytest.approx(7.0 + est) and hs["total"] == pytest.approx(7.0 + est + co) and not hs["session"]
    assert report.collect(p, sl)["cost_split"]["total_usd"] == pytest.approx(7.0 + est + co)
    assert budget.host_spend(tmp_path / "none") is None
    add_host_rows(sl, {"agent_id": "", "generation_id": "g9", "usd": 3.0, "model": "claude-sonnet-5-5"})  # a session total: no double count
    assert budget.host_spend(sl)["total"] == pytest.approx(7.0)


def test_session_total_with_agents_but_no_agent_rows_has_no_split(tmp_path, claude_prices):
    """The host gave only a session total though agents ran: agents and coordinator are n/a, the total is kept."""
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5", cap="100")
    add_host_rows(sl, {"agent_id": "", "usd": 2.5})
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["cost_usd"] == pytest.approx(2.5) and j["agents_usd"] is None and j["coordinator_usd"] is None
    out = run(BUDGET, "--plan", p, "--dir", sl, cwd=tmp_path).out
    assert "agents n/a: split unknown" in out and "total $2.50" in out and "agents $0.00" not in out
    c = report.collect(p, sl)["cost_split"]
    assert c["total_usd"] == pytest.approx(2.5) and c["agents_usd"] is None and c["coordinator_usd"] is None
    assert "agents n/a" in report.render(report.collect(p, sl)) and "total $2.50" in report.render(report.collect(p, sl))
    (tmp_path / "solo").mkdir()
    (tmp_path / "solo" / "metrics.jsonl").write_text(json.dumps({"ev": "host_usage", "host": "claude", "usd": 1.0}) + "\n", encoding="utf-8")
    solo = budget.host_spend(tmp_path / "solo")  # no agents at all: the session is the coordinator
    assert solo["coordinator"] == pytest.approx(1.0) and solo["agents"] == pytest.approx(0.0)


def test_host_agent_dollars_and_rework_add_up_to_the_total(tmp_path, claude_prices):
    """F2: the estimate of an agent holds its rework; the split shows it once, so the parts sum to the total."""
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5", cap="100")
    tf = tmp_path / "f1.jsonl"
    transcript(tf, [("Fix F-T1-1 rework", [("Bash", "")], "Status: DONE. fixed")], model="claude-sonnet-5-5")
    with (sl / "metrics.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ev": "launch", "t": 1_700_000_100_000, "agent_id": "f1", "type": "fixer", "model": "claude-sonnet-5-5",
                            "desc": "Fix T1 F-T1-1 rework"}) + "\n"
                + json.dumps({"ev": "stop", "t": 1_700_000_150_000, "agent_id": "f1", "type": "fixer", "transcript": str(tf),
                              "last": "Status: DONE"}) + "\n")
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 7.0, "model": "claude-sonnet-5-5"})
    c = report.collect(p, sl)["cost_split"]
    assert c["rework_usd"] is not None
    parts = c["agents_usd"] + c["rework_usd"] + (c["coordinator_usd"] or 0.0)
    assert parts == pytest.approx(c["total_usd"])
    assert c["rework_usd"] > 0
    assert report.collect(p, sl)["headline"]["cost_usd_agents"]["actual"] == pytest.approx(c["agents_usd"] + c["rework_usd"])


def test_repeated_running_totals_count_once(tmp_path, claude_prices):
    """F4: every Stop appends the running total_cost_usd; the session is the largest, not the sum."""
    p, sl = proxy_run(tmp_path, cap="100")
    add_host_rows(sl, {"agent_id": "", "usd": 1.0}, {"agent_id": "", "usd": 2.0}, {"agent_id": "", "usd": 3.5})
    assert budget.host_spend(sl)["total"] == pytest.approx(3.5)
    assert report.collect(p, sl)["cost_split"]["total_usd"] == pytest.approx(3.5)
    assert cost.summary(sl)["usd"] == pytest.approx(3.5)
    add_host_rows(sl, {"agent_id": "", "usd": 2.0})  # a late, smaller repeat does not lower it
    assert budget.host_spend(sl)["total"] == pytest.approx(3.5)
    add_host_rows(sl, {"agent_id": "a1", "usd": 1.0})  # agent rows are parts of the session total, never added to it
    assert budget.host_spend(sl)["total"] == pytest.approx(3.5) and cost.summary(sl)["usd"] == pytest.approx(3.5)


def bare_run(tmp_path, *items, cap="100"):
    """A plan and a run folder holding only host rows: no launch or stop, so no transcript estimates."""
    p = mech_plan(tmp_path, 2)
    p.write_text(p.read_text(encoding="utf-8").replace("**Goal:** x.", "**Goal:** x.\n**Budget-usd:** " + cap), encoding="utf-8")
    sl = tmp_path / ".superlite"
    sl.mkdir(exist_ok=True)
    (sl / "metrics.jsonl").write_text("", encoding="utf-8")
    add_host_rows(sl, *items)
    return p, sl


def test_token_only_agent_row_is_priced_from_its_tokens_beside_a_usd_row(tmp_path, claude_prices):
    """P138: one agent reports dollars, another only tokens: the second is priced by its model, not dropped."""
    tok = {"agent_id": "b1", "generation_id": "g2", "model": "claude-sonnet-5-5", "input": 1_000_000, "output": 100_000}
    p, sl = bare_run(tmp_path, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4}, tok)
    row_usd = cost._row_usd({**tok, "host": "claude-code"}, metrics.load_prices(), sl)[0]
    assert row_usd and row_usd > 0
    hs = budget.host_spend(sl)
    assert hs["total"] == pytest.approx(0.4 + row_usd) and hs["unpriced"] == [GAP] and not hs["agents_unpriced"]
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["cost_usd"] == pytest.approx(0.4 + row_usd) and j["state"] == "unenforceable"  # the coordinator share is unknown
    assert report.collect(p, sl)["cost_split"]["total_usd"] == pytest.approx(0.4 + row_usd)


def test_unpriced_token_only_agent_row_makes_the_spend_a_floor(tmp_path, claude_prices):
    p, sl = bare_run(tmp_path, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4},
                     {"agent_id": "b1", "generation_id": "g2", "model": PROXY, "input": 1000, "output": 100}, cap="1")
    j = json.loads(run(BUDGET, "--plan", p, "--dir", sl, "--json", cwd=tmp_path).out)
    assert j["unpriced"] == [GAP, PROXY] and j["state"] == "unenforceable" and j["cost_usd"] == pytest.approx(0.4)
    assert any("PRICE NEEDED" in x for x in j["price_needed"]) and any("COORDINATOR USAGE UNKNOWN" in x for x in j["price_needed"])
    c = report.collect(p, sl)
    assert c["cost_split"]["unpriced"] == [GAP, PROXY] and c["cost_split"]["agents_usd"] is None and c["price_needed"]
    prices.remember(PROXY, 1.0, 2.0, "user")  # one `prices set` prices it
    assert budget.host_spend(sl)["unpriced"] == [GAP] and budget.host_spend(sl)["total"] > 0.4


def test_token_only_agent_row_replaces_its_transcript_estimate(tmp_path, claude_prices):
    """P138: the agent's host tokens and its transcript are the same usage: counted once."""
    p, sl = proxy_run(tmp_path, model="claude-sonnet-5-5", cap="100")
    tok = {"agent_id": "b1", "generation_id": "g2", "model": "claude-sonnet-5-5", "input": 2_000_000}
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4}, tok)
    row_usd = cost._row_usd({**tok, "host": "claude-code"}, metrics.load_prices(), sl)[0]
    co = metrics.coordinator_record(sl)["cost_usd"]
    assert budget.host_spend(sl)["total"] == pytest.approx(0.4 + row_usd + co)
    add_host_rows(sl, {"agent_id": "", "generation_id": "g9", "usd": 50.0})  # a session total covers token-only rows too
    assert budget.host_spend(sl)["total"] == pytest.approx(50.0)


def test_cumulative_claude_totals_keep_the_latest_not_the_sum(tmp_path):
    """P139: $1 then $2 is $2; with a conversation id too."""
    p, sl = bare_run(tmp_path, {"agent_id": "", "usd": 1.0}, {"agent_id": "", "usd": 2.0})
    assert budget.host_spend(sl)["total"] == pytest.approx(2.0)
    (tmp_path / "c").mkdir()
    p, sl = bare_run(tmp_path / "c", {"agent_id": "", "conversation_id": "s1", "usd": 1.0},
                     {"agent_id": "", "conversation_id": "s1", "usd": 2.0})
    assert budget.host_spend(sl)["total"] == pytest.approx(2.0)


def test_p150_exact_claude_id_keeps_its_own_remembered_price(tmp_path, claude_prices):
    """P150: a slot's exact Claude id with a price of its own is priced by it, not by its family's card; with none the
    family's card prices it; the breakdown still names the family."""
    import prices as price_store
    types = {"superlite:fixer-sonnet": "fix.tier1"}
    run = _snapshot(tmp_path, {"fix.tier1": {"model": "large", "model_id": "claude-opus-4-8"}}, types)
    assert metrics.type_family("superlite:fixer-sonnet", run) == "opus"
    assert metrics.type_family("superlite:fixer-sonnet", run, exact=True) == "claude-opus-4-8"
    seg, agent = {"model": ""}, {"model": "", "type": "superlite:fixer-sonnet"}
    assert metrics.model_of(seg, agent, run) == "claude-opus-4-8"
    fam = metrics.price_of(metrics.load_prices(), "opus", sl_dir=run)
    assert metrics.price_of(metrics.load_prices(), "claude-opus-4-8", sl_dir=run) == fam
    price_store.remember("claude-opus-4-8", input=1.0, output=2.0, source="user")
    own = metrics.price_of(metrics.load_prices(), metrics.model_of(seg, agent, run), sl_dir=run)
    assert own is not None and own != fam and own[0] == pytest.approx(1.0 / 1e6)
    assert metrics.key_of("claude-opus-4-8") == "opus"
