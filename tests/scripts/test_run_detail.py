import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import cloud_client  # noqa: E402
import cloud_watch  # noqa: E402
import feed_scroll  # noqa: E402
import run_detail  # noqa: E402
from run_detail import Detail  # noqa: E402
import pytest  # noqa: E402


def err(status, msg="boom"):
    e = cloud_client.CloudError(msg)
    e.status = status
    return e


class Prov:
    def __init__(self, task=None, events=None):
        self._task = task or {}
        self._events = events or []
        self.calls = []
        self.fail = None

    def _do(self, *a):
        self.calls.append(a)
        if self.fail:
            raise self.fail

    def task(self, ref):
        return self._task

    def events(self, ref, after=0):
        return [e for e in self._events if e["id"] > after]

    def nudge(self, ref, text):
        self._do("nudge", ref, text)
        return getattr(self, "nudge_status", None)

    def respond(self, ref, text):
        self._do("respond", ref, text)

    def cancel(self, ref):
        self._do("cancel", ref)


def mkrun(status="running", waiting_on=None, name="migrate-db-index", **kw):
    r = {"name": name, "ref": "r1", "status": status, "waiting_on": waiting_on,
         "started_by": "human"}
    r.update(kw)
    return r


def det(status="running", waiting_on=None, **kw):
    run = mkrun(status, waiting_on, **kw)
    p = Prov(task={"status": status, "waiting_on": waiting_on})
    d = Detail(p, run)
    d.start()
    return d, p


def test_prompt_kinds():
    assert det("waiting", "question")[0].prompt() == "answer› "
    assert det("waiting", "plan")[0].prompt() == "approve?› "
    assert det("running")[0].prompt() == "nudge› "
    assert det("done")[0].prompt() == "reopen› "
    assert det("failed")[0].prompt() == "reopen› "
    assert det("cancelled")[0].prompt() == "run ended"


def test_nudge():
    d, p = det()
    assert d.submit("hurry up") == "→ queued · delivers when the agent next reads input"
    assert p.calls == [("nudge", "r1", "hurry up")]


def test_nudge_status_from_the_server():
    d, p = det()
    p.nudge_status = "delivered"
    assert d.submit("hurry up") == "→ delivered"
    p.nudge_status = "unsupported"
    assert d.submit("again") == "✗ not delivered: this agent takes no nudges"


def test_answer():
    d, p = det("waiting", "question")
    assert d.submit("use btree") == "→ answered"
    assert p.calls == [("respond", "r1", "use btree")]


def test_approve():
    d, p = det("waiting", "plan")
    assert d.submit("/approve") == "→ approved"
    assert p.calls == [("respond", "r1", "approve")]


def test_plan_wait_typed_line_is_sent_as_a_change():
    d, p = det("waiting", "plan")
    assert d.submit("split task 3") == "→ sent as a change"
    assert p.calls == [("respond", "r1", "split task 3")]
    assert d.run["waiting_on"] is None


def test_failed_change_at_a_plan_gate_keeps_the_approve_box():
    d, p = det("waiting", "plan")
    p.fail = err(500, "server down")
    assert d.submit("split task 3").startswith("✗")
    assert d.mode() == "approve"


def test_change_at_a_plan_gate_the_run_left_says_it_went_as_a_nudge():
    # the server no longer waits (409): the text goes as a nudge and the box says so, since a parked run's nudges wait
    d, p = det("waiting", "plan")
    real = p.respond

    def respond(ref, text):
        p.calls.append(("respond", ref, text))
        raise err(409, "respond needs waiting, task is running")
    p.respond = respond
    msg = d.submit("split task 3")
    assert "nudge" in msg and msg.startswith("→")
    assert p.calls == [("respond", "r1", "split task 3"), ("nudge", "r1", "split task 3")]
    assert d.state.get() is None  # the wait is not reopened
    p.respond = real


def test_eviction_counts_the_dropped_feed_lines(monkeypatch):
    import run_detail
    monkeypatch.setattr(run_detail, "MAX_EVENTS", 3)
    d, _ = det()
    for i in range(5):
        d.on_event({"id": 100 + i, "kind": "text", "data": {"text": f"m{i}\nsecond"}})
    dropped, lines = d.feed()  # a markdown message is one feed line, wrapped to rows by feed_scroll
    assert dropped == 2 and str(lines[0]) == "⏺ m2\n  second" and len(lines) == 3
    assert feed_scroll.build(dropped, lines, 80)[0][:2] == ["⏺ m2", "  second"]


def test_feed_is_one_item_per_event_and_eviction_counts_events(monkeypatch):
    import run_detail
    monkeypatch.setattr(run_detail, "MAX_EVENTS", 4)
    d, _ = det()
    for i in range(6):
        d.on_event({"id": 100 + i, "kind": "tool", "data": {"tool": "Bash", "target": str(i)}})
    dropped, lines = d.feed()
    assert dropped == 2 and len(lines) == 4
    assert feed_scroll.build(dropped, lines, 80)[0] == ["  ⎿ 4 tool calls (Bash ×4)"]
    d.verbose = True
    assert feed_scroll.build(*d.feed(), 80)[0] == [f"  ⎿ Bash  {i}" for i in range(2, 6)]


