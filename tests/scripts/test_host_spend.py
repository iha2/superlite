"""One accounting of host_usage rows (host_spend.compute): the live cost line, the budget and the report always agree."""
from __future__ import annotations

import sys

import pytest

from test_plan_tools import SCRIPTS
from test_unpriced_flow import GAP, PROXY, add_host_rows, bare_run, proxy_run  # noqa: F401  (helpers)

sys.path.insert(0, str(SCRIPTS))
import budget  # noqa: E402
import cost  # noqa: E402
import host_spend  # noqa: E402
import metrics  # noqa: E402
import report  # noqa: E402

SONNET = "claude-sonnet-5-5"
TOK = {"model": SONNET, "input": 1_000_000, "output": 100_000}


def three(tmp_path, *items):
    """(cost.summary, budget.compute, report cost_split) over one run folder holding only host rows."""
    p, sl = bare_run(tmp_path, *items)
    return cost.summary(sl), budget.compute(p, sl), report.collect(p, sl)["cost_split"], sl


def priced(row):
    return host_spend.row_usd({**row, "host": "claude-code"}, metrics.load_prices(), None)[0]


def agree(tmp_path, expect_total, unpriced=()):
    """Run all three over the same fixture: the same dollars and the same unpriced models."""
    c, b, r, sl = three(tmp_path, *agree.items)
    assert c["usd"] == pytest.approx(expect_total, abs=1e-3)
    assert b["cost_usd"] == pytest.approx(expect_total, abs=1e-3)
    assert r["total_usd"] == pytest.approx(expect_total, abs=1e-3)
    assert sorted(c.get("unpriced_models") or []) == sorted(b["unpriced"]) == sorted(r["unpriced"]) == sorted(unpriced)
    assert host_spend.compute(sl)["total"] == pytest.approx(expect_total, abs=1e-3)


def check(tmp_path, items, expect_total, unpriced=()):
    agree.items = items
    agree(tmp_path, expect_total, unpriced)


def test_session_only(tmp_path, claude_prices):
    check(tmp_path, [{"session_id": "s1", "usd": 1.0}, {"session_id": "s1", "usd": 2.5}], 2.5)


def test_session_and_agent_usd_rows(tmp_path, claude_prices):
    check(tmp_path, [{"session_id": "s1", "usd": 3.0}, {"agent_id": "a1", "session_id": "s1", "generation_id": "g1", "usd": 1.0},
                     {"agent_id": "b1", "session_id": "s1", "generation_id": "g2", "usd": 0.5}], 3.0)


def test_agent_usd_and_token_only_rows_priced_and_unpriced(tmp_path, claude_prices):
    tok = {"agent_id": "b1", "generation_id": "g2", **TOK}
    items = [{"agent_id": "a1", "generation_id": "g1", "usd": 0.4}, tok,
             {"agent_id": "c1", "generation_id": "g3", "model": PROXY, "input": 1000, "output": 100}]
    check(tmp_path, items, 0.4 + priced(tok), unpriced=[GAP, PROXY])


def test_two_sessions_add_up(tmp_path, claude_prices):
    """F2: total_cost_usd restarts at 0 in a resumed session: the earlier session's dollars are not lost."""
    items = [{"session_id": "s1", "usd": 1.0}, {"session_id": "s1", "usd": 4.0}, {"session_id": "s2", "usd": 0.5},
             {"session_id": "s2", "usd": 1.5}, {"session_id": "s1", "usd": 3.0}]
    check(tmp_path, items, 4.0 + 1.5)


def test_two_sessions_each_cover_their_own_agents(tmp_path, claude_prices):
    items = [{"session_id": "s1", "usd": 2.0}, {"agent_id": "a1", "session_id": "s1", "generation_id": "g1", "usd": 5.0},
             {"session_id": "s2", "usd": 1.0}, {"agent_id": "b1", "session_id": "s2", "generation_id": "g2", "usd": 0.5}]
    check(tmp_path, items, 5.0 + 1.0)  # s1: its agent rows exceed the session row; s2: the session row covers its agent


