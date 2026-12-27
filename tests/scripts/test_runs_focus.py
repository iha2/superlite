"""The run view's input box has a focus: typing keys and shortcut keys never mix."""
import io

import pytest

from test_runs_app import box, clock, fake, integrated, open_run, make, opened, text  # noqa: F401
import runs_tui  # noqa: E402

FOOT = "╰─ ⏎ send · /approve · /cancel · esc leave ─"


def typed(a, s):
    for ch in s:
        a.key(ch)


@pytest.mark.parametrize("focus", ["i", "tab", "enter"])
def test_focused_box_takes_every_shortcut_key_as_text(fake, tmp_path, clock, focus):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    ref = a.detail.ref
    assert not a.typing and a.cursor() is None
    a.key(focus)
    assert a.typing and a.editor.buf == "" and a.cursor() is not None
    said = "opv?[]iq/ x"
    for ch in said:
        assert a.key(ch) is None
    assert a.view == "detail" and a.detail.ref == ref and a.editor.buf == said
    a.key("enter")
    assert ("nudge", ref, said) in fake.calls
    assert not a.typing and a.editor.buf == ""
    a.key("?")  # a shortcut again
    assert a.view == "help"


@pytest.mark.parametrize("key", ["o", "p", "v", "?", "[", "]", "x"])
def test_unfocused_keys_are_never_text(fake, tmp_path, clock, key):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key(key)
    assert a.editor.buf == "" and not a.typing


