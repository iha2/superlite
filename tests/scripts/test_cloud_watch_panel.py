import io
import json
import os
import select
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cloud_watch  # noqa: E402

A = "toolu_01CCzTk6ChrKFXqbJGzyq8AH"
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "agent_events.json").read_text())


def _wire(i, flat):
    return {"id": i, "kind": "agent", "data": {k: v for k, v in flat.items() if k != "kind"}}


class _Tty(io.StringIO):
    def isatty(self):
        return True



@pytest.fixture(autouse=True)
def _no_wait_lookup(monkeypatch):
    """watch reads the run's events and wait from the server at start; keep these tests off the network."""
    def offline(self, ref):
        raise cloud_watch.cloud_client.CloudError("cloud unreachable: http://x")
    monkeypatch.setattr(cloud_watch.cloud_client.Client, "task", offline)
    monkeypatch.setattr(cloud_watch.cloud_client.Client, "events", offline)

@pytest.fixture(params=["native", "windows"])
def panel_platform(monkeypatch, request):
    if request.param == "windows":
        kernel32 = mock.Mock()
        get_kernel32 = mock.Mock(return_value=kernel32)
        monkeypatch.setattr(cloud_watch.term_io, "_is_windows", lambda: True)
        monkeypatch.setattr(cloud_watch.term_io, "_real_kernel32", get_kernel32)
    monkeypatch.setattr(cloud_watch.term_io, "VTOutput", nullcontext)
    yield
    if request.param == "windows":
        get_kernel32.assert_not_called()
        assert not kernel32.method_calls


def _plain(monkeypatch, events, tty=False):
    monkeypatch.setenv("SUPERLITE_WATCH_INLINE", "1")
    monkeypatch.setenv("NO_COLOR", "1")
    out = _Tty() if tty else io.StringIO()
    cfg = {"url": "http://x", "token": "tok"}
    with mock.patch.object(cloud_watch.cloud_config, "load", return_value=cfg), \
         mock.patch.object(cloud_watch.cloud_stream, "events", return_value=iter(events)), \
         mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stdout", out):
        rc = cloud_watch.main(["login_fix"])
    return rc, out.getvalue()


_DONE = {"id": 9, "kind": "status", "data": {"run": "login_fix", "to": "done", "result": "PR opened"}}


def test_plain_mode_unchanged_for_stringio_tty(monkeypatch):
    rc, out = _plain(monkeypatch, [_DONE], tty=True)
    assert rc == 0 and out == "✓ login_fix done: PR opened\n"


def test_plain_agent_lines(monkeypatch):
    events = [_wire(1, FIXTURE[0]), _wire(2, FIXTURE[2]), _DONE]
    rc, out = _plain(monkeypatch, events)
    lines = out.splitlines()
    assert rc == 0 and len(lines) == 3
    assert lines[0].startswith("▶ general-purpose (haiku)")
    assert lines[1].startswith("\u25a0 general-purpose finished")
    assert lines[2] == "✓ login_fix done: PR opened"


@pytest.mark.parametrize("state", ["done", "failed"])
def test_plain_resume_replays_start_without_printing(monkeypatch, state):
    start = _wire(1, FIXTURE[0])
    finish = _wire(2, {**FIXTURE[2], "state": state})
    out = io.StringIO()
    events = mock.Mock(return_value=iter([start, finish, _DONE]))
    with mock.patch.object(cloud_watch.cloud_stream, "events", events), \
         mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stdout", out):
        assert cloud_watch._watch_plain(mock.Mock(), {"url": "x", "token": "t"},
                                        mock.Mock(ref="login_fix", after=1)) == 0
    events.assert_called_once_with("x", "t", "login_fix", after=0)
    lines = out.getvalue().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(f"■ general-purpose {'finished' if state == 'done' else 'failed'}")
    assert lines[1] == "✓ login_fix done: PR opened"


def test_panel_ok_matrix(monkeypatch):
    assert cloud_watch._panel_ok(io.StringIO(), _Tty()) is False
    if os.name == "nt":
        return
    import pty
    master, slave = pty.openpty()
    try:
        with os.fdopen(os.dup(slave), "r") as si, os.fdopen(os.dup(slave), "w") as so:
            monkeypatch.setenv("TERM", "xterm-256color")
            assert cloud_watch._panel_ok(si, so) is True
            monkeypatch.setenv("NO_COLOR", "1")
            assert cloud_watch._panel_ok(si, so) is True
            monkeypatch.setenv("TERM", "dumb")
            assert cloud_watch._panel_ok(si, so) is False
    finally:
        os.close(master)
        os.close(slave)