def test_an_answer_sent_here_shows_on_the_turn_rule():
    d, _ = det("waiting", "question")
    d.on_event({"id": 50, "kind": "status", "data": {"to": "waiting"}})
    assert d.submit("btree") == "→ answered"
    d.on_event({"id": 51, "kind": "status", "data": {"to": "queued"}})
    rows = feed_scroll.build(*d.feed(), 60)[0]
    assert any(r.startswith("──── you answered: btree · ") for r in rows)


def test_cancel_asks():
    d, p = det(name="swarm-lint")
    msg = d.submit("/cancel")
    assert msg == "⊘ cancel swarm-lint? this stops the run for everyone · y cancel · N keep"
    assert p.calls == []


def test_cancel_needs_y():
    d, p = det()
    d.submit("/cancel")
    assert d.confirm("n") == "kept running"
    assert p.calls == []
    d.submit("/cancel")
    assert d.confirm("\r") == "kept running"
    assert d.confirm("y") == ""  # nothing pending any more
    assert p.calls == []
    d.submit("/cancel")
    assert d.confirm("y") == "⊘ cancel sent"
    assert p.calls == [("cancel", "r1")]


def test_401():
    d, p = det()
    p.fail = err(401)
    assert d.submit("hi") == "⚿ login expired · run /superlite:factory login"
    p.fail = err(500, "server down")
    assert d.submit("hi") == "✗ server down"
    p.fail = err(409, "run ended")
    d.submit("/cancel")
    assert d.confirm("y") == "✗ run ended"


def test_handle_input_is_the_router(monkeypatch):
    seen = []

    def spy(client, ref, line, state=None, say=None):
        seen.append((client, ref, line, state, say))
        return "nudge"

    monkeypatch.setattr(cloud_watch, "handle_input", spy)
    d, p = det()
    assert d.submit("hello").startswith("→ queued")
    assert seen[0][:3] == (p, "r1", "hello")
    assert isinstance(seen[0][3], cloud_watch.WatchState)
    assert p.calls == []  # the spy replaced the sending
    d.submit("/cancel")
    d.confirm("y")
    assert seen[-1][2] == "/cancel"


def test_cancelled_rejects_input():
    d, p = det("cancelled")
    assert d.ended() and d.mode() == "ended"
    assert d.submit("hello") == "run ended"
    assert d.submit("/cancel") == "run ended"
    assert p.calls == []


@pytest.mark.parametrize("status", ["done", "failed"])
def test_reopen_a_done_or_failed_run(status):
    d, p = det(status)
    d.on_event({"id": 40, "kind": "status", "data": {"run": "x", "to": status}})  # how the run ended, in its feed
    assert d.ended() and d.mode() == "reopen"
    p.nudge_status = "reopened"
    assert d.submit("  fix the flaky test  ") == "→ reopened"
    assert p.calls == [("nudge", "r1", "fix the flaky test")]
    assert d.run["status"] == "queued" and not d.ended() and d.mode() == "nudge"
    # the server's queued status opens a new turn, labelled with what was sent
    d.on_event({"id": 50, "kind": "status", "data": {"run": "x", "to": "queued"}})
    assert any("you reopened: fix the flaky test" in str(i) for i in d.feed_lines())


def test_reopen_rejects_cancel_and_blank():
    d, p = det("done")
    assert d.submit("/cancel") == "run ended"
    assert d.submit("   ") == ""
    assert p.calls == [] and d.run["status"] == "done"


def test_reopen_on_an_older_cloud():
    d, p = det("failed")
    p.fail = err(409, "migrate-db-index has ended")
    assert d.submit("again") == "✗ this cloud can't reopen runs yet"
    assert d.run["status"] == "failed" and d.mode() == "reopen"


def test_reopen_of_a_run_already_live_again_is_a_delivered_nudge():
    """Review: a 2xx other than "reopened" means another client reopened it first; the line was delivered."""
    d, p = det("done")
    p.nudge_status = "queued"
    assert d.submit("again") == "→ queued · delivers when the agent next reads input"
    assert d.run["status"] == "queued" and d.mode() == "nudge"


@pytest.mark.parametrize("msg", ["name in use", "migrate-db-index was cancelled; cancelled runs are final"])
def test_reopen_refusal_shown_as_given(msg):
    d, p = det("done")
    p.fail = err(409, msg)
    assert d.submit("again") == f"✗ {msg}"
    assert d.run["status"] == "done"


def test_reopen_login_expired():
    d, p = det("done")
    p.fail = err(401)
    assert d.submit("again") == run_detail.LOGIN_EXPIRED


