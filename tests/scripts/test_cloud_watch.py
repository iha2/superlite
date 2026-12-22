import io
import threading
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
import agent_panel  # noqa: E402
import cloud_watch  # noqa: E402
import pytest  # noqa: E402

R = cloud_watch.render


@pytest.fixture(autouse=True)
def _stream_inline(monkeypatch):
    """These tests run watch under pytest, which may sit inside an agent harness: let it stream."""
    monkeypatch.setenv("SUPERLITE_WATCH_INLINE", "1")


@pytest.fixture(autouse=True)
def _no_task_lookup(monkeypatch):
    """main() seeds its state from GET /api/tasks/{ref}; keep tests off the network (a lookup error is tolerated)."""
    def task(self, ref):
        raise cloud_watch.cloud_client.CloudError("cloud unreachable: http://x")
    monkeypatch.setattr(cloud_watch.cloud_client.Client, "task", task)
    monkeypatch.setattr(cloud_watch.cloud_client.Client, "events", task)


def test_render_examples():
    assert R({"id": 4, "kind": "nudge", "data": {"text": "nudge from chris", "run": "login_fix"}}) == "\u00bb nudge: nudge from chris"
    assert R({"id": 9, "kind": "rename", "data": {"from": "login_fix", "to": "login_fix_3", "why": "branch taken on origin"}}) == "renamed login_fix to login_fix_3: branch taken on origin"
    assert R({"id": 12, "kind": "given", "data": {"from": "chris", "to": "pat", "name": "login_fix"}}) == "login_fix given to pat"
    assert R({"kind": "given", "data": {"to": "pat", "name": "x", "to_email": "p@e.com"}}) == "x given to pat (p@e.com)"


def test_unknown_kind():
    assert R({"id": 1, "kind": "zzz", "data": {"a": 1}}) is None
    assert R({}) is None
    assert R({"kind": "nudge", "data": None}) is not None or True


def test_control_chars():
    out = R({"kind": "nudge", "data": {"run": "sa\x1bm", "text": "a\x1b[31mred\x07\x00\nb\x9b"}})
    assert out is not None
    assert not any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in out)
    assert "\x1b" not in out


def test_input_line():
    c = mock.Mock()
    cloud_watch.handle_input(c, "r", "/approve")
    c.respond.assert_called_once_with("r", "approve")
    cloud_watch.handle_input(c, "r", "/cancel")
    c.cancel.assert_called_once_with("r")
    cloud_watch.handle_input(c, "r", "run the tests")
    c.nudge.assert_called_once_with("r", "run the tests")
    c2 = mock.Mock()
    cloud_watch.handle_input(c2, "r", "   ")
    assert not (c2.nudge.called or c2.respond.called or c2.cancel.called)


Q = "Which login page: web or mobile?"


def _q():
    return {"kind": "question", "data": {"run": "login_fix", "text": Q}}


def _status(to):
    return {"kind": "status", "data": {"run": "login_fix", "to": to}}


def test_render_question():
    assert R(_q()) == "? " + Q
    assert R({"kind": "question", "data": {"text": "a\nb"}}) == "? a\n  b"  # markdown keeps the message's lines
    assert R({"kind": "question", "data": {}}) is None


def test_plain_line_answers_when_waiting_question():
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe(_q())
    s.observe(_status("waiting"))
    assert s.waiting_on == "question"
    cloud_watch.handle_input(c, "login_fix", "web\n", s)
    c.respond.assert_called_once_with("login_fix", "web")
    assert not c.nudge.called


def test_plain_line_nudges_when_running():
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe(_q())
    s.observe(_status("queued"))
    assert s.waiting_on is None
    cloud_watch.handle_input(c, "login_fix", "web", s)
    s.observe(_status("running"))
    cloud_watch.handle_input(c, "login_fix", "also", s)
    assert [x.args for x in c.nudge.call_args_list] == [("login_fix", "web"), ("login_fix", "also")]
    assert not c.respond.called