_DRIVER = r'''
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, SCRIPTS)
import cloud_watch, cloud_client
calls = Path(os.environ["CALLS"])
scenario = os.environ["SCENARIO"]
fixture = json.load(open(os.environ["FIXTURE"]))
wire = lambda i, f: {"id": i, "kind": "agent", "data": {k: v for k, v in f.items() if k != "kind"}}
done = {"id": 9, "kind": "status", "data": {"run": "login_fix", "to": "done", "result": "PR opened"}}

class Client:
    def __init__(self, url, token): pass
    def _log(self, *a):
        with open(calls, "a") as f: f.write(json.dumps(a) + "\n")
    def nudge(self, ref, text):
        self._log("nudge", ref, text)
        if scenario == "slow": time.sleep(30)
    def respond(self, ref, what): self._log("respond", ref, what)
    def cancel(self, ref): self._log("cancel", ref)
    def events(self, ref): return []
    def task(self, ref): return {"name": ref, "status": "running"}

def events(url, token, ref, after=0):
    if scenario == "done":
        yield wire(1, fixture[0]); yield wire(2, fixture[2]); yield done
    elif scenario == "input":
        yield wire(1, fixture[0])
        end = time.time() + 15
        while time.time() < end and (not calls.exists() or len(calls.read_text().splitlines()) < 2):
            time.sleep(0.05)
        yield done
    elif scenario in ("block", "slow"):
        yield wire(1, fixture[0])
        time.sleep(30)
    elif scenario == "error":
        raise cloud_client.CloudError("boom tok-secret")

cloud_watch.cloud_config.load = lambda: {"url": "http://x", "token": "tok-secret"}
cloud_watch.cloud_client.Client = Client
cloud_watch.cloud_stream.events = events
sys.exit(cloud_watch.main(["login_fix"]))
'''


def _same_mode(before, after):
    """Terminal modes match; macOS sets the benign NOKERNINFO lflag bit itself after raw input."""
    nokerninfo = 0x20000000
    b, a = list(before), list(after)
    b[3] &= ~nokerninfo
    a[3] &= ~nokerninfo
    return b == a


def _run_pty(scenario, tmp_path, script=None, timeout=20):
    import pty
    import termios
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    env = {**os.environ, "TERM": "xterm-256color", "SCENARIO": scenario, "FIXTURE": str(ROOT / "tests/fixtures/agent_events.json"),
           "CALLS": str(tmp_path / "calls"), "SUPERLITE_WATCH_INLINE": "1", "COLUMNS": "80", "LINES": "24"}
    env.pop("NO_COLOR", None)
    code = f"SCRIPTS = {str(SCRIPTS)!r}\n" + _DRIVER
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=slave, stdout=slave, stderr=slave, env=env,
                            close_fds=True, start_new_session=True)
    buf = b""
    deadline = time.time() + timeout

    def pump(wait=0.05):
        nonlocal buf
        r, _, _ = select.select([master], [], [], wait)
        if r:
            try:
                buf += os.read(master, 65536)
            except OSError:
                pass

    try:
        if script:
            script(master, lambda: buf, pump, deadline)
        while proc.poll() is None and time.time() < deadline:
            pump()
        rc = proc.poll()
        for _ in range(5):
            pump(0.05)
        after = termios.tcgetattr(slave)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
        os.close(slave)
    assert rc is not None, buf
    return rc, buf.decode("utf-8", "replace"), _same_mode(before, after)


def _wait_for(needle, get, pump, deadline):
    n = needle.encode()
    while n not in get() and time.time() < deadline:
        pump()
    assert n in get()


posix = pytest.mark.skipif(os.name == "nt", reason="pty tests are POSIX only")


@posix
def test_panel_mode_in_pty(tmp_path):
    rc, out, restored = _run_pty("done", tmp_path)
    assert rc == 0 and restored
    assert "\x1b[1;" in out and "agents ·" in out
    assert "✓ login_fix done" in out
    tail = out[out.rindex("\x1b[r"):]
    assert tail.startswith("\x1b[r\x1b[?25h") and len(tail) < 30


@posix
def test_panel_input_submits(tmp_path):
    def script(master, get, pump, deadline):
        _wait_for("\x1b[1;", get, pump, deadline)
        os.write(master, b"hello\r")
        _wait_for("sent", get, pump, deadline)
        os.write(master, b"/approve\r")
    rc, out, restored = _run_pty("input", tmp_path, script)
    calls = [json.loads(x) for x in (tmp_path / "calls").read_text().splitlines()]
    assert rc == 0 and restored
    assert calls == [["nudge", "login_fix", "hello"], ["respond", "login_fix", "approve"]]


