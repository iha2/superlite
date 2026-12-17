import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import cloud_watch  # noqa: E402
import runs_render as rr  # noqa: E402
from question_picker import Picker  # noqa: E402

QS = cloud_watch.parse_questions([
    {"header": "Scope", "question": "Which repos should the dashboard cover?", "multi": False, "recommended": 1,
     "options": [{"label": "All repos", "description": "every repo the team touched"}, {"label": "CEDT only"}]},
    {"header": "Charts", "question": "Which charts?", "multi": True,
     "options": [{"label": "Trend"}, {"label": "Severity", "description": "by level"}, {"label": "Age"}]},
])


def keys(p, *ks):
    res = None
    for k in ks:
        res = p.key(k)
    return res


def text_rows(p, w=60):
    return [t for t, _ in p.rows(w, {})[0]]


def test_starts_on_the_recommended_option_with_progress():
    p = Picker(QS)
    rows = text_rows(p)
    assert rows[0].startswith("1/2") and "Scope" in rows[0]
    assert "Which repos should the dashboard cover?" in rows[1]
    cur = next(r for r in rows if r.startswith("▸"))
    assert "CEDT only (recommended)" in cur
    assert rows[-1].endswith("Other…")


def test_single_then_multi_then_send():
    p = Picker(QS)
    assert keys(p, "up", "enter") is None  # All repos, on to question 2
    assert text_rows(p)[0].startswith("2/2")
    assert keys(p, " ", "down", "down", " ", "enter") is None  # tick Trend and Age, confirm
    assert p.stage == "summary"
    assert keys(p, "enter") == ("send", "1. Scope: All repos\n2. Charts: Trend, Age")


def test_multi_enter_with_nothing_ticked_takes_the_cursor_row():
    p = Picker(QS)
    keys(p, "enter", "down", "enter")
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Severity")


def test_space_toggles_off_and_does_nothing_in_a_single_question():
    p = Picker(QS)
    keys(p, " ")
    assert p.stage == "pick" and p.i == 0
    keys(p, "enter", " ", " ", "down", "enter")
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Severity")


def test_other_opens_the_line_editor():
    p = Picker(QS)
    keys(p, "down", "down")  # recommended is row 1: two down reach Other…
    assert text_rows(p)[-1].startswith("▸")
    keys(p, "enter")
    assert p.stage == "other"
    for ch in "web only":
        p.key(ch)
    rows, cur = p.rows(60, {})
    assert any("web only" in t for t, _ in rows) and cur is not None
    keys(p, "backspace", "enter")
    assert p.i == 1
    keys(p, "enter")
    assert keys(p, "enter") == ("send", "1. Scope: web onl\n2. Charts: Trend")


def test_other_with_empty_text_goes_back_to_the_options():
    p = Picker(QS)
    keys(p, "down", "down", "enter")
    keys(p, "left")
    assert p.stage == "pick" and p.i == 0
    keys(p, "enter")  # empty Other: stays put
    assert p.stage == "other"
    keys(p, "enter")
    assert p.stage == "other" and p.i == 0


def test_back_goes_to_the_previous_question_and_keeps_its_pick():
    p = Picker(QS)
    keys(p, "up", "enter")
    keys(p, "left")
    assert p.i == 0 and next(r for r in text_rows(p) if r.startswith("▸")).endswith("All repos")
    keys(p, "down", "enter", "enter")
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Trend")
    p = Picker(QS)
    keys(p, "backspace")  # on the first question: nothing to go back to
    assert p.i == 0 and p.stage == "pick"


def test_summary_note_back_and_cancel():
    p = Picker(QS)
    keys(p, "enter", "enter")
    assert p.stage == "summary"
    assert any("1. Scope: CEDT only" in t for t in text_rows(p))
    for ch in "ok":
        p.key(ch)
    keys(p, "backspace")
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Trend\n\no")
    p = Picker(QS)
    keys(p, "enter", "enter", "backspace")
    assert p.stage == "pick" and p.i == 1
    keys(p, "enter")
    assert keys(p, "esc") == ("cancel",)


@pytest.mark.parametrize("stage_keys", [(), ("down", "down", "enter"), ("enter", "enter")])
def test_esc_cancels_from_any_stage(stage_keys):
    p = Picker(QS)
    keys(p, *stage_keys)
    assert p.key("esc") == ("cancel",)


def test_unknown_keys_are_ignored():
    p = Picker(QS)
    assert keys(p, "x", "pgup", "right", "f1") is None and p.stage == "pick" and p.i == 0


@pytest.mark.parametrize("w", [12, 20, 36])
def test_rows_wrap_to_the_width(w):
    for stage, typed in (((), ""), (("down", "down", "enter"), "x" * 40), (("enter", "enter"), "y" * 40)):
        q = Picker(QS)
        keys(q, *stage, *typed)
        rows, cur = q.rows(w, {})
        assert all(rr.width(t) <= w for t, _ in rows)
        if cur:
            assert cur[1] <= w and 0 <= cur[0] < len(rows)
    rows = text_rows(Picker(QS), w)
    assert len(rows) > 5  # the question text and descriptions wrapped


def test_descriptions_dim_and_ascii():
    p = Picker(QS)
    rows, _ = p.rows(60, {})
    assert ("    every repo the team touched", "2") in rows
    rows, _ = p.rows(60, {"ascii": True})
    assert all(ord(c) < 128 for t, _ in rows for c in t)


def test_title_and_hints_follow_the_stage():
    p = Picker(QS)
    assert p.title() == "answer · 1/2"
    assert "move" in dict(p.hints()).values() and "toggle" not in dict(p.hints()).values()
    keys(p, "enter")
    assert "toggle" in dict(p.hints()).values()
    keys(p, "enter")
    assert p.title() == "answer · send?" and dict(p.hints()).get("⏎") == "send"