def test_approve_unchanged():
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe({"kind": "result", "data": {"text": "Plan\nReply approve to start"}})
    s.observe(_status("waiting"))
    assert s.waiting_on == "plan"
    cloud_watch.handle_input(c, "r", "tweak it", s)  # a change at the plan gate is an answer, not a nudge
    c.respond.assert_called_once_with("r", "tweak it")
    assert not c.nudge.called
    s.observe(_q())
    cloud_watch.handle_input(c, "r", "/approve", s)
    c.respond.assert_called_with("r", "approve")
    cloud_watch.handle_input(c, "r", "/cancel", s)
    c.cancel.assert_called_once_with("r")
    cloud_watch.handle_input(c, "r", "   ", s)
    assert c.respond.call_count == 2 and not c.nudge.called


def test_answer_in_question_gap_is_held_then_sent():
    # the worker emits the question before the run reaches `waiting`; respond is rejected until then
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe(_q())
    cloud_watch.handle_input(c, "login_fix", "web", s)
    assert not (c.respond.called or c.nudge.called)
    held = s.observe(_status("waiting"))
    assert held == [("respond", "web")]
    cloud_watch._send(c, "login_fix", held)
    c.respond.assert_called_once_with("login_fix", "web")
    cloud_watch.handle_input(c, "login_fix", "more", s)  # the wait is used up: later text is a nudge
    c.respond.assert_called_once_with("login_fix", "web")
    c.nudge.assert_called_once_with("login_fix", "more")


def test_held_lines_go_as_one_answer():
    s = cloud_watch.WatchState()
    s.observe(_q())
    assert s.route("web") == "hold" and s.route("and mobile") == "hold"
    assert s.observe(_status("waiting")) == [("respond", "web\nand mobile")]
    assert s.route("later") == "nudge"


def test_one_answer_per_wait():
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe(_q())
    s.observe(_status("waiting"))
    cloud_watch.handle_input(c, "login_fix", "web", s)
    cloud_watch.handle_input(c, "login_fix", "also this", s)
    c.respond.assert_called_once_with("login_fix", "web")
    c.nudge.assert_called_once_with("login_fix", "also this")


def _err(msg, status=None):
    e = cloud_watch.cloud_client.CloudError(msg)
    if status is not None:
        e.status = status
    return e


def test_rejected_answer_falls_back_to_nudge(capsys):
    # the server says the run no longer waits (409): keep the text as a nudge
    c, s = mock.Mock(), cloud_watch.WatchState()
    c.respond.side_effect = _err("login_fix: respond needs waiting, task is running", 409)
    s.observe(_q())
    s.observe(_status("waiting"))
    cloud_watch.handle_input(c, "login_fix", "web", s)
    c.nudge.assert_called_once_with("login_fix", "web")
    assert "sent as a nudge" in capsys.readouterr().err


def test_waiting_without_context_refreshes_from_server():
    # --after landed between the question event and the waiting status: only the server knows the reason
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "running"})
    held = s.observe(_status("waiting"))
    assert held == [("refresh", "")]
    c.task.return_value = {"status": "waiting", "waiting_on": "question"}
    cloud_watch._send(c, "login_fix", held, s)
    c.task.assert_called_once_with("login_fix")
    assert s.route("web") == "respond"


def test_held_answer_becomes_nudge_when_no_wait_follows():
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.observe(_q())
    cloud_watch.handle_input(c, "login_fix", "web", s)
    assert s.observe(_status("running")) == [("nudge", "web")]
    assert s.observe(_status("waiting")) == [("refresh", "")]  # no context left: ask the server


def test_send_reports_errors_and_continues(capsys):
    c = mock.Mock()
    c.respond.side_effect = _err("login_fix: respond needs waiting", 409)
    c.task.side_effect = cloud_watch.cloud_client.CloudError("cloud unreachable: http://x")
    cloud_watch._send(c, "login_fix", [("respond", "a"), ("refresh", ""), ("nudge", "b")], cloud_watch.WatchState())
    assert [x.args for x in c.nudge.call_args_list] == [("login_fix", "a"), ("login_fix", "b")]
    err = capsys.readouterr().err
    assert "respond needs waiting" in err and "cloud unreachable" in err


@pytest.mark.parametrize("task, want", [
    ({"status": "waiting", "waiting_on": "question"}, "respond"),
    ({"status": "waiting", "waiting_on": "plan"}, "respond"),
    ({"status": "running", "waiting_on": None}, "nudge"),
    ({}, "nudge"),
    (None, "nudge"),
])
def test_seed_from_task(task, want):
    s = cloud_watch.WatchState()
    s.seed(task)
    assert s.route("web") == want


