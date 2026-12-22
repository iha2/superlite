"""feed_layout: a run's events laid out as a markdown reader. Messages lead; tools, statuses and turns are dim."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import feed_layout  # noqa: E402
import feed_scroll  # noqa: E402
import md_render  # noqa: E402


def txt(i, t):
    return {"id": i, "kind": "text", "data": {"text": t}}


def tool(i, name, target=""):
    return {"id": i, "kind": "tool", "data": {"tool": name, "target": target}}


def st(i, to, **kw):
    return {"id": i, "kind": "status", "data": {"run": "r", "to": to}, **kw}


def rows(evs, cols=60, verbose=False, color=False):
    return list(feed_scroll.build(0, feed_layout.layout(evs, color, verbose), cols)[0])


def test_one_item_per_event():
    evs = [txt(1, "a"), tool(2, "Bash", "ls"), tool(3, "Read", "x"), st(4, "running"), txt(5, "b")]
    assert len(feed_layout.layout(evs, False, False)) == len(evs)


def test_messages_are_set_apart_by_blank_lines():
    evs = [txt(1, "first\nline two"), tool(2, "Bash", "ls"), txt(3, "second")]
    assert rows(evs) == ["⏺ first", "  line two", "", "  ⎿ Bash  ls", "", "⏺ second"]


def test_message_marker_is_accent_coloured():
    out = rows([txt(1, "hi")], color=True)
    assert out[0].startswith("\x1b[") and "⏺" in out[0] and out[0].endswith("hi")


def test_consecutive_tools_collapse_into_one_summary():
    evs = [txt(1, "go"), tool(2, "Bash", "a"), tool(3, "Bash", "b"), tool(4, "Skill"), tool(5, "Bash", "c"),
           {"id": 6, "kind": "file", "data": {"path": "a.py"}}, txt(7, "done")]
    items = feed_layout.layout(evs, False, False)
    assert rows(evs) == ["⏺ go", "", "  ⎿ 4 tool calls (Bash ×3, Skill ×1)", "", "⏺ done"]
    assert [len(feed_scroll.wrap_line(it, 60)) for it in items[1:6]] == [2, 0, 0, 0, 0]  # blank + summary, on the first


def test_verbose_shows_one_truncated_line_per_tool():
    long = "git rev-parse HEAD; sed -n 1,80p some/very/long/path/file.py\n  && echo more and more words here"
    evs = [txt(1, "go"), tool(2, "Bash", long), tool(3, "Skill"), {"id": 4, "kind": "file", "data": {"path": "a.py"}}]
    out = rows(evs, cols=40, verbose=True)
    assert out[2].startswith("  ⎿ Bash  git rev-parse HEAD;") and out[2].endswith("…")
    assert md_render.cells(out[2]) == 40 and out[3] == "  ⎿ Skill" and out[4] == "      a.py"
    assert len(out) == 5  # never wrapped


def test_tool_lines_are_dim_in_colour():
    out = rows([tool(1, "Bash", "ls"), tool(2, "Read")], color=True)
    assert out[0].startswith("\x1b[2m") and "2 tool calls" in out[0]


def test_consecutive_statuses_collapse():
    assert rows([st(1, "queued"), st(2, "running"), st(3, "running")]) == ["· queued → running"]
    assert rows([st(1, "running"), st(2, "done", )]) == ["✓ running → done"]


def test_resume_after_an_answer_draws_a_turn_rule_with_the_answer_and_time():
    evs = [txt(1, "which db?"), st(2, "waiting"),
           st(3, "queued", answer=("answered", "btree"), at="2026-12-16T04:06:00+00:00"), st(4, "running"),
           txt(5, "ok")]
    out = rows(evs, cols=50)
    rule = next(r for r in out if "you answered" in r)
    i = out.index(rule)
    assert rule.startswith("──── you answered: btree · ") and rule.endswith("─") and md_render.cells(rule) == 50
    assert feed_layout.clock_time("2026-12-16T04:06:00+00:00") in rule
    assert out[i - 1] == "" and out[i + 1] == "· queued → running" and out[i + 2] == "" and out[i + 3] == "⏺ ok"


def test_resume_without_answer_text_says_resumed():
    out = rows([st(1, "running"), st(2, "waiting"), st(3, "queued")])
    assert out[0] == "· running → waiting" and out[2].startswith("──── resumed ")


def test_echo_marker_attaches_to_its_message():
    evs = [txt(1, "pick"), {"id": 2, "kind": "question", "echo": True, "data": {"text": "pick", "questions": None}}]
    assert rows(evs) == ["⏺ pick", "? waiting on your answer"]


def test_plain_items_equal_their_text():
    items = feed_layout.layout([{"id": 1, "kind": "nudge", "data": {"text": "go"}}], False, False)
    assert items[0] == "» nudge: go" and "» nudge: go" in items


def test_watch_flow_prints_each_event_with_the_same_structure():
    f = feed_layout.Flow()
    out = [f.render(e, False, 40) for e in (
        st(1, "running"), txt(2, "hello"), tool(3, "Bash", "x " * 40), tool(4, "Read", "a.py"), st(5, "waiting"),
        {"id": 6, "kind": "nudge", "data": {"text": "go on"}}, st(7, "queued"), txt(8, "back"))]
    assert out[0] == "· r running"
    assert out[1] == "\n⏺ hello"
    assert out[2].startswith("\n  ⎿ Bash  x x") and out[2].endswith("…") and md_render.cells(out[2][1:]) == 40
    assert out[3] == "  ⎿ Read  a.py" and out[4] == "· r waiting" and out[5] == "» nudge: go on"
    assert out[6].startswith("\n──── resumed after a nudge") and out[6].endswith("─\n· r queued")
    assert out[7] == "\n⏺ back"


def test_watch_flow_hides_a_repeated_reply():
    f = feed_layout.Flow()
    f.render(txt(1, "pick one"), False, 40)
    assert f.render({"id": 2, "kind": "result", "data": {"text": "pick one"}}, False, 40) is None


def sub(ev, agent="toolu_A"):
    return {**ev, "data": {**ev["data"], "agent": agent}}


def agent_ev(i, aid="toolu_A", task="T1 seed"):
    return {"id": i, "kind": "agent", "data": {"id": aid, "state": "start", "task": task, "type": "implementer"}}


def test_subagent_lines_are_not_main_agent_messages():
    """A subagent's text and tools (tagged `agent`) stay off the feed; its Agent call is on the strip."""
    evs = [txt(1, "dispatching"), tool(2, "Agent"), agent_ev(3), sub(txt(4, "READY")), sub(tool(5, "Bash", "ls")),
           tool(6, "Read", "a.py"), sub(tool(7, "Edit", "b.py")), tool(8, "Bash", "pytest"), txt(9, "waiting")]
    assert len(feed_layout.layout(evs, False, False)) == len(evs)
    assert rows(evs) == ["⏺ dispatching", "", "  ⎿ 2 tool calls (Read ×1, Bash ×1)", "", "⏺ waiting"]


def test_verbose_indents_subagent_lines_under_their_agent():
    evs = [txt(1, "go"), agent_ev(2), sub(txt(3, "READY")), sub(tool(4, "Bash", "ls")), tool(5, "Read", "a.py")]
    out = rows(evs, verbose=True)
    assert out == ["⏺ go", "", "    T1 seed · READY", "      ⎿ Bash  ls", "  ⎿ Read  a.py"]


def test_untagged_prime_ack_is_dropped():
    """An older server tags nothing: a bare one-word ack like READY is a subagent's, not the main agent's."""
    evs = [txt(1, "go"), txt(2, "READY"), txt(3, "DONE."), txt(4, "Ready for review")]
    assert rows(evs) == ["⏺ go", "", "⏺ Ready for review"]
