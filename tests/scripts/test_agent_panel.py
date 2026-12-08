import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
from agent_panel import PanelModel, flatten  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "agent_events.json"
A = "toolu_01CCzTk6ChrKFXqbJGzyq8AH"
B = "toolu_013vSWEaVAkM9DRxP7amjwkR"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def ev(i, state="start", parent=None, task="T1 · x", tokens=0, typ="implementer", tier="sonnet"):
    if state != "start":
        return {"kind": "agent", "id": i, "state": state, "tokens": tokens}
    return {"kind": "agent", "id": i, "parent": parent, "type": typ, "tier": tier,
            "task": task, "state": "start", "tokens": 0}


def test_seam_fixture_replays():
    m = PanelModel("warp:1a2b")
    events = json.loads(FIXTURE.read_text())
    lines = [m.apply(e, at=float(k)) for k, e in enumerate(events)]
    assert lines[0] == "▶ general-purpose (haiku) started Foreground ok reply"
    assert lines[2] == "■ general-purpose finished Foreground ok reply"
    assert lines[3] is None
    assert lines[4] == "■ general-purpose finished Background ok reply"
    assert m.running() == 0
    rows = m.rows(10.0, 100, 10, False)
    assert "0 running · 34.2k tokens" in rows[0]
    assert any("17.9k" in r and "Foreground" in r for r in rows)
    assert any("16.3k" in r and "Background" in r for r in rows)


def test_seam_fixture_through_flatten():
    m = PanelModel("r")
    for e in json.loads(FIXTURE.read_text()):
        wire = {"id": 1, "kind": "agent", "data": {k: v for k, v in e.items() if k != "kind"}}
        m.apply(flatten(wire), 0.0)
    assert m.running() == 0
    assert "34.2k tokens" in m.rows(1.0, 100, 10, False)[0]


def test_flatten():
    data = {"step": 1, "id": A, "parent": None, "type": "t", "tier": "haiku",
            "task": "x", "state": "start", "tokens": 0}
    assert flatten({"id": 7, "kind": "agent", "data": data}) == {**data, "kind": "agent"}
    assert flatten({"kind": "agent", "data": {"id": A, "state": "done"}}) == \
        {"kind": "agent", "id": A, "state": "done"}
    assert flatten({"kind": "nudge", "data": {"id": A}}) is None
    assert flatten({"kind": "agent", "data": None}) is None
    assert flatten({"kind": "agent", "data": {"state": "done"}}) is None
    assert flatten({"kind": "agent"}) is None
    assert flatten(None) is None
    assert flatten("x") is None


def test_bad_input_never_raises():
    m = PanelModel("r")
    for bad in (None, 3, "x", [], {}, {"kind": "agent"},
                {"kind": "agent", "id": ["a"], "state": "start"},
                {"kind": "agent", "id": "a", "state": "start", "parent": ["p"], "tokens": "many"},
                {"kind": "agent", "id": "q", "state": "update", "tokens": None}):
        m.apply(bad, 0.0)
    m.apply(ev("a"), "soon")
    assert m.rows(1.0, 80, 10, True)


def test_feed_lines():
    m = PanelModel("warp:1a2b")
    assert m.apply(ev("a"), at=0.0) == "▶ implementer (sonnet) started T1 · x"
    assert m.apply(ev("a", "done", tokens=1200), at=65.0) == "■ implementer finished T1 · x"
    assert m.running() == 0
    assert m.rows(now=65.0, width=80, max_rows=10, color=False)[0] == \
        "agents · warp:1a2b · 0 running · 1.2k tokens"
    m.apply(ev("b"), at=0.0)
    assert m.apply(ev("b", "failed"), at=1.0) == "■ implementer failed T1 · x"
    m.apply(ev("c"), at=0.0)
    assert "\x1b[31m" in m.apply(ev("c", "failed"), at=1.0, color=True)
    assert m.apply(ev("c", "failed"), at=2.0) is None
    assert m.apply(ev("zz", "done"), at=2.0) is None
    assert m.apply(ev("a"), at=2.0) is None