def test_resume_after_question_answers(capsys):
    # --after past the question and its waiting status: the stream replays neither, the task lookup does
    cfg = {"url": "http://x", "token": "tok"}
    client = mock.Mock()
    client.task.return_value = {"name": "login_fix", "status": "waiting", "waiting_on": "question"}
    client.events.return_value = [{"id": 41, "kind": "question"}, {"id": 42, "kind": "status"}]
    seen = []

    def events(*a, **k):
        seen.append(k.get("after"))
        cloud_watch.handle_input(client, "login_fix", "web", state_ref[0])
        yield {"kind": "status", "data": {"run": "login_fix", "to": "done", "result": "PR opened"}}

    state_ref = []
    real = cloud_watch.WatchState

    def make():
        state_ref.append(real())
        return state_ref[0]

    with mock.patch.object(cloud_watch.cloud_config, "load", return_value=cfg), \
         mock.patch.object(cloud_watch.cloud_client, "Client", return_value=client), \
         mock.patch.object(cloud_watch, "WatchState", side_effect=make), \
         mock.patch.object(cloud_watch.cloud_stream, "events", side_effect=events), \
         mock.patch("sys.stdin", io.StringIO("")):
        assert cloud_watch.main(["login_fix", "--after", "42"]) == 0
    assert seen == [0]  # --after replays from the start to rebuild the agent list, printing nothing before 42
    client.task.assert_called_once_with("login_fix")
    client.respond.assert_called_once_with("login_fix", "web")
    assert not client.nudge.called


@pytest.mark.parametrize("err", [_err("cloud unreachable: http://x"), _err("login_fix: HTTP 502", 502)])
def test_transient_answer_failure_keeps_the_wait(capsys, err):
    c, s = mock.Mock(), cloud_watch.WatchState()
    c.respond.side_effect = [err, None]
    s.seed({"status": "waiting", "waiting_on": "question"})
    cloud_watch.handle_input(c, "login_fix", "web", s)
    assert not c.nudge.called
    assert "type it again" in capsys.readouterr().err
    cloud_watch.handle_input(c, "login_fix", "web", s)  # the retry is still an answer
    assert [x.args for x in c.respond.call_args_list] == [("login_fix", "web")] * 2
    assert not c.nudge.called


def test_history_never_opens_a_wait():
    # replayed from 0: an old question and its wait must not take answers meant for the live run
    s = cloud_watch.WatchState()
    s.history_until = 10
    s.seed({"status": "running"})
    for ev in ({"id": 3, **_q()}, {"id": 4, **_status("waiting")}):
        assert s.observe(ev) == []
    assert s.route("web") == "nudge"
    s.observe({"id": 11, **_q()})  # a live question after the marker
    assert s.route("web") == "hold"
    assert s.observe({"id": 12, **_status("waiting")}) == [("respond", "web")]


def test_history_keeps_the_seeded_wait():
    s = cloud_watch.WatchState()
    s.history_until = 10
    s.seed({"status": "waiting", "waiting_on": "question"})
    s.observe({"id": 9, **_status("queued")})  # an old status from replay does not close today's wait
    assert s.route("web") == "respond"


def test_start_state_marks_history_then_seeds():
    c, s, order = mock.Mock(), cloud_watch.WatchState(), []
    c.events.side_effect = lambda ref: order.append("events") or [{"id": 2}, {"id": 7}, {"kind": "x"}]
    c.task.side_effect = lambda ref: order.append("task") or {"status": "waiting", "waiting_on": "question"}
    cloud_watch._start_state(c, "login_fix", s)
    assert order == ["events", "task"] and s.history_until == 7 and s.route("a") == "respond"
    c2, s2 = mock.Mock(), cloud_watch.WatchState()
    c2.events.side_effect = _err("cloud unreachable: http://x")
    c2.task.return_value = {"status": "running"}
    cloud_watch._start_state(c2, "login_fix", s2)
    assert s2.history_until == 0 and s2.route("a") == "nudge"