def test_session_total_covers_token_only_agent_rows(tmp_path, claude_prices):
    """F1: rate-priced token-only agent rows are not added on top of a session total."""
    items = [{"session_id": "s1", "usd": 2.0}, {"agent_id": "b1", "session_id": "s1", "generation_id": "g2", **TOK},
             {"agent_id": "c1", "session_id": "s1", "generation_id": "g3", "model": PROXY, "input": 5, "output": 5}]
    check(tmp_path, items, 2.0)  # nor are the covered unpriced ones reported, nor does an estimate at rates raise it


def test_agent_with_a_priced_and_an_unpriced_row_lists_the_unpriced(tmp_path, claude_prices):
    """F3: one agent, one priced token-only row and one unpriced: the total is a floor, never silently complete."""
    a = {"agent_id": "b1", "generation_id": "g1", **TOK}
    b = {"agent_id": "b1", "generation_id": "g2", "model": PROXY, "input": 10, "output": 10}
    check(tmp_path, [a, b], priced(a), unpriced=[GAP, PROXY])


def test_token_only_agent_rows_are_priced_not_estimated_when_no_row_has_dollars(tmp_path, claude_prices):
    """F4: no dollar-carrying host row at all: the token-only agent row is priced, in place of that agent's transcript."""
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    tok = {"agent_id": "b1", "generation_id": "g2", "model": SONNET, "input": 2_000_000}
    add_host_rows(sl, tok)
    hs = budget.host_spend(sl)
    est_a1 = [r for r in metrics.task_records(sl) if r["task"] == "T1"][0]["cost_usd"]
    co = metrics.coordinator_record(sl)["cost_usd"]
    assert hs["total"] == pytest.approx(priced(tok) + est_a1 + co) and hs["agents"] == pytest.approx(priced(tok) + est_a1)
    assert report.collect(p, sl)["cost_split"]["total_usd"] == pytest.approx(hs["total"])
    assert budget.compute(p, sl)["cost_usd"] == pytest.approx(hs["total"], abs=1e-3)


def test_unpriced_row_is_listed_even_when_the_transcript_could_estimate_the_agent(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"agent_id": "b1", "generation_id": "g2", "model": PROXY, "input": 10, "output": 10})
    assert PROXY in budget.host_spend(sl)["unpriced"]
    assert PROXY in budget.compute(p, sl)["unpriced"] and PROXY in report.collect(p, sl)["cost_split"]["unpriced"]


def test_agent_rows_of_an_unknown_session_count_on_their_own(tmp_path, claude_prices):
    items = [{"session_id": "s1", "usd": 2.0}, {"agent_id": "z1", "session_id": "other", "generation_id": "g1", "usd": 0.7}]
    check(tmp_path, items, 2.7, unpriced=["coordinator (claude-code session)"])  # the other session has no total of its own


def test_no_host_rows_keeps_the_legacy_path(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    assert host_spend.compute(sl) is None and budget.host_spend(sl) is None and cost.summary(sl) is None
    b = budget.compute(p, sl)
    a_usd, _ = metrics.agents_spend(sl)
    assert b["cost_usd"] == pytest.approx(a_usd + metrics.coordinator_record(sl)["cost_usd"], abs=1e-3)
    assert report.collect(p, sl)["cost_split"]["total_usd"] == pytest.approx(b["cost_usd"], abs=1e-3)


def test_session_split_is_unknown_without_agent_rows_when_agents_ran(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"session_id": "s1", "usd": 2.0})
    hs = host_spend.compute(sl)
    assert hs["total"] == pytest.approx(2.0) and hs["agents"] is None and hs["coordinator"] is None


def test_session_of_agent_rows_without_total_or_transcript_has_an_unknown_coordinator(tmp_path, claude_prices):
    """C25: agent rows only, nothing covers the coordinator: it is listed as unknown, never counted as $0."""
    items = [{"agent_id": "a1", "generation_id": "g1", "usd": 0.4}, {"agent_id": "b1", "generation_id": "g2", "usd": 0.3}]
    check(tmp_path, items, 0.7, unpriced=[GAP])
    (tmp_path / "x").mkdir()
    p, sl = bare_run(tmp_path / "x", *items)
    hs = host_spend.compute(sl)
    assert hs["gaps"] == [GAP] and hs["coordinator_priced"] is False and not hs["agents_unpriced"]
    j = budget.compute(p, sl)
    assert j["state"] == "unenforceable" and any("COORDINATOR USAGE UNKNOWN" in x for x in j["price_needed"])
    assert report.collect(p, sl)["cost_split"]["coordinator_usd"] is None