def test_ended_by_event():
    d, p = det()
    d.on_event({"id": 9, "kind": "status", "data": {"run": "x", "to": "cancelled"}})
    assert d.ended() and d.submit("x") == "run ended"
    d2, _ = det()
    d2.on_event({"id": 9, "kind": "status", "data": {"run": "x", "to": "done"}})
    assert d2.ended() and d2.mode() == "reopen"


def test_held_answer_sent_on_waiting():
    d, p = det()
    d.on_event({"id": 5, "kind": "question", "data": {"text": "which?"}})
    assert d.prompt() == "answer› "
    assert "held" in d.submit("btree")
    assert p.calls == []
    d.on_event({"id": 6, "kind": "status", "data": {"to": "waiting"}})
    assert p.calls == [("respond", "r1", "btree")]


def test_feed_render():
    evs = [{"id": 1, "kind": "text", "data": {"text": "hello\nworld"}},
           {"id": 2, "kind": "tool", "data": {"tool": "Read", "target": "a.py"}}]
    p = Prov(task={"status": "running"}, events=evs)
    d = Detail(p, mkrun())
    d.start()
    d.on_event({"id": 3, "kind": "nudge", "data": {"text": "go"}})
    lines = d.feed_lines()
    assert feed_scroll.build(0, lines, 80)[0][:2] == ["⏺ hello", "  world"]
    assert "  ⎿ Read  a.py" in feed_scroll.build(0, lines, 80)[0]
    assert lines[-1] == "» nudge: go"
    assert not any("\x1b" in ln for ln in lines)
    assert any("\x1b" in ln for ln in d.feed_lines(color=True))


def test_header():
    d, _ = det("waiting", "question")
    assert d.header(2, 6, {}) == "← ? answer? migrate-db-index · waiting (question) · human   [2/6]"
    assert d.header(2, 6, {"compact": True}).startswith("← ? migrate-db-index")
    assert "answer?" not in d.header(2, 6, {"compact": True})
    assert d.header(1, 1, {"ascii": True}).startswith("<- ")
    plan, _ = det("waiting", "plan")
    assert "▤ approve?" in plan.header(1, 1, {})


def test_concurrent_events_and_feed():
    import threading
    d, _ = det()

    def pump():
        for i in range(200):
            d.on_event({"id": 100 + i, "kind": "text", "data": {"text": f"t{i}"}})

    t = threading.Thread(target=pump)
    t.start()
    for _ in range(50):
        d.feed_lines()
    t.join()
    assert len(d.feed_lines()) == 200


def test_start_accepts_an_iterator_of_events():
    class P(Prov):
        def events(self, ref, after=0):
            return iter([{"id": 3, "kind": "x", "data": {}}, {"id": 7, "kind": "x", "data": {}}])

    d = Detail(P(task={"status": "running"}), mkrun())
    d.start()
    d._done.wait(2)
    assert d.state.history_until == 0  # no boundary: the replay sets the wait
    assert len(d.feed_lines()) >= 0 and len(d._events) == 2


def test_start_does_not_block_on_a_live_stream(monkeypatch):
    import threading
    import time

    import run_detail
    monkeypatch.setattr(run_detail, "HISTORY_WAIT_S", 0.05)
    gate = threading.Event()

    class P(Prov):
        def last_event_id(self):
            return 7

        def events(self, ref, after=0):
            yield {"id": 3, "kind": "x", "data": {}}
            yield {"id": 7, "kind": "x", "data": {}}
            gate.wait(5)  # a live stream: nothing more until the run moves
            yield {"id": 8, "kind": "x", "data": {}}

    d = Detail(P(task={"status": "running"}), mkrun())
    t0 = time.monotonic()
    d.start()
    assert time.monotonic() - t0 < 2
    assert d.state.history_until == 7 and len(d._events) == 2
    d.on_event({"id": 9, "kind": "x", "data": {}})  # input and live events still flow
    d.close()
    gate.set()
    d._done.wait(2)
    assert len(d._events) == 3 and d._done.is_set()  # the cancelled worker added nothing


def _gapped(monkeypatch, gate):
    import run_detail
    monkeypatch.setattr(run_detail, "HISTORY_WAIT_S", 0.05)

    class P(Prov):
        def last_event_id(self):
            return 3

        def events(self, ref, after=0):
            yield {"id": 3, "kind": "x", "data": {}}
            gate.wait(5)  # a quiet gap past the live edge
            yield {"id": 8, "kind": "question", "data": {"text": "which db?"}}
            yield {"id": 9, "kind": "status", "data": {"to": "waiting"}}
    return P


def test_live_events_keep_flowing_without_a_workspace_stream(monkeypatch):
    """Regression (Copilot 4922809118): on the polling fallback the per-run stream feeds the detail past a gap."""
    import time
    gate = __import__("threading").Event()
    d = Detail(_gapped(monkeypatch, gate)(task={"status": "running"}), mkrun())
    d.start()
    time.sleep(0.3)
    gate.set()
    d._done.wait(2)
    assert [e["id"] for e in d._events] == [3, 8, 9]
    assert d.mode() == "answer"  # routed through on_event: the question opened a wait
    d.close()