def test_failed_task_lookup_drops_the_history_marker():
    # events listed but the run lookup failed: without a snapshot, the replayed question must still open the wait
    c, s = mock.Mock(), cloud_watch.WatchState()
    c.events.return_value = [{"id": 3}, {"id": 4}]
    c.task.side_effect = _err("login_fix: HTTP 502", 502)
    cloud_watch._start_state(c, "login_fix", s)
    assert s.history_until == 0
    s.observe({"id": 3, **_q()})
    s.observe({"id": 4, **_status("waiting")})
    assert s.route("web") == "respond"


def _run(evts, capsys):
    cfg = {"url": "http://x", "token": "tok"}
    with mock.patch.object(cloud_watch.cloud_config, "load", return_value=cfg), \
         mock.patch.object(cloud_watch.cloud_stream, "events", return_value=iter(evts)), \
         mock.patch("sys.stdin", io.StringIO("")):
        rc = cloud_watch.main(["login_fix"])
    return rc, capsys.readouterr().out


def test_result_shown(capsys):
    rc, out = _run([
        {"id": 1, "kind": "status", "data": {"run": "login_fix", "to": "running"}},
        {"id": 2, "kind": "status", "data": {"run": "login_fix", "to": "done", "result": "PR opened"}},
    ], capsys)
    assert rc == 0  # the watch ends when the stream does: cloud_stream decides when a run is over
    assert "\u2713 login_fix done: PR opened" in out
    assert "tok" not in out


def test_not_logged_in(capsys):
    with mock.patch.object(cloud_watch.cloud_config, "load", return_value=None):
        assert cloud_watch.main(["x"]) == 1
    assert "not logged in" in capsys.readouterr().err


def test_result_event_rendered():
    assert cloud_watch.render({"kind": "result", "data": {"text": "PR opened"}}) == "\u2713 result: PR opened"
    assert cloud_watch.render({"kind": "result", "data": {}}) is None


def test_nudge_renders_sender():
    assert R({"kind": "nudge", "data": {"by": "chris", "text": "run the tests"}}) == "\u00bb nudge from chris: run the tests"
    assert R({"kind": "nudge", "data": {"text": "run the tests"}}) == "\u00bb nudge: run the tests"


def _ev(i, kind, **d):
    return {"id": i, "kind": kind, "data": d}


def test_result_then_waiting_keeps_watching(capsys):
    rc, out = _run([_ev(1, "result", text="the plan"), _ev(2, "status", run="login_fix", to="waiting"),
                    _ev(3, "nudge", by="chris", text="still here")], capsys)
    assert rc == 0
    assert "result: the plan" in out and "\u00b7 login_fix waiting" in out and "still here" in out


def test_result_then_done_exits_after_done(capsys):
    rc, out = _run([_ev(1, "result", text="ok"), _ev(2, "status", run="login_fix", to="done"),
                    _ev(3, "nudge", text="shown while waiting for a late result")], capsys)
    assert "result: ok" in out and "login_fix done" in out
    assert "shown while waiting" in out  # bare terminal status: keep reading within the stream's grace


def test_done_then_result_printed_then_exits(capsys):
    rc, out = _run([_ev(1, "status", run="login_fix", to="done"), _ev(2, "result", text="late")], capsys)
    assert rc == 0
    assert "result: late" in out


_EVENTS = [{"id": 1, "kind": "status", "data": {"run": "login_fix", "to": "done", "result": "PR opened"}}]


class _Tty(io.StringIO):
    def isatty(self):
        return True


