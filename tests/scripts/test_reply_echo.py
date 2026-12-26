import sys
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
import cloud_watch  # noqa: E402
import feed_scroll  # noqa: E402
import pytest  # noqa: E402
import reply_echo  # noqa: E402
from run_detail import Detail  # noqa: E402

MSG = "Two things before I start:\n\n- which repos\n- which charts"
BLOCK = ('```superlite-questions\n{"questions": [{"header": "Scope", "question": "Which repos?", "options": '
         '[{"label": "All"}, {"label": "CEDT"}]}, {"header": "Charts", "question": "Which charts?", "options": '
         '[{"label": "Bar"}, {"label": "Line"}]}]}\n```')
QS = [{"header": "Scope", "question": "Which repos?", "options": [{"label": "All"}, {"label": "CEDT"}]},
      {"header": "Charts", "question": "Which charts?", "options": [{"label": "Bar"}, {"label": "Line"}]}]


def turn_end(with_block=True, base=1):
    full = MSG + ("\n\n" + BLOCK if with_block else "")
    q = {"run": "r", "text": MSG}
    if with_block:
        q["questions"] = QS
    return [{"id": base, "kind": "text", "data": {"step": 1, "text": full}},
            {"id": base + 1, "kind": "question", "data": q},
            {"id": base + 2, "kind": "result", "data": {"text": full}},
            {"id": base + 3, "kind": "status", "data": {"run": "r", "to": "waiting"}}]


def shown(evs):
    e = reply_echo.Echoes()
    out = []
    for ev in evs:
        s = cloud_watch.render(e.mark(ev), color=False)
        out.extend(s.split("\n") if s else [])
    return out


def count_msg(lines):
    return sum("Two things before I start" in ln for ln in lines)


def test_turn_end_shows_the_message_once_with_a_question_marker():
    lines = shown(turn_end())
    assert count_msg(lines) == 1
    assert "? 2 questions \u2014 answer below" in lines
    assert not any("result" in ln for ln in lines)
    assert not any("superlite-questions" in ln for ln in lines)


def test_plain_question_without_structured_questions_shows_a_waiting_marker():
    lines = shown(turn_end(with_block=False))
    assert count_msg(lines) == 1
    assert "? waiting on your answer" in lines


def test_question_and_result_without_a_prior_text_show_the_full_text_once_each():
    evs = turn_end(with_block=False)[1:]
    lines = shown(evs)
    assert lines[:4] == ["? Two things before I start:", "", "  - which repos", "  - which charts"]  # markdown
    assert any(ln.startswith("\u2713 result: Two things") for ln in lines)


def test_different_text_is_not_treated_as_an_echo():
    evs = [{"kind": "text", "data": {"text": "working on it"}},
           {"kind": "result", "data": {"text": "PR opened"}}]
    assert shown(evs)[-1] == "\u2713 result: PR opened"


def test_mark_leaves_the_original_event_alone():
    e = reply_echo.Echoes()
    evs = turn_end()
    e.mark(evs[0])
    marked = e.mark(evs[1])
    assert marked.get("echo") is True and "echo" not in evs[1]


class Prov:
    def __init__(self, events):
        self._events = events

    def task(self, ref):
        return {"status": "waiting", "waiting_on": "question"}

    def events(self, ref, after=0):
        return [e for e in self._events if e["id"] > after]


def test_run_detail_feed_shows_the_reply_once():
    d = Detail(Prov(turn_end()), {"name": "n", "ref": "r1", "status": "running"})
    d.start()
    d._done.wait(2)
    lines = d.feed_lines()
    assert count_msg(lines) == 1
    assert "? 2 questions \u2014 answer below" in feed_scroll.build(0, lines, 80)[0]


def test_run_detail_live_events_show_the_reply_once():
    d = Detail(Prov([]), {"name": "n", "ref": "r1", "status": "running"})
    d.start()
    d._done.wait(2)
    for ev in turn_end(base=10):
        d.on_event(ev)
    lines = d.feed_lines()
    assert count_msg(lines) == 1
    assert "? 2 questions \u2014 answer below" in feed_scroll.build(0, lines, 80)[0]


def test_watch_pane_feed_shows_the_reply_once():
    screen = mock.Mock()
    model, lock, echoes = cloud_watch.agent_panel.PanelModel("r"), threading.Lock(), reply_echo.Echoes()
    for ev in turn_end():
        cloud_watch._feed_event(ev, model, lock, screen, False, echoes=echoes)
    lines = [ln for c in screen.feed.call_args_list for ln in c.args[0].split("\n")]
    assert count_msg(lines) == 1
    assert "? 2 questions \u2014 answer below" in lines