def test_live_events_keep_flowing_beside_a_workspace_stream(monkeypatch):
    """The workspace stream carries only status events: the per-run stream still feeds the detail live."""
    import time
    gate = __import__("threading").Event()
    P = _gapped(monkeypatch, gate)
    P.workspace_events = lambda self, after=0: iter(())
    d = Detail(P(task={"status": "running"}), mkrun())
    d.start()
    time.sleep(0.3)
    gate.set()
    d._done.wait(2)
    assert [e["id"] for e in d._events] == [3, 8, 9]
    d.on_event({"id": 9, "kind": "status", "data": {"to": "waiting"}})  # the workspace copy
    assert [e["id"] for e in d._events] == [3, 8, 9] and d.mode() == "answer"
    d.close()


def test_sync_settles_the_wait_state_from_a_polled_row():
    d, p = det("running")
    assert d.mode() == "nudge"
    d.sync(mkrun("waiting", "question"))
    assert d.state.get() == "question" and d.mode() == "answer"
    d.submit("blue")
    assert p.calls[-1] == ("respond", "r1", "blue")
    d2, _ = det("waiting", "plan")
    d2.sync(mkrun("running"))
    assert d2.mode() == "nudge" and d2.state.get() is None


def _raced(workspace):
    """A question and its waiting status land right after task(): the per-run stream has them with no gap."""
    class P(Prov):
        def last_event_id(self):
            return 7  # the boundary, taken before the task snapshot

        def events(self, ref, after=0):
            yield from ({"id": i, "kind": "x", "data": {}} for i in (3, 7))
            yield {"id": 8, "kind": "question", "data": {"text": "which db?"}}
            yield {"id": 9, "kind": "status", "data": {"to": "waiting"}}
    if workspace:
        P.workspace_events = lambda self, after=0: iter(())
    return P(task={"status": "running"})


def test_events_after_the_boundary_are_live_with_a_workspace_stream():
    """Regression (Copilot 4923320570): a racing question opens the wait; its workspace copies change nothing."""
    p = _raced(workspace=True)
    d = Detail(p, mkrun())
    d.start()
    d._done.wait(2)
    assert d.state.history_until == 7
    d.on_event({"id": 8, "kind": "question", "data": {"text": "which db?"}})
    d.on_event({"id": 9, "kind": "status", "data": {"to": "waiting"}})
    assert d.mode() == "answer"
    assert d.submit("btree") == "→ answered"
    assert p.calls == [("respond", "r1", "btree")]
    assert [e["id"] for e in d._events] == [3, 7, 8, 9]


def test_events_after_the_boundary_are_live_without_a_workspace_stream():
    p = _raced(workspace=False)
    d = Detail(p, mkrun())
    d.start()
    d._done.wait(2)
    assert d.state.history_until == 7 and d.mode() == "answer"
    assert d.submit("btree") == "→ answered"
    assert p.calls == [("respond", "r1", "btree")]


def test_held_answer_that_fails_keeps_the_wait_for_a_retry():
    """Regression (Copilot 4923320636): a failed held answer is retried as an answer, not a nudge."""
    d, p = det()
    d.on_event({"id": 5, "kind": "question", "data": {"text": "which?"}})
    d.submit("btree")
    p.fail = err(500, "server down")
    d.on_event({"id": 6, "kind": "status", "data": {"to": "waiting"}})
    assert d.mode() == "answer"
    assert any("server down" in ln for ln in d.feed_lines())
    p.fail = None
    assert d.submit("btree") == "→ answered"
    assert p.calls[-1] == ("respond", "r1", "btree")


def test_held_answer_the_server_no_longer_waits_for_becomes_a_nudge():
    class P(Prov):
        def respond(self, ref, text):
            self.calls.append(("respond", ref, text))
            raise err(409, "not waiting")

    p = P(task={"status": "running"})
    d = Detail(p, mkrun())
    d.start()
    d.on_event({"id": 5, "kind": "question", "data": {"text": "which?"}})
    d.submit("btree")
    d.on_event({"id": 6, "kind": "status", "data": {"to": "waiting"}})
    assert p.calls == [("respond", "r1", "btree"), ("nudge", "r1", "btree")]


def test_no_boundary_beside_a_workspace_stream_only_shows_history_once():
    class P(Prov):
        workspace_events = lambda self, after=0: iter(())  # noqa: E731

        def events(self, ref, after=0):
            yield {"id": 3, "kind": "question", "data": {"text": "which?"}}
            yield {"id": 4, "kind": "status", "data": {"to": "waiting"}}

    d = Detail(P(task={"status": "running"}), mkrun())
    d.start()
    d._done.wait(2)
    assert d.state.get() is None  # shown, not observed: the workspace copy does that
    d.on_event({"id": 3, "kind": "question", "data": {"text": "which?"}})
    assert d.mode() == "answer" and [e["id"] for e in d._events] == [3, 4]


