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


def tab_row(p, w=60, opts=None):
    return rr.strip(p.rows(w, opts or {})[0][0][0])


def body_rows(p, w=60):
    return text_rows(p, w)[1:]


def cursor_row(p):
    return next(r for r in text_rows(p) if r.startswith("▸"))


def test_starts_on_the_recommended_option_with_a_tab_row():
    p = Picker(QS)
    assert tab_row(p) == "← [☐ Scope]  ☐ Charts   ✔ Submit  →"
    rows = body_rows(p)
    assert "Which repos should the dashboard cover?" in rows[0]
    assert "CEDT only (recommended)" in cursor_row(p)
    assert rows[-1].endswith("Other…")


def test_a_fresh_question_starts_on_its_recommended_option_not_other():
    qs = cloud_watch.parse_questions([dict(QS[0], recommended=None), dict(QS[0], recommended=1, header="B")])
    p = Picker(qs)
    assert cursor_row(p).endswith("All repos")  # no recommended: the first option
    keys(p, "right")
    assert "CEDT only (recommended)" in cursor_row(p)


def test_current_tab_is_highlighted_in_colour():
    p = Picker(QS)
    raw = p.rows(60, {"color": True})[0][0][0]
    assert "\x1b[" in raw and rr.strip(raw) == "←  ☐ Scope   ☐ Charts   ✔ Submit  →"


def test_tabs_tick_once_answered():
    p = Picker(QS)
    keys(p, "enter")
    assert tab_row(p) == "←  ☒ Scope  [☐ Charts]  ✔ Submit  →"


def test_left_right_and_tab_move_freely_without_answering():
    p = Picker(QS)
    keys(p, "right")
    assert p.i == 1 and p.stage == "pick" and "Which charts?" in body_rows(p)[0]
    keys(p, "tab")
    assert p.stage == "submit"
    keys(p, "right", "tab")  # the Submit tab is the last
    assert p.stage == "submit"
    keys(p, "shift-tab", "left", "left")
    assert p.i == 0 and p.stage == "pick"


def test_backspace_does_not_navigate():
    p = Picker(QS)
    keys(p, "right", "backspace")
    assert p.i == 1 and p.stage == "pick"


def test_answers_and_cursor_are_kept_when_moving_away_and_back():
    p = Picker(QS)
    keys(p, "up", "enter")  # All repos, on to Charts
    keys(p, " ", "down", "down", " ")  # tick Trend and Age, do not confirm
    keys(p, "left")
    assert cursor_row(p).endswith("All repos")
    keys(p, "right")
    assert cursor_row(p).startswith("▸ [x] Age")
    assert keys(p, "tab", "enter") == ("send", "1. Scope: All repos\n2. Charts: Trend, Age")


def test_other_text_is_kept_when_tabbing_away():
    p = Picker(QS)
    keys(p, "down", "down", "enter", *"web", "tab")
    assert p.i == 1 and p.stage == "pick"
    keys(p, "shift-tab")
    assert cursor_row(p) == "▸ Other: web"
    assert "☒ Scope" in tab_row(p)


def test_single_enter_moves_to_the_next_unanswered_or_submit():
    p = Picker(QS)
    keys(p, "right", " ", "enter")  # answer Charts first: back to Scope, still open
    assert p.i == 0 and p.stage == "pick"
    keys(p, "enter")
    assert p.stage == "submit"
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Trend")


def test_single_then_multi_then_send():
    p = Picker(QS)
    assert keys(p, "up", "enter") is None
    assert p.i == 1
    assert keys(p, " ", "down", "down", " ", "enter") is None  # tick Trend and Age, move on
    assert p.stage == "submit"
    assert keys(p, "enter") == ("send", "1. Scope: All repos\n2. Charts: Trend, Age")


def test_multi_enter_with_nothing_ticked_takes_the_cursor_row():
    p = Picker(QS)
    keys(p, "enter", "down", "enter")
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Severity")


def test_space_toggles_off_and_does_nothing_in_a_single_question():
    p = Picker(QS)
    keys(p, " ")
    assert p.stage == "pick" and p.i == 0 and "☐ Scope" in tab_row(p)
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
    keys(p, "backspace", "left", "X", "enter")  # ← moves within the text here
    assert p.i == 1
    keys(p, "enter")
    assert keys(p, "enter") == ("send", "1. Scope: web onXl\n2. Charts: Trend")


def test_other_up_goes_back_to_the_options_and_empty_stays_put():
    p = Picker(QS)
    keys(p, "down", "down", "enter")
    keys(p, "up")
    assert p.stage == "pick" and p.i == 0
    keys(p, "enter")  # empty Other: stays put
    assert p.stage == "other"
    keys(p, "enter", "backspace")
    assert p.stage == "other" and p.i == 0
    keys(p, "right")  # empty editor: → moves on
    assert p.i == 1


def test_submit_lists_all_answers_and_blocks_with_unanswered():
    p = Picker(QS)
    keys(p, "enter", "left", "tab", "tab")
    assert p.stage == "submit"
    t = "\n".join(body_rows(p))
    assert "1. Scope: CEDT only" in t and "2. Charts: (unanswered)" in t
    assert keys(p, "enter") is None
    assert "answer Charts first" in "\n".join(body_rows(p))
    keys(p, "left", " ", "enter")
    assert p.stage == "submit" and "first" not in "\n".join(body_rows(p))
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Trend")


def test_submit_note_and_cancel():
    p = Picker(QS)
    keys(p, "enter", "enter")
    assert p.stage == "submit"
    for ch in "ok":
        p.key(ch)
    keys(p, "backspace", "left")  # with a note, ← edits it
    assert p.stage == "submit"
    assert keys(p, "enter") == ("send", "1. Scope: CEDT only\n2. Charts: Trend\n\no")
    p = Picker(QS)
    keys(p, "enter", "enter", "shift-tab")
    assert p.stage == "pick" and p.i == 1
    assert keys(p, "esc") == ("cancel",)


@pytest.mark.parametrize("stage_keys", [(), ("down", "down", "enter"), ("enter", "enter")])
def test_esc_cancels_from_any_stage(stage_keys):
    p = Picker(QS)
    keys(p, *stage_keys)
    assert p.key("esc") == ("cancel",)


def test_unknown_keys_are_ignored():
    p = Picker(QS)
    assert keys(p, "x", "pgup", "f1") is None and p.stage == "pick" and p.i == 0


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


def test_narrow_tab_row_falls_back_to_numbers():
    assert tab_row(Picker(QS), 24) == "← [☐ 1]  ☐ 2   ✔  →"


def test_descriptions_dim_and_ascii():
    p = Picker(QS)
    rows, _ = p.rows(60, {})
    assert ("    every repo the team touched", "2") in rows
    rows, _ = p.rows(60, {"ascii": True})
    assert all(ord(c) < 128 for t, _ in rows for c in t)


def test_title_and_hints_follow_the_stage():
    p = Picker(QS)
    assert p.title() == "answer · 1/2"
    h = dict(p.hints())
    assert "move" in h.values() and "toggle" not in h.values() and "question" in h.values()
    keys(p, "enter")
    assert "toggle" in dict(p.hints()).values()
    keys(p, "enter")
    assert p.title() == "answer · submit" and dict(p.hints()).get("⏎") == "send"