@posix
def test_ctrl_c_exits_cleanly(tmp_path):
    def script(master, get, pump, deadline):
        _wait_for("agents ·", get, pump, deadline)
        os.write(master, b"\x03")
    rc, out, restored = _run_pty("block", tmp_path, script)
    assert rc == 0 and restored and "\x1b[r" in out


@posix
def test_cloud_error_masks_token_in_panel_mode(tmp_path):
    rc, out, restored = _run_pty("error", tmp_path)
    assert rc == 1 and restored
    assert "tok-secret" not in out and "boom ***" in out


@posix
@pytest.mark.parametrize("key", [b"\x03", b"\x04"])
def test_exit_is_responsive_during_blocked_submission(tmp_path, key):
    def script(master, get, pump, deadline):
        _wait_for("agents ·", get, pump, deadline)
        os.write(master, b"hello\r")
        while not (tmp_path / "calls").exists() and time.time() < deadline:
            pump()
        assert (tmp_path / "calls").exists()
        os.write(master, key)
    started = time.monotonic()
    rc, out, restored = _run_pty("slow", tmp_path, script, timeout=5)
    assert rc == 0 and restored and "\x1b[r" in out
    assert time.monotonic() - started < 5


def test_pump_replays_history_without_feed_and_handles_cursor_gaps(monkeypatch):
    import threading
    history = [
        _wire(1, FIXTURE[0]),
        _wire(3, {**FIXTURE[0], "state": "update", "tokens": 123}),
        _wire(7, {**FIXTURE[0], "state": "done", "tokens": 456}),
    ]
    calls = []

    def events(url, token, ref, after):
        calls.append(after)
        yield from history

    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    model = cloud_watch.agent_panel.PanelModel("r")
    screen = mock.Mock()
    a = mock.Mock(ref="r", after=5)
    cloud_watch._pump({"url": "x", "token": "t"}, a, model, threading.Lock(), screen, False)
    assert calls == [0]
    assert model.running() == 0
    assert "456" in model.rows(10, 100, 10, False)[0]
    screen.feed.assert_called_once()
    assert "finished" in screen.feed.call_args.args[0]


def test_pump_replays_learned_tier_without_feed(monkeypatch):
    import threading
    history = [
        _wire(1, {**FIXTURE[0], "tier": "?"}),
        _wire(2, {**FIXTURE[0], "state": "update", "tier": "sonnet", "tokens": 123}),
    ]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    screen = mock.Mock()
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=2),
                      model, threading.Lock(), screen, False)
    assert "(sonnet)" in model.rows(10, 100, 10, False)[2]
    assert "123 tokens" in model.rows(10, 100, 10, False)[0]
    screen.feed.assert_not_called()
    screen.redraw.assert_called_once()


def test_pump_replays_terminal_status_without_feed(monkeypatch):
    import threading
    history = [_wire(1, FIXTURE[0]), {**_DONE, "id": 3},
               {"id": 7, "kind": "result", "data": {"result": "ok"}}]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    screen = mock.Mock()
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=5),
                      model, threading.Lock(), screen, False)
    assert model.running() == 0
    screen.feed.assert_called_once_with("✓ result: ok")


@pytest.mark.parametrize("live", [False, True])
def test_replay_redraws_completed_tree_before_live_event_or_exit(monkeypatch, live, panel_platform):
    history = [
        _wire(1, FIXTURE[0]),
        _wire(2, {**FIXTURE[0], "state": "done", "tokens": 456}),
        {**_DONE, "id": 3},
    ]
    if live:
        history.append({"id": 4, "kind": "text", "data": {"text": "later"}})
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    out = io.StringIO()

    class Raw:
        def __init__(self, stdin): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def close(self): pass
        def read(self): return b""

    monkeypatch.setattr(cloud_watch.term_io, "RawInput", Raw)
    monkeypatch.setattr(cloud_watch.shutil, "get_terminal_size", lambda *a: os.terminal_size((100, 24)))
    with mock.patch("sys.stdout", out):
        assert cloud_watch._watch_panel(mock.Mock(), {"url": "x", "token": "t"},
                                        mock.Mock(ref="r", after=3)) == 0
    output = out.getvalue()
    replayed = output[output.index("\x1b[1;") + 1:output.rindex("\x1b[r")]
    assert "0 running · 456 tokens" in replayed
    assert "general-purpose (haiku)" in replayed
    if live:
        assert replayed.index("456 tokens") < replayed.index("later")