def test_401_on_an_answer_shows_login_expired():
    """A 401 through the watch answer path still reads as login expired, held or typed, and keeps the wait."""
    d, p = det()
    d.on_event({"id": 5, "kind": "question", "data": {"text": "which?"}})
    d.submit("btree")
    p.fail = err(401)
    d.on_event({"id": 6, "kind": "status", "data": {"to": "waiting"}})
    assert d.feed_lines()[-1] == "⚿ login expired · run /superlite:factory login"
    assert d.mode() == "answer"
    assert d.submit("btree") == "⚿ login expired · run /superlite:factory login"
    assert d.mode() == "answer"


import pytest  # noqa: E402


@pytest.mark.parametrize("alias", ["succeeded", "completed", "success", "error", "canceled"])
def test_list_terminal_aliases_end_detail(alias):
    d, p = det(alias)
    assert d.ended()
    assert d.mode() == ("ended" if alias == "canceled" else "reopen")
    d2, _ = det()
    d2.on_event({"id": 9, "kind": "status", "data": {"run": "x", "to": alias}})
    assert d2.ended() and d2.mode() == ("ended" if alias == "canceled" else "reopen")
    d3, _ = det()
    d3.sync(mkrun(alias))
    assert d3.ended()


def test_reply_after_an_answer_reaches_the_feed_beside_a_status_only_workspace_stream():
    """Regression: /api/events carries only status events, so a resumed run's new reply (text, question, result)
    must come from the per-run stream. Ids are the live defect_dashboard_on sequence after a POST /respond."""
    reply = "Here are the four questions again, shorter"

    class P(Prov):
        workspace_events = lambda self, after=0: iter(())  # noqa: E731

        def last_event_id(self):
            return 229

        def events(self, ref, after=0):
            yield {"id": 217, "kind": "text", "data": {"text": "old reply"}}
            yield {"id": 230, "kind": "status", "data": {"to": "queued"}}
            yield {"id": 231, "kind": "status", "data": {"to": "running"}}
            yield {"id": 232, "kind": "text", "data": {"text": reply}}
            yield {"id": 233, "kind": "question", "data": {"text": reply, "questions": None}}
            yield {"id": 234, "kind": "result", "data": {"text": reply}}
            yield {"id": 235, "kind": "status", "data": {"to": "waiting"}}

    p = P(task={"status": "waiting", "waiting_on": "question"})
    d = Detail(p, mkrun("waiting", "question"))
    d.start()
    d._done.wait(2)
    for i, to in ((230, "queued"), (231, "running"), (235, "waiting")):  # the workspace copies: status only
        d.on_event({"id": i, "kind": "status", "data": {"to": to}})
    lines = d.feed_lines()
    assert any(reply in ln and ln.startswith("\u23fa") for ln in lines)
    assert sum(reply in ln for ln in lines) == 1  # the question and result repeat it: shown once (reply_echo)
    assert "? waiting on your answer" in lines
    assert [e["id"] for e in d._events] == [217, 230, 231, 232, 233, 234, 235]
    assert d.mode() == "answer" and d.submit("btree") == "→ answered"
    assert p.calls == [("respond", "r1", "btree")]


def test_a_question_older_than_an_applied_waiting_status_is_shown_but_not_reopened():
    """The workspace copy of `waiting` can beat the per-run question: the late question must not reset the wait."""
    d, p = det()
    d.on_event({"id": 9, "kind": "status", "data": {"to": "waiting"}})
    d.state.seed({"status": "waiting", "waiting_on": "question"})
    d.on_event({"id": 8, "kind": "question", "data": {"text": "which db?"}})
    assert any("which db?" in ln for ln in d.feed_lines())
    assert d.submit("btree") == "→ answered"


SANDBOX_ERR = '{"msg":"exec container process `/usr/bin/claude`: Exec format error","level":"error"}'


def _notes(d):
    return [i for i in d.feed_lines() if "Exec format error" in str(i) or "can't reopen" in str(i)]


def test_failed_status_puts_the_error_on_the_feed():
    d, p = det("queued")
    p._task = {"status": "failed", "error": SANDBOX_ERR}
    d.on_event({"id": 60, "kind": "status", "data": {"run": "x", "to": "failed"}})
    for _ in range(100):
        if any("Exec format" in str(i) for i in d.feed_lines()):
            break
        time.sleep(0.01)
    lines = [str(i) for i in d.feed_lines()]
    assert any("✗ exec container process `/usr/bin/claude`: Exec format error" in ln for ln in lines)
    assert not any('"level"' in ln for ln in lines)  # the JSON wrapper is dropped


def test_opening_a_failed_run_shows_its_error_under_the_history():
    run = mkrun("failed")
    p = Prov(task={"status": "failed", "error": "boom: out of disk"},
             events=[{"id": 1, "kind": "text", "data": {"text": "working"}}])
    p.last_event_id = lambda: 5
    d = Detail(p, run)
    d.start()
    d._done.wait(2)
    lines = [str(i) for i in d.feed_lines()]
    at = next(k for k, ln in enumerate(lines) if "boom: out of disk" in ln)
    assert any("working" in ln for ln in lines[:at])