def test_watch_plain_prints_the_reply_once(monkeypatch, capsys):
    monkeypatch.setenv("SUPERLITE_WATCH_INLINE", "1")
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(turn_end()))
    monkeypatch.setattr(cloud_watch, "_start_state", lambda *a: None)
    monkeypatch.setattr(cloud_watch, "_read_input", lambda *a: None)
    a = mock.Mock(ref="r", after=0)
    cloud_watch._watch_plain(mock.Mock(), {"url": "http://x", "token": "t"}, a)
    out = capsys.readouterr().out
    assert out.count("Two things before I start") == 1
    assert "? 2 questions \u2014 answer below" in out


@pytest.mark.parametrize("child", [
    {"kind": "text", "data": {"text": "READY", "agent": "toolu_1"}},
    {"kind": "text", "data": {"text": "I read the files and found two callers.", "agent": "toolu_1"}},
    {"kind": "text", "data": {"text": "READY"}},  # an older server: an untagged one-word ack
])
def test_a_subagent_message_does_not_replace_the_main_reply(child):
    e = reply_echo.Echoes()
    e.mark({"kind": "text", "data": {"text": "Plan ready. Reply approve to start"}})
    e.mark(child)
    assert e.mark({"kind": "result", "data": {"result": "Plan ready. Reply approve to start"}}).get("echo") is True


def human_turn_end(full, ask, cap=4000):
    """A human-orchestrated turn end as the cloud sends it: the text is capped, the question lacks the marker line."""
    return [{"id": 1842, "kind": "text", "data": {"run": "r", "step": 1, "text": full[:cap]}},
            {"id": 1843, "kind": "question", "data": {"run": "r", "text": ask}},
            {"id": 1844, "kind": "result", "data": {"run": "r", "text": full}},
            {"id": 1845, "kind": "status", "data": {"run": "r", "to": "waiting"}}]


@pytest.mark.parametrize("tail", ["\n\nReply to answer", "\nReply to answer\n", "\n\n" + BLOCK + "\n\nReply to answer",
                                  "\n\nReply to answer\n\n" + BLOCK])
def test_a_question_without_the_reply_to_answer_line_is_an_echo(tail):
    d = Detail(Prov(human_turn_end(MSG + tail, MSG)), {"name": "n", "ref": "r1", "status": "running"})
    d.start()
    d._done.wait(2)
    lines = d.feed_lines()
    assert count_msg(lines) == 1
    assert not any("result:" in ln for ln in lines)


def test_reply_to_answer_inside_a_message_still_counts_as_text():
    assert reply_echo.norm("Reply to answer\nmore") == "Reply to answer more"
    assert reply_echo.norm("Say Reply to answer") == "Say Reply to answer"


LONG = MSG + "\n\n" + "".join(f"word{i} " for i in range(700)) + "the end."


def test_a_reply_longer_than_the_text_cap_is_shown_once_with_its_tail():
    assert len(LONG) > 4000
    for evs in (human_turn_end(LONG + "\n\nReply to answer", LONG),
                [e for e in human_turn_end(LONG, LONG) if e["kind"] != "question"]):
        out = "\n".join(shown(evs))
        assert count_msg(out.split("\n")) == 1
        assert out.count("word5 ") == 1 and out.count("the end.") == 1


def test_a_short_text_that_begins_a_longer_result_is_not_cut():
    evs = [{"kind": "text", "data": {"text": "Done"}}, {"kind": "result", "data": {"text": "Done: PR opened"}}]
    assert shown(evs)[-1] == "\u2713 result: Done: PR opened"


def body_of(n):
    return MSG + "\n\n" + "x" * (n - len(MSG) - 2)


@pytest.mark.parametrize("n", [3982, 3988, 3990, 3997, 3998, 3999, 4000])
def test_a_cap_inside_the_closing_line_still_makes_the_question_an_echo(n):
    body = body_of(n)
    lines = shown(human_turn_end(body + "\n\nReply to answer", body))
    assert count_msg(lines) == 1
    assert "? waiting on your answer" in lines and not any("result:" in ln for ln in lines)


@pytest.mark.parametrize("n", [3900, 3970, 3985])
def test_a_cap_inside_the_questions_block_still_makes_the_question_an_echo(n):
    body = body_of(n)
    evs = human_turn_end(body + "\n\n" + BLOCK + "\n\nReply to answer", body)
    lines = shown(evs)
    assert count_msg(lines) == 1 and not any("result:" in ln for ln in lines)