def test_duplicate_start_ignored():
    m = PanelModel("r")
    assert m.apply(ev("a", task="first"), 0.0) is not None
    assert m.apply(ev("a", task="second"), 1.0) is None
    rows = m.rows(2.0, 80, 10, False)
    assert len(rows) == 3 and "first" in rows[2]


def test_tree_order():
    m = PanelModel("r")
    m.apply(ev("a", task="A"), 0.0)
    m.apply(ev("b", parent="a", task="B"), 1.0)
    m.apply(ev("c", task="C"), 2.0)
    rows = m.rows(5.0, 80, 10, False)
    assert [next(t for t in ["main", "A", "B", "C"] if t in r) for r in rows[1:]] == ["main", "A", "B", "C"]
    ind = lambda r: len(r) - len(r.lstrip())
    assert ind(rows[3]) > ind(rows[2])


def test_unknown_parent_goes_to_root():
    m = PanelModel("r")
    m.apply(ev("a", parent="ghost", task="A"), 0.0)
    m.apply(ev("b", task="B"), 0.0)
    rows = m.rows(1.0, 80, 10, False)
    ind = lambda r: len(r) - len(r.lstrip())
    assert ind(rows[2]) == ind(rows[3])


def test_clock_and_tokens():
    m = PanelModel("r")
    m.apply(ev("a"), 10.0)
    assert "1:05" in m.rows(75.0, 80, 10, False)[2]
    m.apply(ev("a", "done", tokens=45100), 20.0)
    r = m.rows(75.0, 80, 10, False)[2]
    assert "45.1k" in r and "0:10" in r
    m.apply(ev("b"), 10.0)
    m.apply(ev("b", "done", tokens=800), 20.0)
    assert any(re.search(r"\b800\b", r) for r in m.rows(75.0, 80, 10, False))


@pytest.mark.parametrize("state,tier", [("update", "sonnet"), ("done", "opus"), ("failed", "haiku")])
def test_learned_tier_updates_unknown_agent(state, tier):
    m = PanelModel("r")
    m.apply(ev("a", tier="?"), 0)
    m.apply({**ev("a", state, tokens=123), "tier": f"\x00{tier}\n"}, 1)
    assert f"({tier})" in m.rows(2, 80, 10, False)[2]
    assert "123 tokens" in m.rows(2, 80, 10, False)[0]


@pytest.mark.parametrize("initial,incoming,expected", [
    ("haiku", "?", "haiku"),
    ("haiku", "opus", "haiku"),
    ("?", "\x00", "?"),
    ("?", " \t? ", "?"),
    ("?", None, "?"),
])
def test_tier_updates_preserve_known_or_unknown_tier(initial, incoming, expected):
    m = PanelModel("r")
    m.apply(ev("a", tier=initial), 0)
    m.apply({**ev("a", "update"), "tier": incoming}, 1)
    assert f"({expected})" in m.rows(2, 80, 10, False)[2]


def test_colors():
    m = PanelModel("r")
    m.apply(ev("a"), 0.0)
    m.apply(ev("b"), 0.0)
    m.apply(ev("b", "done"), 1.0)
    m.apply(ev("c"), 0.0)
    m.apply(ev("c", "failed"), 1.0)
    rows = m.rows(2.0, 80, 10, True)
    assert "\x1b[32m" in rows[1] and "\x1b[32m" in rows[2]
    assert "\x1b[2m" in rows[3] and "\x1b[31m" in rows[4]
    assert m.apply(ev("d"), 2.0, color=True).startswith("\x1b[32m")


def test_truncate_60_cols():
    m = PanelModel("r")
    m.apply(ev("a", task="x" * 200), 0.0)
    m.apply(ev("b", state="start", parent="a", task="y" * 200), 0.0)
    for color in (False, True):
        for w in (60, 20, 5, 0):
            for r in m.rows(5.0, w, 10, color):
                assert "\n" not in r
                assert len(ANSI.sub("", r)) <= w