def test_failed_status_without_an_error_adds_nothing():
    d, p = det("queued")
    n = len(d.feed_lines())
    p._task = {"status": "failed"}
    d.on_event({"id": 60, "kind": "status", "data": {"run": "x", "to": "failed"}})
    time.sleep(0.1)
    assert not any("✗ " in str(i) and "failed" not in str(i) for i in d.feed_lines()[n:])


def test_refused_reopen_stays_on_the_feed():
    d, p = det("failed")
    p.fail = err(409, "migrate-db-index has ended")
    d.submit("again")
    assert any("this cloud can't reopen runs yet" in str(i) for i in d.feed_lines())


class _Reopenable(Prov):
    """A per-run stream that, like the cloud's, ends at a terminal status; after a reopen it carries the reply."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.follows = []
        self.log = [{"id": 1, "kind": "text", "data": {"text": "first try"}},
                    {"id": 2, "kind": "status", "data": {"to": "failed"}}]

    def last_event_id(self):
        return 2

    def events(self, ref, after=0):
        self.follows.append(after)
        return iter([e for e in self.log if e["id"] > after])


def _wait_for(d, text):
    for _ in range(200):
        if any(text in str(i) for i in d.feed_lines()):
            return True
        time.sleep(0.01)
    return False


def test_reopen_here_follows_the_run_stream_again():
    p = _Reopenable(task={"status": "failed"})
    p.nudge_status = "reopened"
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "text", "data": {"text": "the build broke on T2"}}]
    assert d.submit("why did it fail?") == "→ reopened"
    assert _wait_for(d, "the build broke on T2")
    assert p.follows == [0, 2]  # history, then from the newest id shown


def test_reopen_elsewhere_follows_the_run_stream_on_its_status():
    p = _Reopenable(task={"status": "failed"})
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "text", "data": {"text": "picked it back up"}}]
    d.on_event({"id": 3, "kind": "status", "data": {"to": "queued"}})  # the workspace copy
    assert _wait_for(d, "picked it back up")
    d._done.wait(2)
    d.on_event({"id": 5, "kind": "status", "data": {"to": "running"}})  # not from an ended status: no new follow
    time.sleep(0.05)
    assert p.follows == [0, 2]  # from the run stream's own cursor; the workspace copy of #3 is dropped by id


def test_reopen_seen_only_in_a_reloaded_row_follows_the_run_stream():
    """A reopen picked up by a snapshot reload (stream drop or poll) moves the status without the queued event."""
    p = _Reopenable(task={"status": "failed"})
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "text", "data": {"text": "back from a reload"}}]
    d.sync({"status": "queued", "waiting_on": None})
    assert _wait_for(d, "back from a reload")
    assert p.follows == [0, 2]


class _SlowHistory(_Reopenable):
    """The first replay blocks until released, like a long history still streaming in."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.gate = threading.Event()

    def events(self, ref, after=0):
        it = super().events(ref, after)
        if after == 0:
            self.gate.wait(5)
        return it


def test_reopen_before_history_finishes_follows_once_it_does():
    p = _SlowHistory(task={"status": "failed"})
    p.nudge_status = "reopened"
    d = Detail(p, mkrun("failed"))
    d.start()  # returns after HISTORY_WAIT_S with the replay still blocked
    assert not d._done.is_set()
    assert d.submit("try again") == "→ reopened"
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "text", "data": {"text": "after the slow history"}}]
    p.gate.set()
    assert _wait_for(d, "after the slow history")
    assert p.follows[0] == 0 and len(p.follows) == 2


class _BrokenFollow(_Reopenable):
    def events(self, ref, after=0):
        if after:
            self.follows.append(after)
            raise OSError("connection reset")
        return super().events(ref, after)


def test_a_follow_that_fails_ends_cleanly(monkeypatch):
    crashes = []
    monkeypatch.setattr(threading, "excepthook", lambda args: crashes.append(args.exc_type))
    p = _BrokenFollow(task={"status": "failed"})
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    d.on_event({"id": 3, "kind": "status", "data": {"to": "queued"}})
    for _ in range(200):
        if len(p.follows) == 2 and d._done.is_set():
            break
        time.sleep(0.01)
    time.sleep(0.05)
    assert p.follows == [0, 2] and d._done.is_set()
    assert crashes == []  # the provider's OSError was caught, not a TypeError from the except clause


class _EchoingProv(Prov):
    """The server's queued status reaches the detail before the request returns, as a fast follower can deliver it."""
    def __init__(self, d_box, **kw):
        super().__init__(**kw)
        self.d_box = d_box

    def nudge(self, ref, text):
        st = super().nudge(ref, text)
        self.d_box[0].on_event({"id": 60, "kind": "status", "data": {"to": "queued"}})
        return st

    def respond(self, ref, text):
        super().respond(ref, text)
        self.d_box[0].on_event({"id": 60, "kind": "status", "data": {"to": "queued"}})