def test_unknown_coordinator_over_the_cap_is_still_over(tmp_path, claude_prices):
    p, sl = bare_run(tmp_path, {"agent_id": "a1", "generation_id": "g1", "usd": 2.0}, cap="1")
    assert budget.compute(p, sl)["state"] == "over"


def test_session_total_or_session_row_or_transcript_covers_the_coordinator(tmp_path, claude_prices):
    agent = {"agent_id": "a1", "generation_id": "g1", "usd": 0.4}
    assert host_spend.compute(bare_run(tmp_path, agent, {"session_id": "s", "usd": 1.0})[1])["gaps"] == []
    (tmp_path / "t").mkdir()
    tokens = {"model": SONNET, "input": 1000, "output": 100, "generation_id": "gs"}  # a session-level token row stands for it
    assert host_spend.compute(bare_run(tmp_path / "t", agent, tokens)[1])["gaps"] == []
    (tmp_path / "u").mkdir()
    p, sl = proxy_run(tmp_path / "u", model=SONNET, cap="100")  # a coordinator transcript
    add_host_rows(sl, agent)
    hs = host_spend.compute(sl)
    assert hs["gaps"] == [] and hs["total"] > 0.4 and hs["unpriced"] == []


def test_agent_with_a_dollar_generation_and_an_unpriced_token_generation_keeps_the_unknown(tmp_path, claude_prices):
    """P141: the agent has dollars for one generation and unpriced tokens for another: the unpriced model stays listed,
    whether or not a transcript could stand in for the agent, so the budget is never enforceable on a hidden gap."""
    usd = {"agent_id": "b1", "generation_id": "g1", "usd": 0.3}
    unp = {"agent_id": "b1", "generation_id": "g2", "model": PROXY, "input": 10, "output": 10}
    check(tmp_path, [usd, unp], 0.3, unpriced=[GAP, PROXY])  # no transcript, no agent segments
    (tmp_path / "t").mkdir()
    p, sl = proxy_run(tmp_path / "t", model=SONNET, cap="100")  # b1 has a transcript: the fallback is skipped, not hiding it
    add_host_rows(sl, usd, unp)
    hs = host_spend.compute(sl)
    assert PROXY in hs["unpriced"] and hs["agents_unpriced"]
    assert PROXY in budget.compute(p, sl)["unpriced"] and budget.compute(p, sl)["state"] == "unenforceable"
    c = report.collect(p, sl)["cost_split"]
    assert PROXY in c["unpriced"] and c["agents_usd"] is None


def move_transcripts(sl, **sessions):
    """Put each agent's transcript at <dir>/<session>/subagents/agent-<id>.jsonl, the path Claude Code writes."""
    import json
    import shutil
    lines = []
    for ln in (sl / "metrics.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(ln)
        if e.get("ev") == "stop" and e["agent_id"] in sessions:
            dst = sl.parent / "t" / sessions[e["agent_id"]] / "subagents" / f"agent-{e['agent_id']}.jsonl"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(e["transcript"], dst)
            e["transcript"] = str(dst)
        lines.append(json.dumps(e))
    (sl / "metrics.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_headline_agrees_with_budget_and_report_for_agent_rows_with_a_coordinator_transcript(tmp_path, claude_prices):
    """F1: agent rows only plus a coordinator transcript: the headline counts the transcript estimates like budget/report."""
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4})
    c, b, r = cost.summary(sl), budget.compute(p, sl), report.collect(p, sl)["cost_split"]
    assert c["usd"] == pytest.approx(b["cost_usd"], abs=1e-3) == pytest.approx(r["total_usd"], abs=1e-3)
    assert c["usd"] > 0.4 and c["source"] == "host+est"
    assert metrics.coordinator_record(sl)["cost_usd"] > 0 and not c.get("unpriced_models")
    (tmp_path / "u").mkdir()
    p, sl = proxy_run(tmp_path / "u", cap="100")  # the same, on a model with no price: the same names are unpriced
    add_host_rows(sl, {"agent_id": "a1", "generation_id": "g1", "usd": 0.4})
    c, b, r = cost.summary(sl), budget.compute(p, sl), report.collect(p, sl)["cost_split"]
    assert c["usd"] == pytest.approx(0.4) and PROXY in c["unpriced_models"]
    assert sorted(c["unpriced_models"]) == sorted(b["unpriced"]) == sorted(r["unpriced"])
    assert any(PROXY in x for x in c["price_needed"]) and "partial" in cost.line(sl).splitlines()[0]