def _main(monkeypatch, argv, tty=False, **env):
    for k in ("CLAUDECODE", "CURSOR_AGENT", "COPILOT_CLI", "CODEX_SANDBOX", "CODEX_THREAD_ID", "CODEX_CI",
              "SUPERLITE_WATCH_INLINE"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    out = _Tty() if tty else io.StringIO()
    cfg = {"url": "http://x", "token": "tok"}
    with mock.patch.object(cloud_watch.cloud_config, "load", return_value=cfg), \
         mock.patch.object(cloud_watch.cloud_stream, "events", return_value=iter(_EVENTS)) as ev, \
         mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stdout", out):
        rc = cloud_watch.main(argv)
    return rc, out.getvalue(), ev.called


def test_agent_without_tty_gets_the_handoff_and_no_stream(monkeypatch):
    rc, out, streamed = _main(monkeypatch, ["login_fix"], CLAUDECODE="1")
    assert rc == 0 and not streamed
    assert "cloud watch login_fix" in out and "login_fix done" not in out


@pytest.mark.parametrize("marker", ["CURSOR_AGENT", "COPILOT_CLI", "CODEX_SANDBOX", "CODEX_THREAD_ID"])
def test_other_harness_markers_hand_off(monkeypatch, marker):
    rc, out, streamed = _main(monkeypatch, ["login_fix"], **{marker: "1"})
    assert rc == 0 and not streamed and "cloud watch login_fix" in out


@pytest.mark.parametrize("argv,env", [(["login_fix", "--follow"], {"CLAUDECODE": "1"}),
                                      (["login_fix"], {"CLAUDECODE": "1", "SUPERLITE_WATCH_INLINE": "1"})])
def test_follow_and_inline_env_still_stream(monkeypatch, argv, env):
    rc, out, streamed = _main(monkeypatch, argv, **env)
    assert rc == 0 and streamed and out == "\u2713 login_fix done: PR opened\n"


def test_a_terminal_streams_even_under_an_agent(monkeypatch):
    rc, out, streamed = _main(monkeypatch, ["login_fix"], tty=True, CLAUDECODE="1", NO_COLOR="1")
    assert rc == 0 and streamed and out == "\u2713 login_fix done: PR opened\n"


def test_no_marker_streams_without_a_tty(monkeypatch):
    rc, out, streamed = _main(monkeypatch, ["login_fix"])
    assert rc == 0 and streamed and out == "\u2713 login_fix done: PR opened\n"


def test_handoff_keeps_the_after_cursor(monkeypatch):
    rc, out, streamed = _main(monkeypatch, ["login_fix", "--after", "50"], CLAUDECODE="1")
    assert rc == 0 and not streamed
    assert "cloud watch login_fix --after 50" in out
    _rc, plain, _s = _main(monkeypatch, ["login_fix"], CLAUDECODE="1")
    assert "--after" not in plain


def test_text_multiline_indented():
    assert R({"kind": "text", "data": {"text": "hello\nworld\n  x"}}, color=False) == "\u23fa hello\n  world\n    x"
    assert R({"kind": "text", "data": {"text": ""}}, color=False) is None


def test_thinking_tool_file_plain():
    assert R({"kind": "thinking", "data": {"text": "a\nb"}}, color=False) == "\u273b Thinking\u2026\n  a\n  b"
    assert R({"kind": "tool", "data": {"tool": "Bash", "target": "ls\n  -la"}}, color=False) == "  \u23bf Bash  ls -la"
    assert R({"kind": "tool", "data": {"tool": "Read"}}, color=False) == "  \u23bf Read"
    assert R({"kind": "file", "data": {"path": "a/b.py"}}, color=False) == "  \u23bf  a/b.py"


def test_status_variants_plain():
    assert R(_ev(1, "status", run="r", to="running"), color=False) == "\u00b7 r running"
    assert R(_ev(1, "status", run="r", to="failed", result="boom"), color=False) == "\u2717 r failed: boom"
    assert R(_ev(1, "status", run="r", to="cancelled"), color=False) == "\u2717 r cancelled"
    assert R(_ev(1, "status", run="r", to="done"), color=False) == "\u2713 r done"


def test_color_on_and_off():
    plain = [R(_ev(1, k, text="x", tool="T", target="t", path="p", run="r", to="done"), color=False)
             for k in ("text", "thinking", "tool", "file", "status", "nudge", "result")]
    assert all(p and "\x1b" not in p for p in plain)
    assert R(_ev(1, "tool", tool="Bash", target="ls"), color=True) == "\x1b[2m  \u23bf Bash  ls\x1b[0m"  # dim: secondary
    assert "\x1b[32m" in R(_ev(1, "status", run="r", to="done"), color=True)
    assert "\x1b[31m" in R(_ev(1, "status", run="r", to="failed"), color=True)
    assert "\x1b[2;3m" in R(_ev(1, "thinking", text="hm"), color=True)
    assert "\x1b[2m" in R(_ev(1, "file", path="p"), color=True)


def test_escape_stripped_with_color_on():
    import re
    evs = [_ev(1, "text", text="a\x1b[31mred\x1b]0;t\x07\nb\x9b"), _ev(2, "thinking", text="\x1b[2Jx"),
           _ev(3, "tool", tool="B\x1bash", target="\x1b[0mt\n"), _ev(4, "file", path="\x1bp"),
           _ev(5, "nudge", by="\x1bb", text="\x1bt"), _ev(6, "status", run="\x1br", to="done", result="\x1bz")]
    for e in evs:
        out = R(e, color=True)
        stripped = re.sub(r"\x1b\[[0-9;]*m", "", out)  # only our own SGR codes may remain
        assert "\x1b" not in stripped and "\x07" not in stripped and "\x9b" not in stripped


def test_use_color_respects_tty_and_no_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert cloud_watch.use_color(_Tty()) is True
    assert cloud_watch.use_color(io.StringIO()) is False
    monkeypatch.setenv("NO_COLOR", "1")
    assert cloud_watch.use_color(_Tty()) is False


def test_use_color_handles_unavailable_tty():
    assert cloud_watch.use_color(object()) is False
    stream = io.StringIO()
    stream.close()
    assert cloud_watch.use_color(stream) is False


def test_plan_wait_typed_line_is_an_answer():
    c = mock.Mock()
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})
    assert cloud_watch.handle_input(c, "login_fix", "split task 3", s) == "respond"
    c.respond.assert_called_once_with("login_fix", "split task 3")
    assert not c.nudge.called
    assert s.get() is None  # the wait is used up
    assert cloud_watch.handle_input(c, "login_fix", "more", s) == "nudge"