def _labelled(d, text):
    return any(text in str(i) for i in d.feed_lines())


def test_reopen_label_survives_a_status_that_beats_the_reply():
    box = []
    p = _EchoingProv(box, task={"status": "failed"})
    p.nudge_status = "reopened"
    d = Detail(p, mkrun("failed"))
    box.append(d)
    d.start()
    d.on_event({"id": 40, "kind": "status", "data": {"to": "failed"}})
    assert d.submit("look again") == "→ reopened"
    assert _labelled(d, "you reopened: look again") and d._answer is None


def test_answer_label_survives_a_status_that_beats_the_reply():
    box = []
    p = _EchoingProv(box, task={"status": "waiting", "waiting_on": "question"})
    d = Detail(p, mkrun("waiting", "question"))
    box.append(d)
    d.start()
    d.on_event({"id": 50, "kind": "status", "data": {"to": "waiting"}})
    assert d.submit("btree") == "→ answered"
    assert _labelled(d, "you answered: btree") and d._answer is None


def test_a_refused_send_leaves_no_label_for_a_later_turn():
    d, p = det("failed")
    d.on_event({"id": 40, "kind": "status", "data": {"to": "failed"}})
    p.fail = err(409, "r1 was cancelled; cancelled runs are final")
    d.submit("again")
    assert d._answer is None


def test_a_stale_status_copy_keeps_the_label_for_the_real_one():
    d, _ = det("waiting", "question")
    d.on_event({"id": 49, "kind": "status", "data": {"to": "running"}})
    d.on_event({"id": 50, "kind": "status", "data": {"to": "waiting"}})
    d._answer = ("answered", "btree")
    d.on_event({"id": 49, "kind": "status", "data": {"to": "running"}})  # a late copy of an event already shown
    assert d._answer == ("answered", "btree")
    d.on_event({"id": 51, "kind": "status", "data": {"to": "queued"}})
    assert _labelled(d, "you answered: btree")


def test_a_follow_resumes_from_the_run_streams_own_cursor():
    """The workspace's waiting #5 can land before the follow starts: the follow must still read text #4."""
    p = _Reopenable(task={"status": "failed"})
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "text", "data": {"text": "the reply between"}},
              {"id": 5, "kind": "status", "data": {"to": "waiting"}}]
    with d._lock:
        d._done.clear()  # a replay still running: the reopen's follow is owed
    d.on_event({"id": 3, "kind": "status", "data": {"to": "queued"}})
    d.on_event({"id": 5, "kind": "status", "data": {"to": "waiting"}})  # workspace copy, before the follow
    d._replay_ended()
    assert _wait_for(d, "the reply between")
    assert p.follows == [0, 2]


def test_a_reload_that_finds_the_reopened_run_already_waiting_follows_it():
    p = _Reopenable(task={"status": "failed"})
    d = Detail(p, mkrun("failed"))
    d.start()
    d._done.wait(2)
    p.log += [{"id": 3, "kind": "status", "data": {"to": "queued"}},
              {"id": 4, "kind": "question", "data": {"text": "which repo?"}},
              {"id": 5, "kind": "status", "data": {"to": "waiting"}}]
    d.sync({"status": "waiting", "waiting_on": "question"})
    assert _wait_for(d, "which repo?")


class _FastRunProv(Prov):
    """The whole attempt streams in while the request is still in flight."""
    def __init__(self, d_box, **kw):
        super().__init__(**kw)
        self.d_box = d_box

    def nudge(self, ref, text):
        st = super().nudge(ref, text)
        for i, to in ((60, "queued"), (61, "running"), (62, "done")):
            self.d_box[0].on_event({"id": i, "kind": "status", "data": {"to": to}})
        return st

    def respond(self, ref, text):
        super().respond(ref, text)
        for i, to in ((60, "queued"), (61, "running"), (62, "done")):
            self.d_box[0].on_event({"id": i, "kind": "status", "data": {"to": to}})


def test_a_reopen_does_not_overwrite_a_newer_status_that_came_first():
    box = []
    p = _FastRunProv(box, task={"status": "failed"})
    p.nudge_status = "reopened"
    d = Detail(p, mkrun("failed"))
    box.append(d)
    d.start()
    d.on_event({"id": 40, "kind": "status", "data": {"to": "failed"}})
    assert d.submit("again") == "→ reopened"
    assert d.run["status"] == "done"


def test_an_answer_does_not_overwrite_a_newer_status_that_came_first():
    box = []
    p = _FastRunProv(box, task={"status": "waiting", "waiting_on": "question"})
    d = Detail(p, mkrun("waiting", "question"))
    box.append(d)
    d.start()
    d.on_event({"id": 50, "kind": "status", "data": {"to": "waiting"}})
    assert d.submit("btree") == "→ answered"
    assert d.run["status"] == "done"