@pytest.mark.parametrize("n, line, rest", [
    (3988, "Reply to anyone who asks.", "\u2026nyone who asks."),
    (3983, "Reply to answer the question in chat.", "\u2026 the question in chat."),
])
def test_an_ordinary_line_that_starts_like_the_closing_line_is_kept(n, line, rest):
    full = f"{body_of(n)}\n\n{line}"
    out = "\n".join(shown([e for e in human_turn_end(full, full) if e["kind"] != "question"]))
    assert out.count("Reply to a") == 1 and rest in out


@pytest.mark.parametrize("tail", ["short tail.", "a longer tail " * 60 + "ends."])
def test_text_after_a_questions_block_is_not_lost_to_the_cap(tail):
    full = MSG + "\n\n" + BLOCK + "\n\n" + "y" * (4000 - len(MSG) - len(BLOCK) - 4) + " " + tail
    out = "\n".join(shown([e for e in human_turn_end(full, full) if e["kind"] != "question"]))
    assert "".join(out.split()).count("".join(tail.split())) == 1
    assert count_msg(out.split("\n")) == 1


def test_a_whole_text_longer_than_the_cap_is_not_taken_for_a_cut_one():
    evs = [{"kind": "text", "data": {"text": LONG}},
           {"kind": "result", "data": {"text": LONG + " Also the PR is open."}}]
    assert count_msg(shown(evs)) == 2


def detail_text(evs):
    """What the run detail shows for `evs`, at a width where no line of theirs wraps."""
    d = Detail(Prov(evs), {"name": "n", "ref": "r1", "status": "running"})
    d.start()
    d._done.wait(2)
    return [r for item in d.feed_lines() for r in item.rows(5000)]


PY = "```python\ndef __init__(self):\n    pass\n```"
BLOCKS = {
    "fence": PY,
    "tildes": PY.replace("```", "~~~~"),
    "in a list": "- step\n\n" + "\n".join("    " + ln for ln in PY.split("\n")),
    "fence in a docstring": '```python\ndef f():\n    """Example:\n\n    ```\n    x = __name__\n    ```\n    """\n```',
    "one-line": "```make __all__```\n\nand then some prose",
}


@pytest.mark.parametrize("block", BLOCKS.values(), ids=BLOCKS)
def test_run_detail_shows_a_cut_reply_as_if_it_was_never_cut(block):
    for cap_at in range(0, len(block) + 3, 3):
        ask = "x" * (3998 - cap_at) + f"\n\n{block}\n\nWhich **one** do you want?"
        full = ask + "\n\nReply to answer"
        for evs in (human_turn_end(full, ask), [e for e in human_turn_end(full, ask) if e["kind"] != "question"]):
            uncut = [{**evs[0], "data": {**evs[0]["data"], "text": evs[1]["data"]["text"]}}, *evs[1:]]
            assert detail_text(evs) == detail_text(uncut), cap_at


def test_run_detail_keeps_the_rest_when_the_cut_text_has_left_the_feed():
    d = Detail(Prov([]), {"name": "n", "ref": "r1", "status": "running"})
    evs = human_turn_end(LONG, LONG)
    d._add(evs[0])
    d._events.clear()
    d._add(evs[1])
    assert "the end." in d.feed_lines()[0] and "word5 " not in d.feed_lines()[0]


def test_watch_pane_shows_the_rest_of_a_reply_cut_inside_a_code_block_as_plain_text():
    block = "```python\ndef __init__(self):\n    pass\n```"
    ask = "x" * 3970 + f"\n\n{block}\n\nWhich **one** do you want?"
    lines = shown(human_turn_end(ask + "\n\nReply to answer", ask))
    rest = ask[4000:].split("\n")
    assert lines[-len(rest) - 1:-1] == ["? \u2026" + rest[0], *("  " + ln if ln else "" for ln in rest[1:])]


@pytest.mark.parametrize("tail", ["Reply to answer", BLOCK + "\n\nReply to answer"], ids=["closing line", "fence"])
def test_run_detail_leaves_no_clipped_closing_line_or_fence_behind(tail):
    for cap_at in range(1, 15):
        ask = body_of(3998 - cap_at)
        evs = human_turn_end(f"{ask}\n\n{tail}", ask)
        for some in (evs, [e for e in evs if e["kind"] != "question"]):
            rows = [r.strip() for r in detail_text(some)]
            assert not {tail[:n] for n in range(1, 15)} & set(rows), cap_at
            assert sum("Two things before I start" in r for r in rows) == 1