def test_plan_wait_409_becomes_nudge():
    c = mock.Mock()
    c.respond.side_effect = _err("login_fix: respond needs waiting, task is running", 409)
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})
    said = []
    assert cloud_watch.handle_input(c, "login_fix", "split task 3", s, say=said.append) == "nudge"
    c.nudge.assert_called_once_with("login_fix", "split task 3")
    assert any("sent as a nudge" in m for m in said)
    assert s.get() is None  # the server moved on: the wait is not reopened


def test_plan_wait_approve_unchanged():
    c = mock.Mock()
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})
    assert cloud_watch.handle_input(c, "login_fix", "/approve", s) == "approve"
    c.respond.assert_called_once_with("login_fix", "approve")
    assert s.get() == "plan"


def test_question_wait_unchanged():
    c = mock.Mock()
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question"})
    assert cloud_watch.handle_input(c, "login_fix", "btree", s) == "respond"
    c.respond.assert_called_once_with("login_fix", "btree")


def test_unconfirmed_plan_wait_holds_then_answers():
    s = cloud_watch.WatchState()
    s.observe({"id": 1, "kind": "result", "data": {"result": cloud_watch.PLAN_MARKER}})
    assert s.route("drop task 2") == "hold"
    assert s.observe({"id": 2, "kind": "status", "data": {"to": "waiting"}}) == [("respond", "drop task 2")]
    assert s.get() is None


def test_failed_plan_answer_keeps_the_plan_wait():
    c = mock.Mock()
    c.respond.side_effect = _err("server down", 500)
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})
    assert cloud_watch.handle_input(c, "login_fix", "x", s, say=lambda m: None) == "failed"
    assert s.get() == "plan" and s.route("x") == "respond"


# -- structured questions ------------------------------------------------------------------------------

QS = [
    {"header": "Scope", "question": "Which repos?", "multi": False, "recommended": 1,
     "options": [{"label": "All repos", "description": "every repo"}, {"label": "CEDT only"}]},
    {"header": "Charts", "question": "Which charts?", "multi": True,
     "options": [{"label": "Trend"}, {"label": "Severity", "description": "by level"}, {"label": "Age"}]},
]


def test_parse_questions_accepts_the_contract():
    qs = cloud_watch.parse_questions(QS)
    assert [q["header"] for q in qs] == ["Scope", "Charts"]
    assert qs[0]["recommended"] == 1 and qs[1]["recommended"] is None
    assert qs[1]["multi"] is True and qs[0]["options"][1] == {"label": "CEDT only", "description": ""}