def test_overflow_more_row():
    m = PanelModel("r")
    for k in range(12):
        m.apply(ev(f"a{k}", task=f"t{k}"), float(k))
    for k in range(9):
        m.apply(ev(f"a{k}", "done"), 20.0 + k)
    rows = m.rows(50.0, 80, 6, False)
    assert len(rows) <= 6
    assert re.search(r"\+\d+ more", rows[-1])
    for k in (9, 10, 11):
        assert any(f"t{k}" in r for r in rows)
    assert "3 running" in rows[0]


def test_overflow_keeps_most_recent_completions_without_timestamps():
    m = PanelModel("r")
    for k in range(5):
        m.apply(ev(f"a{k}", task=f"task{k}"), None)
    for k in (3, 0, 4, 1, 2):
        m.apply(ev(f"a{k}", "done"), None)
    rows = m.rows(50, 80, 5, False)
    assert any("task1" in row for row in rows)
    assert any("task2" in row for row in rows)
    assert all("task0" not in row for row in rows)


def test_tiny_max_rows():
    m = PanelModel("r")
    m.apply(ev("a"), 0.0)
    assert len(m.rows(1.0, 80, 1, False)) == 1
    assert m.rows(1.0, 80, 0, False) == []


def test_finish_all():
    m = PanelModel("r")
    m.apply(ev("a"), 0.0)
    m.apply(ev("b", parent="a"), 0.0)
    m.finish_all(100.0)
    assert m.running() == 0
    for r in m.rows(100.0, 80, 10, True):
        assert "\x1b[32m" not in r


def test_plain_has_no_escape():
    m = PanelModel("r")
    m.apply(ev("a"), 0.0)
    m.apply(ev("b", parent="a"), 0.0)
    m.apply(ev("b", "failed"), 1.0)
    out = m.rows(2.0, 80, 10, False) + [m.apply(ev("c"), 2.0)]
    assert all("\x1b" not in r for r in out)


def test_agent_fields_are_safe_in_feed_and_rows():
    m = PanelModel("run\x1b[2J")
    line = m.apply(ev("a", typ="x\x1b[31m", tier="t\x9bZ", task="one\r\n\two\x00"), 0)
    assert line == "▶ x[31m (tZ) started one wo"
    assert all("\x1b" not in row and "\x9b" not in row and "\n" not in row
               for row in m.rows(1, 100, 10, False))
    line = m.apply(ev("a", "failed"), 1, color=True)
    assert "\x1b" not in ANSI.sub("", line)


def test_late_parent_nests_child_and_cycles_remain_visible():
    m = PanelModel("r")
    m.apply(ev("child", parent="parent", task="CHILD"), 0)
    assert m.rows(1, 80, 10, False)[2].startswith("  └")
    m.apply(ev("parent", task="PARENT"), 1)
    rows = m.rows(2, 80, 10, False)
    assert "PARENT" in rows[2] and rows[3].startswith("    └") and "CHILD" in rows[3]
    m.apply(ev("x", parent="y", task="X"), 2)
    m.apply(ev("y", parent="x", task="Y"), 2)
    assert len(m.rows(3, 80, 10, False)) == 6


def test_row_truncation_uses_display_cells():
    import terminal_text
    m = PanelModel("r")
    m.apply(ev("a", task="界界e\u0301"), 0)
    for row in m.rows(1, 24, 10, False):
        assert terminal_text.width(row) <= 24
    assert m._cut("a界e\u0301z", 4) == "a界e\u0301"


def test_mark_starts_the_coordinator_clock_before_any_subagent():
    m = PanelModel("r")
    m.mark(100.0)
    assert "main  0:05" in m.rows(105.0, 100, 10, False)[1]
    m.apply({"kind": "agent", "id": "a", "state": "start", "type": "implementer"}, 200.0)
    assert "main  2:00" in m.rows(220.0, 100, 10, False)[1]  # a later agent does not restart it


def test_mark_without_a_time_shows_unknown():
    m = PanelModel("r")
    m.mark(None)
    m.mark(50.0)  # only the first event sets the start
    assert "main  ?:??" in m.rows(60.0, 100, 10, False)[1]