def test_pump_uses_event_timestamps_for_replay_and_live_completion(monkeypatch):
    import threading
    monkeypatch.setattr(cloud_watch.time, "time", lambda: 1700001000.0)
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 1000.0)
    history = [
        {**_wire(1, FIXTURE[0]), "at": "2023-11-14T22:13:20Z"},
        {**_wire(2, {**FIXTURE[0], "id": "running"}), "at": 1700000400},
        {**_wire(3, {**FIXTURE[0], "state": "done"}), "at": 1700000600},
    ]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    screen = mock.Mock()
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=2),
                      model, threading.Lock(), screen, False)
    rows = model.rows(1000, 100, 10, False)
    assert "10:00" in rows[2]
    assert "10:00" in rows[3]
    assert screen.feed.call_count == 1


def test_opening_late_uses_timestamps_for_live_events_and_terminal_status(monkeypatch):
    import threading
    monkeypatch.setattr(cloud_watch.time, "time", lambda: 1700001000.0)
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 1000.0)
    start = _wire(1, FIXTURE[0])
    start["data"]["at"] = "2023-11-14T22:13:20+00:00"
    history = [start, {**_DONE, "at": "1700000600"}]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=0),
                      model, threading.Lock(), mock.Mock(), False)
    rows = model.rows(1000, 100, 10, False)
    assert all("10:00" in row for row in rows[1:])


def test_missing_live_finish_time_uses_monotonic(monkeypatch):
    import threading
    model = cloud_watch.agent_panel.PanelModel("r")
    lock = threading.Lock()
    monkeypatch.setattr(cloud_watch.time, "time", lambda: 1700001000.0)
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 1000.0)
    cloud_watch._feed_event({**_wire(1, FIXTURE[0]), "at": 1700000000}, model, lock, mock.Mock(), False)
    cloud_watch._feed_event(_wire(2, {**FIXTURE[0], "state": "done"}), model, lock, mock.Mock(), False)
    assert "16:40" in model.rows(1000, 100, 10, False)[2]


@pytest.mark.parametrize("after", [0, 1])
def test_pump_untimed_live_agents_tick_and_replayed_agents_remain_unknown(monkeypatch, after):
    import threading
    clock = [0.0]
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: clock[0])
    history = [_wire(1, FIXTURE[0]), _wire(2, {**FIXTURE[0], "id": "live"})]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    screen = mock.Mock()
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=after),
                      model, threading.Lock(), screen, False)
    clock[0] = 5.0
    rows = model.rows(clock[0], 100, 10, False)
    expected = "?:??" if after else "0:05"
    assert all(expected in row for row in (rows[1], rows[2]))
    assert "0:05" in rows[3]
    assert screen.feed.call_count == 2 - after


@pytest.mark.parametrize("at", ["bad", None])
def test_pump_invalid_live_timestamp_uses_monotonic(monkeypatch, at):
    import threading
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 10.0)
    event = {**_wire(1, FIXTURE[0]), "at": at}
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter([event]))
    model = cloud_watch.agent_panel.PanelModel("r")
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=0),
                      model, threading.Lock(), mock.Mock(), False)
    assert "0:05" in model.rows(15, 100, 10, False)[2]


@pytest.mark.parametrize("ending", ["agent", "status"])
def test_pump_untimed_live_completion_freezes_clock(monkeypatch, ending):
    import threading
    clock = [0.0]
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: clock[0])

    def events(*args, **kwargs):
        yield _wire(1, FIXTURE[0])
        clock[0] = 5.0
        yield (_wire(2, {**FIXTURE[0], "state": "done"}) if ending == "agent"
               else {**_DONE, "id": 2})

    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    model = cloud_watch.agent_panel.PanelModel("r")
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=0),
                      model, threading.Lock(), mock.Mock(), False)
    assert "0:05" in model.rows(20, 100, 10, False)[2]
    if ending == "status":
        assert "0:05" in model.rows(20, 100, 10, False)[1]


def test_pump_uses_one_clock_anchor_when_wall_clock_changes(monkeypatch):
    import threading
    wall = [1700001000.0]
    monkeypatch.setattr(cloud_watch.time, "time", lambda: wall[0])
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 1000.0)

    def events(*args, **kwargs):
        yield {**_wire(1, FIXTURE[0]), "at": 1700000000}
        wall[0] += 60
        yield {**_wire(2, {**FIXTURE[0], "state": "done"}), "at": 1700000060}

    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    model = cloud_watch.agent_panel.PanelModel("r")
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=1),
                      model, threading.Lock(), mock.Mock(), False)
    assert "1:00" in model.rows(1000, 100, 10, False)[2]