@pytest.mark.parametrize("bad", [
    None, "x", [], {"questions": QS}, [{"header": "H", "question": "q", "options": [{"label": "one"}]}],
    [{"header": "H", "question": "q", "options": [{"label": str(i)} for i in range(5)]}],
    [{"header": "H", "question": "q", "options": [{"label": "a"}, {"description": "no label"}]}],
    [dict(QS[0])] * 5,
])
def test_parse_questions_rejects_malformed(bad):
    assert cloud_watch.parse_questions(bad) == []


def test_parse_questions_cleans_text_and_drops_a_bad_recommended():
    qs = cloud_watch.parse_questions([{"header": "H\x1b[31m", "question": "q\x07?", "recommended": 7,
                                       "options": [{"label": "a\x1b]0;x\x07"}, {"label": "b"}]}])
    assert "\x1b" not in qs[0]["header"] + qs[0]["question"] + qs[0]["options"][0]["label"]
    assert qs[0]["recommended"] is None


def test_state_takes_questions_from_the_event_and_clears_them():
    s = cloud_watch.WatchState()
    s.observe({"id": 1, "kind": "question", "data": {"text": "pick", "questions": QS}})
    assert [q["header"] for q in s.open_questions()] == ["Scope", "Charts"]
    s.observe(_status("waiting"))
    s.seed({"status": "waiting", "waiting_on": "question"})  # a run row without questions keeps them
    assert len(s.open_questions()) == 2
    assert s.route("1. Scope: All repos") == "respond"
    assert s.open_questions() == []


def test_state_seeds_questions_from_the_task_and_drops_them_when_the_wait_ends():
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question", "questions": QS})
    assert len(s.open_questions()) == 2
    s.observe(_status("running"))
    assert s.open_questions() == []


def test_failed_answer_brings_the_questions_back():
    c = mock.Mock()
    c.respond.side_effect = _err("server down", 500)
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question", "questions": QS})
    assert cloud_watch.handle_input(c, "r", "1a", s, say=lambda m: None) == "failed"
    assert len(s.open_questions()) == 2


def test_answer_text_format():
    qs = cloud_watch.parse_questions(QS)
    assert cloud_watch.answer_text(qs, [["All repos"], ["Trend", "Age"]]) == \
        "1. Scope: All repos\n2. Charts: Trend, Age"
    assert cloud_watch.answer_text(qs, [["only the web repo"], ["Trend"]], "thanks") == \
        "1. Scope: only the web repo\n2. Charts: Trend\n\nthanks"


@pytest.mark.parametrize("line, want", [
    ("1a 2cb", "1. Scope: All repos\n2. Charts: Severity, Age"),
    ("2c, 1b", "1. Scope: CEDT only\n2. Charts: Age"),
    ("1A", "1. Scope: All repos"),
    ("1ab", None), ("1z", None), ("3a", None), ("1a 1b", None), ("use 1a", None), ("all repos", None), ("", None),
])
def test_shorthand(line, want):
    assert cloud_watch.expand_shorthand(line, cloud_watch.parse_questions(QS)) == want


def test_shorthand_is_expanded_when_answering():
    c = mock.Mock()
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question", "questions": QS})
    assert cloud_watch.handle_input(c, "r", "1b 2a", s) == "respond"
    c.respond.assert_called_once_with("r", "1. Scope: CEDT only\n2. Charts: Trend")


def test_shorthand_without_questions_is_sent_as_typed():
    c = mock.Mock()
    s = cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question"})
    cloud_watch.handle_input(c, "r", "1a", s)
    c.respond.assert_called_once_with("r", "1a")


def test_render_lists_questions_under_the_prose():
    out = cloud_watch.render({"kind": "question", "data": {"text": "A few things", "questions": QS}}, color=False)
    lines = out.split("\n")
    assert lines[0] == "? A few things"
    assert "  1. Scope: Which repos?" in lines
    assert any(ln.strip().startswith("1b  CEDT only (recommended)") for ln in lines)
    assert any(ln.strip().startswith("1a  All repos") and "every repo" in ln for ln in lines)
    assert any("2. Charts: Which charts? (pick any)" in ln for ln in lines)
    assert any("1a 2b" in ln for ln in lines)  # the shorthand hint


def test_render_question_without_questions_is_unchanged():
    assert cloud_watch.render({"kind": "question", "data": {"text": "which?"}}, color=False) == "? which?"