def test_agents_of_a_session_without_a_total_are_estimated_beside_another_sessions_total(tmp_path, claude_prices):
    """F2: a resumed run: s1 has a total, s2 has none and its agent has no host row: counted, not dropped."""
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"session_id": "s1", "usd": 2.0})
    move_transcripts(sl, a1="s1", b1="s2")
    est_b1 = [x for x in metrics.task_records(sl) if x["task"] == "T2"][0]["cost_usd"]
    hs = host_spend.compute(sl)
    assert hs["total"] == pytest.approx(2.0 + est_b1) and est_b1 > 0 and hs["source"] == "host+est"
    assert cost.summary(sl)["usd"] == pytest.approx(hs["total"], abs=1e-3)
    assert budget.compute(p, sl)["cost_usd"] == pytest.approx(hs["total"], abs=1e-3)
    (tmp_path / "u").mkdir()
    p, sl = proxy_run(tmp_path / "u", cap="100")  # no price for its model: listed, never $0
    add_host_rows(sl, {"session_id": "s1", "usd": 2.0})
    move_transcripts(sl, a1="s1", b1="s2")
    s2_gap = "coordinator (claude-code session)"  # s2 has no total: its coordinator share is unknown, never $0
    want = [s2_gap, PROXY]
    assert host_spend.compute(sl)["unpriced"] == want and budget.compute(p, sl)["unpriced"] == want
    assert report.collect(p, sl)["cost_split"]["unpriced"] == want


def test_a_transcript_naming_no_session_is_covered_by_a_lone_total_but_counted_beside_several(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"session_id": "s1", "usd": 2.0})
    assert host_spend.compute(sl)["total"] == pytest.approx(2.0)  # the one total covers them
    add_host_rows(sl, {"session_id": "s2", "usd": 1.0})
    assert host_spend.compute(sl)["total"] > 3.0  # two sessions: nothing ties them to either, so they are counted too


def test_p146_second_sessions_coordinator_without_a_total_is_a_gap_never_zero(tmp_path, claude_prices):
    gap = "coordinator (claude-code session)"
    for i, rows in enumerate(([{"session_id": "s2", "agent_id": "a1", "generation_id": "g", "usd": 0.5}],
                              [{"session_id": "s2", "agent_id": "a1", "generation_id": "g", **TOK}])):
        (tmp_path / str(i)).mkdir()
        c, b, r, sl = three(tmp_path / str(i), {"session_id": "s1", "usd": 2.0}, *rows)
        assert gap in host_spend.compute(sl)["unpriced"] and gap in b["unpriced"] and gap in r["unpriced"]
        assert gap in c["unpriced_models"] and b["state"] == "unenforceable"


def test_p146_a_nameless_transcript_is_counted_when_another_session_has_only_agent_rows(tmp_path, claude_prices):
    p, sl = proxy_run(tmp_path, model=SONNET, cap="100")
    add_host_rows(sl, {"session_id": "s1", "usd": 2.0})
    assert host_spend.compute(sl)["total"] == pytest.approx(2.0)  # one session reports: its total covers them
    add_host_rows(sl, {"session_id": "s2", "agent_id": "c1", "generation_id": "g", "usd": 0.5})
    hs = host_spend.compute(sl)  # two sessions report, one without a total: a1 and b1 cannot be tied to either
    assert hs["total"] > 2.5 and hs["source"] == "host+est"


def test_p148_same_generation_id_in_two_sessions_both_count(tmp_path, claude_prices):
    rows = [{"session_id": s, "generation_id": "g1", "usd": 1.0} for s in ("s1", "s2")]
    assert three(tmp_path, *rows)[0]["usd"] == pytest.approx(2.0)
    (tmp_path / "t").mkdir()
    rows = [{"session_id": s, "agent_id": "", "generation_id": "g1", "usd": 1.0, "host": h} for s, h in (("s1", "a"), ("s1", "b"))]
    assert three(tmp_path / "t", *rows)[0]["usd"] == pytest.approx(2.0)
    assert len(host_spend.host_rows(tmp_path / "t" / ".superlite")) == 2
