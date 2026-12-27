"""The runs TUI new-run form: open, validate, send off-thread, fail, double Enter."""
import threading
import time

import pytest

from test_runs_app import clock, fake, make, text  # noqa: F401  (also puts the scripts on sys.path)

import cloud_client  # noqa: E402
import factory_api  # noqa: E402
import runs_new  # noqa: E402


def sync(a):
    """Run the send job inline (the app's spawn hook), then apply it as the runtime tick does."""
    a.spawn = lambda fn: (fn(), a.poll_send())
    return a


def typed(a, s):
    for ch in s:
        a.key(ch)


def fill(a, repo="acme/app", request="add a health check"):
    a.key("n")
    a.form.repo.buf, a.form.repo.cur = repo, len(repo)
    a.form.focus = "request"
    typed(a, request)


def test_n_opens_form_prefilled_from_origin(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.origin = lambda root: "acme/app"
    assert a.key("n") is None
    assert a.view == "new"
    out = text(a)
    assert "acme/app" in out and "new run" in out
    assert a.form.focus == "request"  # repo is filled, so typing goes to the request
    assert a.cursor() is not None


def test_form_edits_repo_request_and_approver(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.key("n")
    assert a.form.focus == "repo"  # no origin: the repo is typed first
    typed(a, "acme/app")
    a.key("tab")
    typed(a, "one")
    a.key("newline")
    typed(a, "two")
    assert a.form.request.buf == "one\ntwo"
    assert "two" in text(a)
    a.key("up")
    assert a.form.request.cur <= 3
    a.key("tab")
    assert a.form.approver == "ai"
    a.key("y")
    assert a.form.approver == "human"
    a.key("a")
    assert a.form.approver == "ai"
    assert a.form.repo.buf == "acme/app"


def test_esc_goes_back_without_sending(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fill(a)
    a.key("esc")
    assert a.view == "list" and a.form is None
    assert not [c for c in fake.calls if c[0] == "send"]


@pytest.mark.parametrize("repo,request_,msg", [("", "do it", "repo is missing"), ("acme/app", "  ", "request is empty"),
                                                ("acme app", "x", "one word")])
def test_refuses_empty_repo_or_request(fake, tmp_path, clock, repo, request_, msg):
    a = sync(make(fake, tmp_path, clock))
    fill(a, repo, request_)
    a.key("enter")
    assert a.view == "new"
    assert msg in text(a)
    assert not [c for c in fake.calls if c[0] == "send"]


def test_send_uses_superlite_and_selects_the_new_run(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fill(a)
    a.key("tab")  # approver
    a.key("y")
    a.key("enter")
    sends = [c for c in fake.calls if c[0] == "send"]
    assert len(sends) == 1
    _, prompt, repo, superlite, orch = sends[0]
    assert prompt == factory_api.superlite_prompt("add a health check", "human")
    assert (repo, superlite, orch) == ("acme/app", True, "human")
    assert a.view == "list" and a.form is None
    assert a.model.selected()["ref"] == "me/sent-run-1"
    assert "sent-run-1" in text(a)


def test_new_run_shows_even_when_a_filter_hides_it(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    a.model.filters["status"] = "done"
    fill(a)
    a.key("enter")
    assert a.model.selected()["ref"] == "me/sent-run-1"


def test_failure_shows_reason_and_keeps_the_text(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.send_error = cloud_client.CloudError("quota exceeded")
    fill(a, request="line one")
    a.key("enter")
    assert a.view == "new"
    assert "quota exceeded" in text(a)
    assert a.form.repo.buf == "acme/app" and a.form.request.buf == "line one"
    fake.send_error = None
    a.key("enter")  # retry works
    assert a.view == "list"


def test_send_does_not_block_and_double_enter_sends_once(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    woke = threading.Event()
    a.wake = woke.set
    fake.send_gate = threading.Event()
    fill(a)
    t0 = time.monotonic()
    a.key("enter")
    a.key("enter")
    a.key("enter")
    assert time.monotonic() - t0 < 1  # the keys returned while the send is parked
    assert "sending" in text(a)
    fake.send_gate.set()
    assert woke.wait(5)
    a.poll_send()
    assert len([c for c in fake.calls if c[0] == "send"]) == 1
    assert a.view == "list" and a.model.selected()["ref"] == "me/sent-run-1"


def test_factory_that_cannot_send_says_so(fake, tmp_path, clock):
    fake.caps = frozenset({"visible_runs"})
    a = make(fake, tmp_path, clock)
    a.key("n")
    assert a.view == "list" and a.form is None
    assert "cannot start runs" in text(a)


def test_superlite_off_refuses(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    a.superlite_ok = lambda: False
    fill(a)
    a.key("enter")
    assert a.view == "new" and "superlite is off" in text(a)
    assert not [c for c in fake.calls if c[0] == "send"]


def test_n_is_plain_text_in_the_detail_editor(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.key("enter")
    assert a.view == "detail"
    a.key("i")
    a.key("n")
    assert a.view == "detail" and a.editor.buf == "n"


def test_footer_and_help_list_n(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    assert "n new" in text(a)
    a.key("?")
    assert "new run" in text(a)


def test_newline_key_is_enter_outside_the_form():
    import runs_tui
    assert runs_tui.KEY_NAMES["\n"] == "newline" and runs_tui.KEY_NAMES["\r"] == "enter"
    assert runs_new.Form().focus == "repo"


def test_list_failing_after_a_send_selects_the_run_when_it_arrives(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("list down")
    fill(a)
    a.key("enter")
    assert a.view == "list" and not a._sending and "sent-run-1" in text(a)
    assert "me/sent-run-1" not in a.model._runs  # no invented row
    a.apply_runs([dict(fake._runs["me/sent-run-1"])])
    assert a.model.selected()["ref"] == "me/sent-run-1"


def test_unexpected_send_exception_never_leaves_it_sending(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))

    class Odd(BaseException):
        pass
    fake.send_error = KeyError("boom")  # a LookupError: a provider-shaped failure
    fill(a)
    a.key("enter")
    assert a.view == "new" and not a._sending and "KeyError" in text(a)
    # an exception outside SEND_ERRORS still posts a result, so the form unlocks
    fake.send_error = Odd()
    a.spawn = lambda fn: threading.Thread(target=lambda: _swallow(fn)).start()
    a.key("enter")
    for _ in range(100):
        a.poll_send()
        if not a._sending:
            break
        time.sleep(0.02)
    assert not a._sending and "failed unexpectedly" in text(a)


def _swallow(fn):
    try:
        fn()
    except BaseException:  # noqa: BLE001 - the test thread ends on the odd exception, as a real one would
        pass


def sent_row(a, **kw):
    return a.model._runs[a.model.selected()["ref"]]


def test_post_send_snapshot_does_not_overwrite_a_newer_status(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    a.model.apply({"ref": "me/swarm-lint", "status": "waiting", "waiting_on": "plan"}, clock[0]())
    fake._runs["me/swarm-lint"]["status"] = "running"  # the snapshot is older than the event the list has
    fill(a)
    a.key("enter")
    assert a.model._runs["me/swarm-lint"]["status"] == "waiting"


def test_same_name_other_owner_is_not_selected(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    other = dict(fake._runs["me/swarm-lint"], ref="sam/sent-run-1", name="sent-run-1", status="running")
    fake._runs["sam/sent-run-1"] = other
    fill(a)
    a.key("enter")
    assert a.model.selected()["ref"] == "me/sent-run-1"


def test_plugin_error_text_is_not_shown_but_cloud_error_is(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.send_error = RuntimeError("token=sk-secret")
    fill(a)
    a.key("enter")
    out = text(a)
    assert "sk-secret" not in out and "RuntimeError" in out


def test_system_exit_from_a_plugin_unlocks_the_form(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.send_error = SystemExit(3)
    fill(a)
    a.key("enter")
    assert not a._sending and a.view == "new" and "SystemExit" in text(a)


def test_two_sends_with_failing_lists_both_wait_for_their_rows(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    fill(a)
    a.key("enter")
    assert len(a._pending) == 2
    a.apply_runs([dict(fake._runs["me/sent-run-1"]), dict(fake._runs["me/sent-run-2"])])
    assert a._pending == [] and a.model.selected()["ref"] == "me/sent-run-2"


def test_other_owners_row_never_satisfies_a_pending_send(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    a.apply_runs([dict(fake._runs["me/swarm-lint"], ref="sam/sent-run-1", name="sent-run-1")])
    assert len(a._pending) == 1 and a.model.selected()["ref"] != "sam/sent-run-1"


def test_plugin_failure_in_the_refresh_keeps_the_successful_send(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = SystemExit(2)
    fill(a)
    a.key("enter")
    assert a.view == "list" and "sent-run-1" in text(a)
    assert len([c for c in fake.calls if c[0] == "send"]) == 1


def test_factory_error_text_is_not_shown(fake, tmp_path, clock):
    import factory_api
    a = sync(make(fake, tmp_path, clock))
    fake.send_error = factory_api.FactoryError("token=sk-secret")
    fill(a)
    a.key("enter")
    assert "sk-secret" not in text(a) and "FactoryError" in text(a)


def test_long_paste_stays_open_while_it_is_active(fake, tmp_path, clock):
    import io
    import runs_tui
    a = make(fake, tmp_path, clock)
    a.key("n")
    a.form.focus = "request"
    rt = runs_tui.Runtime(a, fake, out=io.StringIO(), raw_factory=lambda: None, close=lambda: None)
    rt._handle_key("\x1b[200~", 0.0)
    for t in (3.0, 6.0, 9.0):  # each key within PASTE_S of the last: a 9 s paste is still a paste
        rt._handle_key("x", t)
        rt._handle_key("\r", t)
    assert a.form.request.buf == "x\nx\nx\n" and not a._sending



def test_pasted_line_break_is_a_newline_not_enter(fake, tmp_path, clock):
    import io
    import runs_tui
    a = make(fake, tmp_path, clock)
    a.key("n")
    a.form.focus = "request"
    rt = runs_tui.Runtime(a, fake, out=io.StringIO(), raw_factory=lambda: None, close=lambda: None)
    for k in ["\x1b[200~", "a", "\r", "b", "\x1b[201~"]:
        rt._handle_key(k, 0.0)
    assert a.form.request.buf == "a\nb" and not a._sending
    assert runs_tui.ENTER.endswith("\x1b[?2004h") and "2004l" in runs_tui.LEAVE


def test_failure_after_leaving_the_form_is_a_toast(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    fake.send_gate = threading.Event()
    fake.send_error = cloud_client.CloudError("quota exceeded")
    woke = threading.Event()
    a.wake = woke.set
    fill(a)
    a.key("enter")
    a.key("esc")
    assert a.view == "list" and "still sending" in text(a)
    fake.send_gate.set()
    assert woke.wait(5)
    a.poll_send()
    assert "quota exceeded" in text(a)


def test_lost_paste_end_marker_does_not_turn_enter_into_newline(fake, tmp_path, clock):
    import io
    import runs_tui
    a = make(fake, tmp_path, clock)
    a.key("n")
    a.form.focus = "request"
    rt = runs_tui.Runtime(a, fake, out=io.StringIO(), raw_factory=lambda: None, close=lambda: None)
    rt._handle_key("\x1b[200~", 0.0)
    rt._handle_key("\r", 1.0)  # still pasting: a newline
    assert a.form.request.buf == "\n"
    rt._handle_key("\r", 100.0)  # the marker never came: Enter again, which refuses the empty repo/request here
    assert rt._pasting is None


def test_pasted_line_break_in_the_detail_box_is_a_space(fake, tmp_path, clock):
    import io
    import runs_tui
    a = make(fake, tmp_path, clock)
    a.key("enter")
    rt = runs_tui.Runtime(a, fake, out=io.StringIO(), raw_factory=lambda: None, close=lambda: None)
    for k in ["\x1b[200~", "a", "\r", "b", "\x1b[201~"]:
        rt._handle_key(k, 0.0)
    assert a.editor.buf == "a b"


def test_late_row_does_not_steal_the_selection_after_the_user_moved(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    a.key("down")  # the user moves on
    moved = a.model.selected()["ref"]
    a.model.filters["status"] = "running"
    a.apply_runs([dict(fake._runs["me/sent-run-1"])])
    assert a.model.selected()["ref"] == moved and a.model.filters["status"] == "running"
    assert "is in the list" in text(a)


def test_pending_run_expires_and_a_reconnect_keeps_it_until_then(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    a.load_runs([dict(r) for r in fake._runs.values() if r["name"] != "sent-run-1"])  # reconnect, still missing
    assert len(a._pending) == 1
    clock[1][0] += runs_new.PENDING_S + 1
    a.apply_runs([])
    assert a._pending == []


def test_refresh_selects_a_pending_run(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    fake.list_error = None
    a.key("r")
    assert a.model.selected()["ref"] == "me/sent-run-1"


def test_spawn_failure_leaves_the_form_usable(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)

    def boom(fn):
        raise RuntimeError("can't start new thread")
    a.spawn = boom
    fill(a)
    a.key("enter")
    assert not a._sending and a.view == "new" and "could not start" in text(a)
    sync(a)
    a.key("enter")
    assert a.view == "list"


def test_older_pending_selecting_does_not_block_the_newer_one(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    fill(a)
    a.key("enter")
    a.apply_runs([dict(fake._runs["me/sent-run-1"])])  # the older row arrives first
    assert a.model.selected()["ref"] == "me/sent-run-1"
    a.apply_runs([dict(fake._runs["me/sent-run-2"])])  # the user never moved: the newer one is selected too
    assert a.model.selected()["ref"] == "me/sent-run-2"


def test_newer_row_first_then_the_older_row_does_not_take_the_selection_back(fake, tmp_path, clock):
    a = sync(make(fake, tmp_path, clock))
    fake.list_error = cloud_client.CloudError("down")
    fill(a)
    a.key("enter")
    fill(a)
    a.key("enter")
    a.apply_runs([dict(fake._runs["me/sent-run-2"])])  # the newer row arrives first
    assert a.model.selected()["ref"] == "me/sent-run-2" and a._pending == []
    a.apply_runs([dict(fake._runs["me/sent-run-1"])])
    assert a.model.selected()["ref"] == "me/sent-run-2"