@pytest.mark.parametrize("at", [None, "bad", float("nan"), True, "999999999999999999999999"])
def test_pump_missing_or_invalid_timestamps_show_unknown(monkeypatch, at):
    import threading
    history = [
        {**_wire(1, FIXTURE[0]), "at": at},
        {**_wire(2, {**FIXTURE[0], "state": "done"}), "at": 1700000600},
        {**_wire(3, {**FIXTURE[0], "id": "other"}), "at": 1700000600},
        {**_DONE, "id": 4, "at": at},
    ]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(history))
    model = cloud_watch.agent_panel.PanelModel("r")
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=4),
                      model, threading.Lock(), mock.Mock(), False)
    rows = model.rows(1000, 100, 10, False)
    assert all("?:??" in row for row in rows[1:])


def test_late_ticker_and_inflight_submission_cannot_write_after_close(monkeypatch, panel_platform):
    import threading
    started, release, fed, stream_release = (threading.Event() for _ in range(4))
    out = io.StringIO()
    screens = []
    real_screen = cloud_watch.agent_screen.Screen

    class Screen(real_screen):
        def __init__(self, *args):
            super().__init__(*args)
            screens.append(self)

        def feed(self, line):
            super().feed(line)
            fed.set()

    class Raw:
        def __init__(self, stdin): self.count = 0
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def close(self): pass
        def read(self):
            self.count += 1
            if self.count == 1:
                return b"hello\r"
            assert started.wait(2)
            return b"\x03"

    def nudge(*args):
        started.set()
        assert release.wait(5)

    def events(*args, **kwargs):
        stream_release.wait(5)
        yield _DONE

    monkeypatch.setattr(cloud_watch.agent_screen, "Screen", Screen)
    monkeypatch.setattr(cloud_watch.term_io, "RawInput", Raw)
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    monkeypatch.setattr(cloud_watch.shutil, "get_terminal_size", lambda *a: os.terminal_size((80, 24)))
    client = mock.Mock(nudge=nudge)
    try:
        with mock.patch("sys.stdout", out):
            assert cloud_watch._watch_panel(client, {"url": "x", "token": "t"},
                                            mock.Mock(ref="r", after=0)) == 0
        reset = out.getvalue()
        monkeypatch.setattr(cloud_watch.shutil, "get_terminal_size", lambda *a: os.terminal_size((100, 30)))
        ticker = threading.Thread(target=screens[0].redraw, args=(10,))
        ticker.start()
        release.set()
        ticker.join(2)
        assert fed.wait(2)
        assert out.getvalue() == reset
    finally:
        release.set()
        stream_release.set()


@pytest.mark.parametrize("key", [b"\x03", b"\x04"])
def test_exit_does_not_need_pthread_kill_to_wake_stream(monkeypatch, key, panel_platform):
    import threading
    started, release = threading.Event(), threading.Event()
    order = []
    Scr, Raw = _fakes(order)

    def read(raw):
        assert started.wait(2)
        return key

    def events(*args, **kwargs):
        started.set()
        release.wait(5)
        yield _DONE

    monkeypatch.setattr(Raw, "read", read)
    monkeypatch.setattr(cloud_watch.agent_screen, "Screen", Scr)
    monkeypatch.setattr(cloud_watch.term_io, "RawInput", Raw)
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    monkeypatch.setattr(cloud_watch.signal, "pthread_kill", None, raising=False)
    try:
        before = time.monotonic()
        assert cloud_watch._watch_panel(mock.Mock(), {"url": "x", "token": "t"},
                                        mock.Mock(ref="r", after=0)) == 0
        assert time.monotonic() - before < 2
        assert order[-2:] == ["screen.close", "raw.exit"]
    finally:
        release.set()


def _fakes(order):
    class Scr:
        def __init__(self, *a): pass
        def start(self): order.append("start")
        def feed(self, line): pass
        def redraw(self, now): pass
        def set_input(self, *a): pass
        def refresh(self, now): pass
        def close(self): order.append("screen.close")

    class Raw:
        def __init__(self, stdin): pass
        def __enter__(self): return self
        def __exit__(self, *e): order.append("raw.exit"); return False
        def close(self): pass
        def read(self): return b""

    return Scr, Raw