def test_esc_leaves_the_box_then_the_run_and_keeps_the_draft(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    typed(a, "use v2")
    a.key("esc")
    assert a.view == "detail" and not a.typing and a.cursor() is None
    assert "use v2" in box(a.screen())[0][1]
    was = a.verbose
    a.key("v")  # shortcuts work with a draft in the box
    assert a.verbose is not was and a.editor.buf == "use v2"
    a.key("]")
    assert a.editor.buf == "" and not a.typing
    a.key("[")
    assert a.editor.buf == "use v2"
    a.key("esc")
    assert a.view == "list"
    a.key("enter")
    assert a.editor.buf == "use v2" and not a.typing
    a.key("i")
    typed(a, "!")
    a.key("enter")
    assert any(c[0] == "nudge" and c[2] == "use v2!" for c in fake.calls)


def test_arrows_edit_in_the_box_and_navigate_outside(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    a.key("left")  # an empty box: still no way out but esc and enter
    a.key("right")
    assert a.view == "detail" and a.typing
    a.key("esc")
    a.key("left")
    assert a.view == "list"


def test_enter_on_an_empty_box_sends_nothing_and_leaves(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("enter")
    a.key("enter")
    assert not a.typing and not any(c[0] == "nudge" for c in fake.calls)


def test_a_cancelled_run_takes_no_focus(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.detail.run["status"] = "cancelled"
    for k in ("i", "tab", "enter"):
        a.key(k)
        assert not a.typing
    assert ("i", "type") not in [tuple(h.split(" ", 1)) for h in a.screen()[-1].split("  ")]


def test_a_run_cancelled_while_typing_keeps_the_focus(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    a.detail.run["status"] = "cancelled"
    assert a.key("o") is None
    assert a.typing and a.editor.buf == "o"  # not the preview shortcut
    assert a.cursor() is None and "esc leave" in box(a.screen())[0][-1]


def test_screen_shows_the_focus(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ nudge ─") and rows[1].startswith("│ press i to type a nudge")
    assert rows[2].startswith("╰─ i type · ← back ─")
    assert "i type" in a.screen()[-1] and "o preview" in a.screen()[-1]
    a.key("i")
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ nudge · typing ─") and rows[1].startswith("│ type a nudge and press ⏎")
    assert rows[2].startswith(FOOT)
    assert a.screen()[-1].startswith("⏎ send  esc leave box") and "o preview" not in a.screen()[-1]
    a.color = True
    assert "\x1b[1;36m╭" in text(a)
    a.key("esc")
    assert "\x1b[1;36m╭" not in text(a) and "\x1b[2m╭" in text(a)


def test_help_names_the_focus_keys(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("?")
    assert "i / Tab / ⏎  type in the box" in text(a) and "empty input" not in text(a)


def test_f1_from_the_box_comes_back_to_it(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    a.key("f1")
    assert a.view == "help"
    a.key("esc")
    assert a.view == "detail" and a.typing


def test_a_paste_goes_to_the_box(tmp_path):
    h = integrated(tmp_path, 100)
    h.key(b"\x1b[200~open the preview\x1b[201~")
    assert h.app.typing and h.app.view == "detail" and h.app.editor.buf == "open the preview"
    h.key(b"\x1b")
    h.key(b"\x1b")
    h.quit()


QS = [{"header": "Scope", "question": "Which?", "multi": False, "recommended": None,
       "options": [{"label": "All", "description": ""}, {"label": "One", "description": ""}]}]


def asked(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.detail.state.open_questions = lambda: QS
    return a


def test_esc_from_the_picker_puts_the_focus_in_the_box(fake, tmp_path, clock):
    a = asked(fake, tmp_path, clock)
    a.screen()
    assert a.picker is not None
    a.key("esc")
    assert a.picker is None and a.typing
    typed(a, "only one")
    a.key("enter")
    a.screen()
    assert not a.typing and a.picker is None


def test_a_question_does_not_take_the_keys_of_someone_typing(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.key("i")
    typed(a, "wa")
    a.detail.state.open_questions = lambda: QS
    a.screen()
    typed(a, "it")
    assert a.picker is None and a.editor.buf == "wait"
    a.key("esc")
    a.screen()
    assert a.picker is not None  # out of the box: now it opens


def test_a_typed_answer_does_not_bring_the_picker_back(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.key("i")
    a.detail.state.open_questions = lambda: QS
    typed(a, "both")
    a.detail._send = lambda line: ("respond", "")
    a.detail.mode = lambda: "answer"  # until the next event the wait still shows
    a.key("enter")
    a.screen()
    assert a.picker is None and not a.typing


def test_a_paste_while_choosing_an_option_is_the_other_answer(fake, tmp_path, clock):
    a = asked(fake, tmp_path, clock)
    ref = a.detail.ref
    a.screen()
    a.paste()
    typed(a, "[p?] mine")
    assert a.view == "detail" and a.detail.ref == ref
    assert a.picker.stage == "other" and a.picker.editor.buf == "[p?] mine"


def test_a_pasted_tab_is_a_space_and_never_moves(tmp_path):
    h = integrated(tmp_path, 100)
    h.key(b"\x1b[200~a\tp\x1b[201~")
    assert h.app.typing and h.app.view == "detail" and h.app.editor.buf == "a p"
    h.key(b"\x1b")
    h.key(b"\x1b")
    h.quit()


def paste(a, s):
    """A bracketed paste through the runtime's key handling."""
    rt = runs_tui.Runtime(a, a.p, out=io.StringIO(), raw_factory=lambda: None, root=a.root)
    for k in ("\x1b[200~", *s, "\x1b[201~"):
        assert rt._handle_key(k, 0.0) is None


def test_a_paste_over_the_cancel_question_keeps_the_run_and_is_text(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    typed(a, "/cancel")
    a.key("enter")
    was = a.verbose
    paste(a, "yes [vp")
    assert not any(c[0] == "cancel" for c in fake.calls) and not a.detail._confirming
    assert a.view == "detail" and a.verbose is was
    assert a.typing and a.editor.buf == "yes [vp"


@pytest.mark.parametrize("draft, after", [("", "use vp]"), ("old", "old use vp]")])
def test_a_wait_that_ends_while_typing_in_the_picker_moves_the_text_to_the_box(fake, tmp_path, clock, draft, after):
    a = asked(fake, tmp_path, clock)
    a.editor.feed(draft.encode())
    a.screen()
    for k in ("down", "down", "enter", *"use "):  # the Other answer
        a.key(k)
    a.detail.state.open_questions = lambda: []
    a.detail.mode = lambda: "nudge"
    was = a.verbose
    typed(a, "vp]")
    assert a.view == "detail" and a.verbose is was and a.picker is None
    assert a.typing and a.editor.buf == after


def test_new_questions_while_typing_a_note_do_not_take_the_keys(fake, tmp_path, clock):
    a = asked(fake, tmp_path, clock)
    a.screen()
    a.key("enter")
    assert a.picker.stage == "submit"
    typed(a, "no")
    a.detail.state.open_questions = lambda: [{**QS[0], "question": "Another?"}]
    typed(a, "te")
    assert a.picker is None and a.typing and a.editor.buf == "note"


def test_a_paste_into_a_cancelled_run_does_nothing(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.detail.run["status"] = "cancelled"
    was = a.verbose
    paste(a, "o[vp?")
    assert a.view == "detail" and a.verbose is was and not a.typing and a.editor.buf == ""
    a.key("v")  # keys work again after it
    assert a.verbose is not was


def test_a_run_cancelled_while_typing_offers_no_send(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    a.detail.run["status"] = "cancelled"
    assert a.screen()[-1].startswith("esc leave box")


@pytest.mark.parametrize("why", ["✗ server down", "⚿ login expired"])
def test_a_failed_send_keeps_the_text_as_a_draft(fake, tmp_path, clock, why):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    typed(a, "use v2")
    a.detail._send = lambda line: (None, why)
    a.key("enter")
    assert a.editor.buf == "use v2" and not a.typing and why in text(a)


def test_a_pasted_tab_in_the_picker_stays_in_its_answer(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.detail.state.open_questions = lambda: [QS[0], {**QS[0], "header": "Charts"}]
    a.screen()
    paste(a, "a\tp")
    assert a.view == "detail" and a.picker.i == 0 and a.picker.editor.buf == "a p"


@pytest.mark.parametrize("keys, left", [
    (["enter"], "old draft"),  # on the Submit tab: that Enter was for the answers
    (["down", "down", "enter", *"half"], "old draft half"),  # in an Other answer
])
@pytest.mark.parametrize("then", [[], [{**QS[0], "question": "Another?"}]])
def test_enter_as_the_picker_closes_sends_nothing(fake, tmp_path, clock, keys, left, then):
    a = asked(fake, tmp_path, clock)
    a.editor.feed(b"old draft")
    a.screen()
    for k in keys:
        a.key(k)
    n = len(fake.calls)
    a.detail.state.open_questions = lambda: then
    a.key("enter")
    assert not [c for c in fake.calls[n:] if c[0] in ("nudge", "respond")]
    assert a.typing and a.editor.buf == left


def test_finished_other_answers_are_kept_when_the_wait_ends(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.detail.state.open_questions = lambda: [QS[0], {**QS[0], "header": "Charts"}]
    a.screen()
    for k in ("down", "down", "enter", *"mine", "enter"):
        a.key(k)
    assert a.picker.i == 1 and a.picker.stage == "pick"
    a.detail.state.open_questions = lambda: []
    a.screen()
    assert a.editor.buf == "mine" and not a.typing  # choosing, not typing: a draft without the focus


def test_enter_after_a_redraw_closed_the_picker_asks_again(fake, tmp_path, clock):
    a = asked(fake, tmp_path, clock)
    a.screen()
    for k in ("down", "down", "enter", *"half"):
        a.key(k)
    a.detail.state.open_questions = lambda: []
    a.detail.mode = lambda: "nudge"
    a.screen()  # the picker goes with this redraw, just before the key
    n = len(fake.calls)
    a.key("enter")
    assert len(fake.calls) == n and a.typing and a.editor.buf == "half"
    assert "questions closed" in text(a)
    a.key("enter")  # now it is meant
    assert [c[2] for c in fake.calls[n:] if c[0] in ("nudge", "respond")] == ["half"]


def test_a_key_after_the_picker_closed_makes_enter_send(fake, tmp_path, clock):
    a = asked(fake, tmp_path, clock)
    a.screen()
    for k in ("down", "down", "enter", *"half"):
        a.key(k)
    a.detail.state.open_questions = lambda: []
    a.screen()
    typed(a, "!")
    a.key("enter")
    assert not a.typing and a.editor.buf == ""


def test_text_typed_when_the_run_is_cancelled_stays_visible(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.key("i")
    typed(a, "use v2")
    a.detail.run["status"] = "cancelled"
    assert "use v2" in box(a.screen())[0][1] and a.cursor() is None
    a.key("enter")
    assert a.editor.buf == "use v2" and not a.typing and "run ended" in text(a)