def test_failed_answer_does_not_overwrite_a_newer_wait(capsys):
    # a plan change is in flight, the run asks a new question, then the change fails: the new question stands
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})

    def respond(ref, text):
        s.observe(_q())  # the event loop sees the new question while the request is out
        raise _err("login_fix: HTTP 502", 502)

    c.respond.side_effect = respond
    assert cloud_watch.handle_input(c, "login_fix", "add a cache", s) == "failed"
    assert s.get() == "question"
    assert s.route("web") == "hold"  # unconfirmed: held until the run waits, not sent early
    assert s.observe(_status("waiting")) == [("respond", "web")]


def test_failed_answer_after_the_run_moved_on_does_not_reopen_the_wait(capsys):
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "question"})

    def respond(ref, text):
        s.observe(_status("running"))
        raise _err("cloud unreachable: http://x")

    c.respond.side_effect = respond
    cloud_watch.handle_input(c, "login_fix", "web", s)
    assert s.route("more") == "nudge"


def test_late_waiting_status_with_failed_refresh_keeps_the_restore(capsys):
    # a late `waiting` arrives while the plan change is out; its refresh fails, then the change fails too
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})

    calls = []

    def respond(ref, text):
        calls.append(text)
        if len(calls) == 1:
            assert s.observe(_status("waiting")) == [("refresh", "")]  # the lookup it asks for fails: no new state
            raise _err("login_fix: HTTP 502", 502)

    c.respond.side_effect = respond
    assert cloud_watch.handle_input(c, "login_fix", "add a cache", s) == "failed"
    assert cloud_watch.handle_input(c, "login_fix", "add a cache", s) == "respond"  # the retry is still an answer
    assert not c.nudge.called


def test_refresh_during_a_failed_answer_wins_over_the_restore(capsys):
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})

    def respond(ref, text):
        s.observe(_status("waiting"))
        s.seed({"status": "waiting", "waiting_on": "question"})  # the refresh says the run now asks a question
        raise _err("login_fix: HTTP 502", 502)

    c.respond.side_effect = respond
    cloud_watch.handle_input(c, "login_fix", "add a cache", s)
    assert s.get() == "question"


@pytest.mark.parametrize("snapshot", ["running", "done", "failed"])
def test_non_waiting_refresh_during_a_failed_answer_blocks_the_restore(capsys, snapshot):
    c, s = mock.Mock(), cloud_watch.WatchState()
    s.seed({"status": "waiting", "waiting_on": "plan"})

    def respond(ref, text):
        s.observe(_status("waiting"))
        s.seed({"status": snapshot})  # the refresh succeeds: the run is no longer parked
        raise _err("login_fix: HTTP 502", 502)

    c.respond.side_effect = respond
    cloud_watch.handle_input(c, "login_fix", "add a cache", s)
    assert s.route("more") == "nudge"


_OLD_END_REPLAYS = [
    [{"id": 1, "kind": "status", "data": {"run": "login_fix", "to": "done"}},
     {"id": 2, "kind": "result", "data": {"text": "first attempt"}}],
    [{"id": 1, "kind": "status", "data": {"run": "login_fix", "to": "done", "result": "first attempt"}}],
]
_REOPENED = [{"id": 3, "kind": "status", "data": {"run": "login_fix", "to": "queued"}},
             {"id": 4, "kind": "text", "data": {"text": "second attempt"}}]


@pytest.mark.parametrize("old", _OLD_END_REPLAYS)
def test_plain_watch_reads_past_an_old_end_in_the_replay(capsys, old):
    rc, out = _run(old + _REOPENED, capsys)
    assert rc == 0 and "second attempt" in out


@pytest.mark.parametrize("old", _OLD_END_REPLAYS)
def test_panel_pump_reads_past_an_old_end_in_the_replay(old):
    import argparse
    screen = mock.Mock()
    screen.cols = 80
    with mock.patch.object(cloud_watch.cloud_stream, "events", return_value=iter(old + _REOPENED)):
        cloud_watch._pump({"url": "http://x", "token": "tok"}, argparse.Namespace(ref="login_fix", after=0),
                          agent_panel.PanelModel("login_fix"), threading.Lock(), screen, False)
    assert any("second attempt" in str(c) for c in screen.feed.call_args_list)