@pytest.mark.parametrize("how", ["end", "cloud", "interrupt", "boom"])
def test_restore_order_on_every_exit(monkeypatch, how, panel_platform):
    import signal
    order = []
    Scr, Raw = _fakes(order)

    def events(*a, **k):
        if how == "cloud":
            raise cloud_watch.cloud_client.CloudError("x tok")
        if how == "interrupt":
            raise KeyboardInterrupt
        if how == "boom":
            raise RuntimeError("reader")
        yield _wire(1, FIXTURE[0])

    monkeypatch.setattr(cloud_watch.agent_screen, "Screen", Scr)
    monkeypatch.setattr(cloud_watch.term_io, "RawInput", Raw)
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", events)
    monkeypatch.setenv("NO_COLOR", "1")
    before = signal.getsignal(signal.SIGTERM)
    cfg = {"url": "http://x", "token": "tok"}
    a = mock.Mock(ref="login_fix", after=0)
    with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stdin", io.StringIO("")):
        if how == "boom":
            with pytest.raises(RuntimeError):
                cloud_watch._watch_panel(mock.Mock(), cfg, a)
        else:
            rc = cloud_watch._watch_panel(mock.Mock(), cfg, a)
            assert rc == (1 if how == "cloud" else 0)
    assert order[-2:] == ["screen.close", "raw.exit"]
    assert signal.getsignal(signal.SIGTERM) is before


def test_panel_pump_sends_held_answer_and_reports_on_screen(monkeypatch):
    # human orchestration in panel mode: a line typed in the question gap goes as the answer once the run waits
    import threading
    evs = [{"id": 1, "kind": "question", "data": {"run": "r", "text": "web or mobile?"}},
           {"id": 2, "kind": "status", "data": {"run": "r", "to": "waiting"}}]
    monkeypatch.setattr(cloud_watch.cloud_stream, "events", lambda *a, **k: iter(evs))
    client, screen, state = mock.Mock(), mock.Mock(), cloud_watch.WatchState()
    state.observe({"id": 0, "kind": "question", "data": {"text": "older"}})
    assert cloud_watch.handle_input(client, "r", "web", state, screen.feed) == "hold"
    cloud_watch._pump({"url": "x", "token": "t"}, mock.Mock(ref="r", after=0),
                      cloud_watch.agent_panel.PanelModel("r"), threading.Lock(), screen, False,
                      client=client, state=state)
    client.respond.assert_called_once_with("r", "web")
    assert not client.nudge.called
    fed = [c.args[0] for c in screen.feed.call_args_list]
    assert any("answer held" in f for f in fed) and any(f.startswith("? web or mobile?") for f in fed)


def test_panel_messages_go_to_the_screen_not_stderr(capsys):
    client, screen, state = mock.Mock(), mock.Mock(), cloud_watch.WatchState()
    client.respond.side_effect = cloud_watch.cloud_client.CloudError("r: cloud unreachable")
    state.seed({"status": "waiting", "waiting_on": "question"})
    cloud_watch.handle_input(client, "r", "web", state, screen.feed)
    assert "type it again" in screen.feed.call_args.args[0]
    assert capsys.readouterr().err == ""


def test_feed_event_starts_main_clock_on_any_event(monkeypatch):
    import threading
    model, screen = cloud_watch.agent_panel.PanelModel("r"), mock.Mock()
    monkeypatch.setattr(cloud_watch.time, "monotonic", lambda: 1000.0)
    cloud_watch._feed_event({"id": 1, "kind": "text", "data": {"text": "planning"}}, model, threading.Lock(),
                            screen, False)
    assert "main  0:07" in model.rows(1007.0, 100, 10, False)[1]


def test_failed_answer_is_not_acknowledged():
    client, screen, state = mock.Mock(), mock.Mock(), cloud_watch.WatchState()
    client.respond.side_effect = cloud_watch.cloud_client.CloudError("r: cloud unreachable")
    state.seed({"status": "waiting", "waiting_on": "question"})
    assert cloud_watch.handle_input(client, "r", "web", state, screen.feed) == "failed"
    client.respond.side_effect = None
    assert cloud_watch.handle_input(client, "r", "web", state, screen.feed) == "respond"
    e409 = cloud_watch.cloud_client.CloudError("r: respond needs waiting")
    e409.status = 409
    client.respond.side_effect = e409
    state.seed({"status": "waiting", "waiting_on": "question"})
    assert cloud_watch.handle_input(client, "r", "late", state, screen.feed) == "nudge"