def test_an_older_event_applied_late_never_overwrites_a_newer_one(monkeypatch):
    """The workspace stream and the run's own stream call on_event from two threads: accepting an event and applying
    it are one step, so the older event cannot land after the newer one it lost the race to."""
    d, _ = det()
    inside, release = threading.Event(), threading.Event()
    add = d._add

    def slow_add(ev):
        if ev.get("id") == 10:
            inside.set()
            release.wait(2)
        return add(ev)

    monkeypatch.setattr(d, "_add", slow_add)
    a = threading.Thread(target=d.on_event, args=({"id": 10, "kind": "status", "data": {"to": "queued"}},))
    a.start()
    assert inside.wait(2)
    b = threading.Thread(target=d.on_event, args=({"id": 11, "kind": "status", "data": {"to": "done"}},))
    b.start()
    time.sleep(0.1)
    release.set()
    a.join(2)
    b.join(2)
    assert d.run["status"] == "done"


# -- cached feed and agents: a redraw or scroll key must not lay out unchanged events again -------------------

def counted(monkeypatch, mod, name):
    calls, real = [], getattr(mod, name)
    monkeypatch.setattr(mod, name, lambda *a, **k: calls.append(1) or real(*a, **k))
    return calls


def test_unchanged_feed_and_agents_are_computed_once(monkeypatch):
    d, _ = det()
    d.on_event({"id": 1, "kind": "text", "data": {"text": "hi"}})
    laid = counted(monkeypatch, run_detail.feed_layout, "layout")
    scans = counted(monkeypatch, run_detail.agents_strip, "agents")
    for _ in range(5):
        d.feed(True), d.agents()
    assert (len(laid), len(scans)) == (1, 1)


def test_cached_feed_follows_events_notes_color_and_verbose():
    d, _ = det()
    d.on_event({"id": 1, "kind": "tool", "data": {"tool": "Bash", "target": "a"}})
    d.on_event({"id": 2, "kind": "tool", "data": {"tool": "Bash", "target": "b"}})
    assert "2 tool calls" in "\n".join(d.feed_lines())
    d._note("a note")
    assert "a note" in d.feed_lines()
    d.on_event({"id": 3, "kind": "text", "data": {"text": "newest"}})
    assert "newest" in "\n".join(d.feed_lines())
    plain = feed_scroll.build(*d.feed(False), 60)[0]
    assert feed_scroll.build(*d.feed(True), 60)[0] != plain
    d.verbose = True
    assert "2 tool calls" not in "\n".join(d.feed_lines())


def test_cached_feed_and_agents_refresh_at_the_event_cap(monkeypatch):
    monkeypatch.setattr(run_detail, "MAX_EVENTS", 3)
    d, _ = det()
    for i in range(1, 4):
        d.on_event({"id": i, "kind": "text", "data": {"text": f"msg {i}"}})
    assert d.feed()[0] == 0 and d.agents() == []
    d.on_event({"id": 4, "kind": "agent", "data": {"id": "a", "state": "start", "task": "T1"}})
    dropped, lines = d.feed()  # the count did not change, the events did
    assert dropped == 1 and len(lines) == 3 and "msg 1" not in "\n".join(lines)
    assert [a["task"] for a in d.agents()] == ["T1"]


def test_cached_feed_shows_an_event_changed_while_another_is_added():
    d, _ = det()
    d.on_event({"id": 1, "kind": "text", "data": {"text": "before"}})
    d.feed()
    real = d._echoes.mark

    def mark(e):  # adding an event may rewrite an earlier one in place
        d._events[0]["data"]["text"] = "after"
        return real(e)
    d._echoes.mark = mark
    d.on_event({"id": 2, "kind": "text", "data": {"text": "x"}})
    assert "after" in "\n".join(d.feed_lines())


def test_cached_agents_drop_the_running_ones_when_the_run_ends():
    d, _ = det()
    d.on_event({"id": 1, "kind": "agent", "data": {"id": "a", "state": "start", "task": "T1"}})
    assert len(d.agents()) == 1
    d.run["status"] = "done"  # a poll, with no event
    assert d.agents() == []


def test_an_event_arriving_during_a_layout_is_not_hidden_by_the_cache(monkeypatch):
    d, _ = det()
    d.on_event({"id": 1, "kind": "text", "data": {"text": "one"}})
    real, late = run_detail.feed_layout.layout, [{"id": 2, "kind": "text", "data": {"text": "two"}}]

    def layout(*a, **k):
        if late:
            d.on_event(late.pop())  # the stream thread, between the snapshot and the store
        return real(*a, **k)
    monkeypatch.setattr(run_detail.feed_layout, "layout", layout)
    d.feed()
    assert "two" in "\n".join(d.feed_lines())


def test_cached_feed_shows_a_capped_reply_completed_by_its_repeat():
    d, _ = det()
    whole = "word " * 900 + "the end"
    d.on_event({"id": 1, "kind": "text", "data": {"text": whole[:run_detail.reply_echo.TEXT_CAP]}})
    assert "the end" not in d.feed_lines()[0]  # cached
    d.on_event({"id": 2, "kind": "result", "data": {"result": whole}})
    assert "the end" in d.feed_lines()[0]
