"""T7: runs_tui runtime (terminal loop, stream thread, exits, pane verbs) and the integrated App + fake factory."""
import io
import json
import re
import shlex
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_client  # noqa: E402
import runs_fake  # noqa: E402
import runs_pane  # noqa: E402
import runs_tui  # noqa: E402

def err(status, msg="x"):
    e = cloud_client.CloudError(msg)
    e.status = status
    return e


class Model:
    def __init__(self, idle=None):
        self.idle = idle
        self.touched = []
        self.loaded = []
        self.applied = []
        self.idle_s = 1200

    def idle_left(self, now):
        return self.idle

    def touch(self, now):
        self.touched.append(now)

    def load(self, runs, now):
        self.loaded.append(list(runs))

    def apply(self, ev, now):
        self.applied.append(ev)


class App:
    def __init__(self, keys=None, idle=None):
        self.model = Model(idle)
        self.keys = keys or {}
        self.seen = []
        self.events = []
        self.conn = "live"

    def key(self, k):
        self.seen.append(k)
        r = self.keys.get(k)
        if isinstance(r, Exception):
            raise r
        return r

    def event(self, ev):
        self.events.append(ev)

    def load_runs(self, runs):
        self.model.load(runs, None)

    def apply_runs(self, runs):
        for r in runs:
            self.model.apply(r, None)

    def screen(self):
        return ["frame " + self.conn]


class Raw:
    """Context manager fed from a shared list; the runtime only reads when `ready` says so."""

    def __init__(self, log, chunks):
        self.log, self.chunks, self.closed = log, chunks, False

    def __enter__(self):
        self.log.append("raw+")
        return self

    def __exit__(self, *a):
        self.log.append("raw-")
        self.closed = True
        return False

    def close(self):
        self.closed = True

    def read(self):
        if self.closed or not self.chunks:
            return b""
        return self.chunks.pop(0)


class VT:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        self.log.append("vt+")
        return self

    def __exit__(self, *a):
        self.log.append("vt-")
        return False


class Prov:
    def __init__(self):
        self.calls = []
        self.runs = [{"ref": "a"}]
        self.events_err = None
        self.visible_err = None

    def visible_runs(self):
        self.calls.append("visible")
        if self.visible_err:
            raise self.visible_err
        return list(self.runs)

    def workspace_events(self, after=0):
        self.calls.append(("events", after))
        if self.events_err:
            raise self.events_err
        return iter([{"id": after + 1, "kind": "status", "data": {}}])


def rt(app=None, prov=None, chunks=(), log=None, **kw):
    log = [] if log is None else log
    app = app or App()
    out = io.StringIO()
    closes = []
    chunks = list(chunks)  # shared by every Raw: a hand-off keeps unread input
    kw.setdefault("alive", lambda pid: True)
    r = runs_tui.Runtime(
        app, prov or Prov(), out=out, clock=kw.pop("clock", lambda: 100.0),
        raw_factory=lambda: Raw(log, chunks), ready=lambda: bool(chunks),
        vt_factory=lambda: VT(log), close=lambda: closes.append(1),
        interval=0.01, **kw)
    r.closes, r.log, r.out_buf = closes, log, out
    return r


def test_owner_death_exits():
    r = rt(owner_pid=4242, alive=lambda pid: False)
    assert r.run() == 0
    assert r.closes == [1]
    assert r.log[-2:] == ["vt-", "raw-"] or r.log[-1] in ("raw-", "vt-")
    assert r.log.count("raw+") == r.log.count("raw-")


def test_idle_exit():
    r = rt(app=App(idle=0))
    assert r.run() == 0
    assert r.closes == [1]
    assert r.log.count("raw+") == r.log.count("raw-") == 1


def test_not_idle_while_countdown_positive():
    r = rt(app=App(idle=5), chunks=[b"\x03"])
    assert r.run() == 0
    assert r.closes == [1]  # Ctrl-C closes like q


def test_401_stops_retry():
    p = Prov()
    p.events_err = err(401)
    sleeps = []
    r = rt(prov=p)
    r.sleep = sleeps.append
    r.stream_loop()
    assert r.app.conn == "expired"
    assert sleeps == []
    assert p.calls.count(("events", 0)) == 1


def test_polling_fallback_on_404():
    p = Prov()
    p.events_err = err(404)
    r = rt(prov=p)
    sleeps = []

    def sleep(t):
        sleeps.append(t)
        if len(sleeps) >= 2:
            r.stop.set()

    r.sleep = sleep
    r.stream_loop()
    assert r.app.conn == "polling"
    assert sleeps == [10, 10]
    assert p.calls.count("visible") >= 3


def test_polling_when_verb_missing():
    class NoEvents:
        def visible_runs(self):
            return []

    r = rt(prov=NoEvents())
    r.sleep = lambda t: r.stop.set()
    r.stream_loop()
    assert r.app.conn == "polling"


def test_backoff():
    p = Prov()
    p.events_err = err(None, "network")
    r = rt(prov=p)
    sleeps = []

    def sleep(t):
        sleeps.append(t)
        if len(sleeps) == 5:
            p.events_err = None  # the network is back
        if len(sleeps) == 6:
            r.stop.set()

    r.sleep = sleep
    r.stream_loop()
    assert sleeps[:5] == [1, 2, 4, 8, 8]
    assert r.app.conn == "live"
    assert len(r.app.model.loaded) >= 2  # reloaded after the reconnect
    assert r.app.events  # events flow again


def test_cli_verbs_delegate(monkeypatch, tmp_path, capsys):
    seen = {}

    def fake_verb(root, argv, cmd, owner_pid, env=None, run=None):
        seen.update(root=root, argv=argv, cmd=cmd, owner=owner_pid)
        return "opened %9"

    monkeypatch.setattr(runs_pane, "verb", fake_verb)
    rc = runs_tui.main(["--root", str(tmp_path), "open", "--if-auto"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "opened %9"
    assert seen["argv"] == ["open", "--if-auto"]
    assert str(tmp_path) == str(seen["root"])
    cmd = shlex.split(seen["cmd"])
    # the child gets the resolved root, not the new pane's cwd (Copilot 4921809791)
    root = tmp_path.resolve().as_posix()
    assert cmd[0] == "bash" and cmd[2:] == ["runs_tui", "--root", root, "--owner-pid", str(seen["owner"])], seen["cmd"]
    assert "\\" not in cmd[1] and cmd[1].rsplit("/", 1)[-1] == "superlite-cli", seen["cmd"]
    assert seen["owner"] > 0
    for verb in ("close", "clean"):
        assert runs_tui.main(["--root", str(tmp_path), verb]) == 0


def test_cli_real_verb(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("SUPERLITE_NO_RUNS_PANE", raising=False)
    assert runs_tui.main(["--root", str(tmp_path), "auto", "status"]) == 0
    assert capsys.readouterr().out.strip() == "auto: on (default)"


def test_terminal_restored():
    app = App(keys={"x": RuntimeError("boom")})
    r = rt(app=app, chunks=[b"x"])
    with pytest.raises(RuntimeError):
        r.run()
    assert r.log.count("raw-") == 1 and "vt-" in r.log
    assert "\x1b[?1049l" in r.out_buf.getvalue()
    assert "\x1b[?25h" in r.out_buf.getvalue()


def test_terminal_restored_on_quit_and_ctrl_c():
    for chunk, keys in ((b"q", {"q": "quit"}), (b"\x03", {})):
        r = rt(app=App(keys=keys), chunks=[chunk])
        assert r.run() == 0
        assert r.log.count("raw+") == r.log.count("raw-") == 1
        assert r.out_buf.getvalue().endswith("\x1b[?25h\x1b[?1049l")


def test_keys_are_split_and_touch_idle():
    app = App(keys={"q": "quit"})
    r = rt(app=app, chunks=[b"j\x1b[A\x1b[Bq"])
    r.run()
    assert app.seen == ["j", "up", "down", "q"]
    assert len(app.model.touched) == 4


def test_model_reads_hold_the_app_lock():
    """Regression (Copilot 4923079196): idle_left and touch run under the lock the stream thread updates under."""
    import threading
    app = App(keys={"j": None})
    r = rt(app=app, chunks=[b"j"])

    def held():  # another thread cannot take the RLock while this one holds it
        got = []
        t = threading.Thread(target=lambda: got.append(r.lock.acquire(blocking=False)) or (got[0] and r.lock.release()))
        t.start()
        t.join()
        return not got[0]

    seen = []
    app.model.idle_left = lambda now: seen.append(("idle", held()))
    app.model.touch = lambda now: seen.append(("touch", held()))
    r.tick(100.0)
    r._handle_key("j", 100.0)
    assert seen == [("idle", True), ("touch", True)]


def test_innomd_handoff_restores():
    log = []
    app = App(keys={"x": "innomd:/tmp/p.md", "q": "quit"})
    r = rt(app=app, chunks=[b"x", b"q"], log=log)
    ran = []

    def run_cmd(argv, **kw):
        log.append("cmd")
        ran.append(argv)

    r.run_cmd = run_cmd
    assert r.run() == 0
    assert ran == [["innomd", "-W", "/tmp/p.md"]]
    i = log.index("cmd")
    assert log[i - 1] == "raw-"
    assert log[i + 1] == "raw+"
    assert log.count("raw+") == log.count("raw-") == 2


def test_innomd_failure_still_restores():
    log = []
    app = App(keys={"x": "innomd:/tmp/p.md", "q": "quit"})
    r = rt(app=app, chunks=[b"x", b"q"], log=log)

    def run_cmd(argv, **kw):
        raise OSError("no innomd")

    r.run_cmd = run_cmd
    assert r.run() == 0
    assert log.count("raw+") == log.count("raw-")
    assert log[-1] in ("vt-", "raw-")


def test_fake_factory_is_ticked():
    ticked = []

    class P(Prov):
        def tick(self, now):
            ticked.append(now)

    r = rt(prov=P(), app=App(idle=0))
    r.run()
    assert ticked


def test_key_names():
    app = App(keys={"q": "quit"})
    raw = [b"\r", b"\x1b", b"\x7f", b"\x1bOP", b"\x1b[5~", b"\x1b[6~", b"\x1b[D", b" ", b"[", b"q"]
    r = rt(app=app, chunks=raw)
    r.run()
    assert app.seen == ["enter", "esc", "backspace", "f1", "pgup", "pgdn", "left", " ", "[", "q"]


def test_tab_key_names():
    app = App(keys={"q": "quit"})
    r = rt(app=app, chunks=[b"\t", b"\x1b[Z", b"q"])
    r.run()
    assert app.seen == ["tab", "shift-tab", "q"]


def test_home_end_key_names():
    app = App(keys={"q": "quit"})
    raw = [b"\x1b[H", b"\x1b[1~", b"\x1bOH", b"\x1b[F", b"\x1b[4~", b"\x1bOF", b"q"]
    r = rt(app=app, chunks=raw)
    r.run()
    assert app.seen == ["home", "home", "home", "end", "end", "end", "q"]


def test_browser_handoff_ignores_failures():
    opened = []

    def boom(url):
        opened.append(url)
        raise RuntimeError("no browser")

    app = App(keys={"b": "browser:https://x.test/r", "q": "quit"})
    r = rt(app=app, chunks=[b"b", b"q"], open_url=boom)
    assert r.run() == 0
    assert opened == ["https://x.test/r"]


def test_q_closes_the_pane_after_restoring_the_terminal():
    r = rt(app=App(keys={"q": "quit"}), chunks=[b"q"])
    assert r.run() == 0
    assert r.closes == [1]
    assert r.out_buf.getvalue().endswith("\x1b[?25h\x1b[?1049l")
    assert r.log.count("raw-") == 1


def test_ctrl_c_closes_the_pane_like_q():
    r = rt(app=App(), chunks=[b"\x03"])
    assert r.run() == 0
    assert r.closes == [1]


def test_open_uses_explicit_owner_pid(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(runs_pane, "_ps", lambda pid: None)  # unresolvable: keep the given pid
    monkeypatch.setattr(runs_pane, "verb", lambda root, argv, cmd, owner_pid, **kw: seen.update(cmd=cmd, owner=owner_pid) or "ok")
    assert runs_tui.main(["--root", str(tmp_path), "--owner-pid", "4242", "open"]) == 0
    assert seen["owner"] == 4242
    assert seen["cmd"].endswith("--owner-pid 4242")


def test_needs_a_tty(monkeypatch, tmp_path, capsys):
    import term_io
    monkeypatch.setattr(term_io, "supported", lambda i, o: False)
    assert runs_tui.main(["--root", str(tmp_path)]) == 1
    assert "runs_tui needs an interactive terminal" in capsys.readouterr().err


def test_real_provider_fallback():
    """A provider without visible_runs/workspace_events lists through runs() and polls."""
    class Old:
        def runs(self, all=False):
            self.all = all
            return [{"ref": "a"}]

    old = Old()
    p = runs_tui._adapt(old)
    assert p.visible_runs() == [{"ref": "a"}] and old.all is False
    assert not hasattr(p, "workspace_events") and not hasattr(p, "last_event_id")
    r = rt(prov=p)
    r.sleep = lambda t: r.stop.set()
    r.stream_loop()
    assert r.app.conn == "polling"


def test_adapt_keeps_a_full_provider():
    p = Prov()
    a = runs_tui._adapt(p)
    assert a.visible_runs() == [{"ref": "a"}] and a.runs is p.runs
    assert next(a.workspace_events(after=3)) == {"id": 4, "kind": "status", "data": {}}


def test_adapt_remembers_a_404_per_verb():
    """F-FR-6: GET /api/runs 404 -> runs(all=False) for the session (ref from id), and no event stream."""
    class Cloud(Prov):
        def __init__(self):
            super().__init__()
            self.visible_err = err(404)
            self.runs = self._runs

        def _runs(self, all=False):
            self.calls.append(("runs", all))
            return [{"id": "t_1", "name": "fix"}, {"ref": "me/x", "id": "t_2"}]

    c = Cloud()
    a = runs_tui._adapt(c)
    assert [r["ref"] for r in a.visible_runs()] == ["t_1", "me/x"]
    a.visible_runs()
    assert c.calls.count("visible") == 1 and c.calls.count(("runs", False)) == 2
    assert not hasattr(a, "workspace_events") and not hasattr(a, "last_event_id")
    c2 = Prov()
    c2.events_err = err(404)
    a2 = runs_tui._adapt(c2)
    with pytest.raises(cloud_client.CloudError):
        next(a2.workspace_events())
    assert not hasattr(a2, "workspace_events")
    c3 = Prov()
    c3.visible_err = err(500)
    with pytest.raises(cloud_client.CloudError):
        runs_tui._adapt(c3).visible_runs()


def test_provider_uses_active_factory(monkeypatch):
    import factory_registry
    monkeypatch.setattr(factory_registry, "active", lambda: "x")
    monkeypatch.setattr(factory_registry, "provider", lambda n: ("prov", n))
    assert runs_tui._provider() == ("prov", "x")


def test_provider_not_logged_in(monkeypatch):
    import factory_registry
    monkeypatch.setattr(factory_registry, "active", lambda: "x")

    def boom(n):
        raise factory_registry.FactoryError("superlite-cloud: not logged in")

    monkeypatch.setattr(factory_registry, "provider", boom)
    assert runs_tui._provider() is None


def test_idle_flag_is_minutes(monkeypatch, tmp_path):
    import term_io
    import runs_app
    monkeypatch.setattr(term_io, "supported", lambda i, o: True)
    monkeypatch.setattr(runs_tui, "_provider", lambda: runs_fake.FakeFactory())
    seen = {}

    class R:
        def __init__(self, app, *a, **k):
            seen["idle"] = app.model.idle_s

        def run(self):
            return 0

    monkeypatch.setattr(runs_tui, "Runtime", R)
    assert runs_tui.main(["--root", str(tmp_path)]) == 0 and seen["idle"] == 1200
    assert runs_tui.main(["--root", str(tmp_path), "--idle", "5"]) == 0 and seen["idle"] == 300
    assert runs_tui.main(["--root", str(tmp_path), "--idle", "0"]) == 0 and not seen["idle"]


def test_not_logged_in_message(monkeypatch, tmp_path, capsys):
    import term_io
    monkeypatch.setattr(term_io, "supported", lambda i, o: True)
    monkeypatch.setattr(runs_tui, "_provider", lambda: None)
    assert runs_tui.main(["--root", str(tmp_path)]) == 1
    assert "not logged in: run /superlite:factory login" in capsys.readouterr().err


# -- integrated: Runtime + App + FakeFactory, headless --

T0 = 1_700_000_000.0
COLS, ROWS = 52, 40
LIVE_SEED = ("swarm-lint", "fix-login-redirect", "cost-report-rework", "migrate-db-index")


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class KeyRaw:
    def __init__(self, keys):
        self.keys = keys

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.keys.pop(0) if self.keys else None


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class Harness:
    def __init__(self, root, close=None, welcomed=False):
        self.clock = Clock(T0)
        self.fake = runs_fake.FakeFactory(clock=self.clock)
        if welcomed:
            d = root / ".superlite" / "runs-tui"
            d.mkdir(parents=True, exist_ok=True)
            (d / "state.json").write_text(json.dumps({"welcomed": True}))
        import runs_app
        self.app = runs_app.App(self.fake, root, self.clock, lambda: (COLS, ROWS))
        self.keys = []
        self.out = io.StringIO()
        kw = {"close": close} if close else {}
        self.rt = runs_tui.Runtime(
            self.app, self.fake, out=self.out, raw_factory=lambda: KeyRaw(self.keys), clock=self.clock,
            sleep=lambda t: self.rt.stop.wait(0.01), interval=0.01, ready=lambda: bool(self.keys),
            alive=lambda pid: True, root=root, **kw)
        self.thread = threading.Thread(target=self.rt.run, daemon=True)
        self.ticked = float("-inf")  # the clock reading the provider last finished ticking at
        self.emitted = 0  # the newest event id the provider's tick produced
        self.applied = 0  # the newest event id the app has applied
        real_tick, real_event = self.fake.tick, self.app.event

        def tick(now):
            out = real_tick(now)
            if out:
                self.emitted = out["id"]
            self.ticked = now
            return out

        def event(ev):
            real_event(ev)
            if isinstance(ev, dict):
                self.applied = max(self.applied, ev.get("id", 0))
        self.fake.tick, self.app.event = tick, event
        self.handled = 0  # keys the main loop has finished handling
        real_handle = self.rt._handle_key

        def handle(key, now):
            try:
                return real_handle(key, now)
            finally:
                self.handled += 1
        self.rt._handle_key = handle

    def start(self):
        self.thread.start()
        assert wait_for(lambda: ("live", True) == (self.app.conn, bool(self.fake.calls)))
        assert wait_for(lambda: any(c[0] == "workspace_events" for c in self.fake.calls))
        return self

    def key(self, b):
        # Settle on handled keys, not on real time: a lone ESC is held back ESC_WAIT by the reader, so a slow
        # runner (Windows timers) can otherwise check the screen before the main loop has seen it.
        want = self.handled + len(runs_tui.split_keys(b.decode("utf-8", "replace")))
        self.keys.append(b)
        assert wait_for(lambda: not self.keys)
        assert wait_for(lambda: self.handled >= want), "the main loop never handled the key"
        time.sleep(0.05)

    def advance(self, s):
        self.clock.t += s
        t = self.clock.t
        # Settle on events, not on real time: a slow runner must not land a tick one advance late.
        assert wait_for(lambda: self.ticked >= t), "the runtime never ticked at the new time"
        assert wait_for(lambda: self.applied >= self.emitted), "the stream never applied the tick's events"
        time.sleep(0.02)  # a main-loop turn to draw

    def screen(self):
        with self.rt.lock:
            return self.app.screen()

    def text(self):
        return "\n".join(self.screen())

    def quit(self):
        self.keys.append(b"q")
        self.thread.join(5)
        assert not self.thread.is_alive()


def row(h, name):
    """The list row for a run; names longer than the 14-col name column are cut to 13 + an ellipsis."""
    key = name if len(name) <= 14 else name[:12]
    return next((ln for ln in h.screen()[1:] if f" {key}" in ln), None)


# -- 1 + 2: seeded ages, window, live runs on top, header counters, pace ------------------------------------

def test_seeded_ages_and_window_survive_the_first_connect(tmp_path):
    h = Harness(tmp_path).start()
    h.key(b" ")  # dismiss the welcome card
    h.advance(1)
    scr = h.screen()
    assert "old-run" not in "\n".join(scr), scr  # 55 runs older than 30 days stay out of 7d
    assert re.search(r"· 7d · 7( of |/)62", scr[0]), scr[0]  # 6 recent seeded + tick-run-1
    assert row(h, "swarm-lint").endswith("31s ago")
    assert row(h, "migrate-db-index").endswith("1h ago")
    assert row(h, "cache-warmup").endswith("1d ago")
    h.quit()


def test_seeded_live_runs_stay_on_top_and_waiting_all_session(tmp_path):
    h = Harness(tmp_path, welcomed=True).start()
    h.advance(1)
    top = "\n".join(h.screen()[2:7])
    for name in LIVE_SEED:
        assert name[:12] in top, h.screen()
    for _ in range(90):  # 30 minutes in 20 s steps
        h.advance(20)
    scr = h.text()
    for name in LIVE_SEED:
        assert row(h, name), (name, scr)
    assert "approve?" in row(h, "cost-report-rework") and "answer?" in row(h, "migrate-db-index")
    assert "running" in row(h, "swarm-lint") and "running" in row(h, "fix-login-redirect")
    assert re.search(r"⏸ 2 waiting", h.screen()[0]), h.screen()[0]
    assert re.search(r"⠋ [23] running", h.screen()[0]), h.screen()[0]
    h.quit()


def test_header_shows_live_counters_at_52_cols(tmp_path):
    h = Harness(tmp_path, welcomed=True).start()
    h.advance(1)
    head = h.screen()[0]
    assert "⠋ 2 running" in head and "⏸ 2 waiting" in head, head
    h.quit()


def test_tick_runs_advance_at_a_watchable_pace(tmp_path):
    h = Harness(tmp_path, welcomed=True).start()
    h.advance(1)
    seen = [(T0, "queued")]  # the first tick creates tick-run-1 as the runtime starts
    for _ in range(70):
        h.advance(1)
        r = row(h, "tick-run-1")
        st = next((w for w in ("queued", "running", "done") if r and f" {w} " in r), None)
        if seen[-1][1] != st:
            seen.append((h.clock.t, st))
    steps = [b[0] - a[0] for a, b in zip(seen, seen[1:])]
    assert [s for _, s in seen][:3] == ["queued", "running", "done"], seen
    assert all(s >= 20 for s in steps), seen
    h.quit()


# -- 3: rows fit the real terminal ------------------------------------------------------------------------

def vt_screen(data, cols, rows):
    """Tiny VT: CUP home, EL 0/2, ED 0, CR, LF, SGR ignored; pending wrap like xterm; A-width = 1."""
    grid = [[" "] * cols for _ in range(rows)]
    r = c = 0
    wrap = False
    i = 0
    while i < len(data):
        ch = data[i]
        if ch == "\x1b":
            m = re.match(r"\x1b\[([?0-9;]*)([A-Za-z])", data[i:])
            arg, op = m.group(1), m.group(2)
            if op == "H":
                p = [int(x) for x in arg.split(";") if x] or [1, 1]
                r, c, wrap = p[0] - 1, (p[1] - 1 if len(p) > 1 else 0), False
            elif op == "K":
                lo = 0 if arg == "2" else c
                grid[r][lo:] = [" "] * (cols - lo)
                wrap = False
            elif op == "J":
                grid[r][c:] = [" "] * (cols - c)
                for rr in range(r + 1, rows):
                    grid[rr] = [" "] * cols
            i += len(m.group(0))
            continue
        if ch == "\r":
            c, wrap = 0, False
        elif ch == "\n":
            r, wrap = min(r + 1, rows - 1), False
        else:
            w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
            if wrap:
                r, c, wrap = min(r + 1, rows - 1), 0, False
            grid[r][c] = ch
            if w == 2 and c + 1 < cols:
                grid[r][c + 1] = ""
            if c + w >= cols:
                c, wrap = cols - 1, True
            else:
                c += w
        i += 1
    return ["".join(x).rstrip() for x in grid]


def test_rows_are_not_cut_on_a_real_terminal(tmp_path):
    h = Harness(tmp_path, welcomed=True).start()
    h.advance(1)
    with h.rt.lock:
        painted = vt_screen(h.out.getvalue(), COLS, ROWS)
    body = [ln for ln in painted[2:-1] if ln.strip()]
    assert len(body) >= 7, painted
    for ln in body:
        assert re.search(r"\d+[smhd] ago$", ln), (ln, painted)
    assert "⏸ 2 waiting" in painted[0], painted[0]
    h.quit()


# -- 4: pane.json goes with the pane -----------------------------------------------------------------------

@pytest.fixture
def herdr(monkeypatch):
    calls = []
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w9")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setattr(runs_pane, "_sh", lambda run, argv: calls.append(argv) or (0, "", ""))
    return calls


def _pane(tmp_path, pane_id):
    pj = tmp_path / ".superlite" / "runs-tui" / "pane.json"
    pj.parent.mkdir(parents=True, exist_ok=True)
    pj.write_text(json.dumps({"backend": "herdr", "pane_id": pane_id, "owner_pid": 1, "opened": T0}))
    return pj


def test_self_close_deletes_this_panes_record(tmp_path, herdr):
    pj = _pane(tmp_path, "w9")
    h = Harness(tmp_path, welcomed=True).start()
    h.quit()
    assert ["herdr", "pane", "close", "w9"] in herdr
    assert not pj.exists()


def test_self_close_keeps_another_panes_record(tmp_path, herdr):
    pj = _pane(tmp_path, "w1")
    h = Harness(tmp_path, welcomed=True).start()
    h.quit()
    assert pj.exists()


def test_eof_exit_deletes_this_panes_record(tmp_path, herdr):
    pj = _pane(tmp_path, "w9")
    h = Harness(tmp_path, welcomed=True).start()
    h.keys.append(b"")  # the terminal went away
    h.thread.join(5)
    assert not h.thread.is_alive()
    assert not pj.exists()


def test_open_without_owner_pid_uses_session_pid(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(runs_pane, "session_pid", lambda start=None, ps=None: 777 if start is None else start + 1)
    monkeypatch.setattr(runs_pane, "verb", lambda root, argv, cmd, owner_pid, **kw: seen.update(cmd=cmd, owner=owner_pid) or "ok")
    assert runs_tui.main(["--root", str(tmp_path), "open", "--if-auto"]) == 0
    assert seen["owner"] == 777 and seen["cmd"].endswith("--owner-pid 777")
    # an explicit pid (hook $PPID, maybe a wrapper shell) is re-resolved too
    assert runs_tui.main(["--root", str(tmp_path), "--owner-pid", "10", "open"]) == 0
    assert seen["owner"] == 11


# -- integrated: today's cloud (no /api/runs, no /api/events) through cloud_fake --

def _iso(t, z=False):
    from datetime import datetime, timezone
    s = datetime.fromtimestamp(t, timezone.utc).isoformat()
    return s.replace("+00:00", "Z") if z else s


def test_old_cloud_lists_tasks_and_polls(tmp_path):
    """F-FR-6: GET /api/runs and /api/events 404 -> list via /api/tasks, ISO dates parsed, header '◐ polling'."""
    import cloud_fake
    import cloud_factory
    import runs_app

    def task(tid, name, status, age, z=False):
        return {"id": tid, "name": name, "owner": "m_1", "status": status, "agent": "claude",
                "created": _iso(T0 - age - 60, z), "updated": _iso(T0 - age - 0.553196, z)}

    tasks = [task("t_1", "fresh-fix", "running", 3 * 3600), task("t_2", "two-days", "done", 2 * 86400, z=True),
             task("t_3", "old-report", "done", 20 * 86400)]
    routes = {("GET", "/api/tasks"): tasks, ("GET", "/api/tasks/fresh-fix"): tasks[0],
              ("GET", "/api/tasks/fresh-fix/events"): []}
    url, stop = cloud_fake.serve(routes)
    try:
        d = tmp_path / ".superlite" / "runs-tui"
        d.mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"welcomed": True, "filters": {"window": "30d"}}))
        prov = runs_tui._adapt(cloud_factory.CloudFactory(url, "slc_test_tok_0123456789abcdef"))
        clock = Clock(T0)
        app = runs_app.App(prov, tmp_path, clock, lambda: (52, ROWS))
        keys = []
        r = runs_tui.Runtime(app, prov, out=io.StringIO(), raw_factory=lambda: KeyRaw(keys), clock=clock,
                             sleep=lambda t: r.stop.wait(0.01), interval=0.01, ready=lambda: bool(keys),
                             alive=lambda pid: True, root=tmp_path)
        th = threading.Thread(target=r.run, daemon=True)
        th.start()
        assert wait_for(lambda: app.conn == "polling")
        with r.lock:
            lines = app.screen()
        assert "◐ polling" in lines[0] and ("3/3" in lines[0] or "3 of 3" in lines[0]), lines[0]
        body = "\n".join(lines)
        for name, age in (("fresh-fix", "3h ago"), ("two-days", "2d ago"), ("old-report", "20d ago")):
            ln = next((x for x in lines[1:] if name in x), None)
            assert ln is not None and age in ln, repr([x[-30:] for x in lines[2:8]])
        keys.append(b"q")
        th.join(5)
        assert not th.is_alive()
        paths = [p for _, p, _ in stop.requests]
        assert paths.count("/api/runs") == 1 and "/api/events" not in paths  # the 404 is remembered: poll /api/tasks
    finally:
        stop()


def test_streamed_to_event_flips_row_word(tmp_path):
    import cloud_stream
    import runs_app
    d = tmp_path / ".superlite" / "runs-tui"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"welcomed": True}))
    clock = Clock(T0)
    fake = runs_fake.FakeFactory(clock=clock)
    app = runs_app.App(fake, tmp_path, clock, lambda: (COLS, ROWS))
    app.refresh()
    ref = next(r["ref"] for r in app.model.visible() if r["status"] == "running")
    name = ref.split("/")[-1]
    frame = ('id: 42\nevent: status\ndata: {"run":"%s","ref":"%s","to":"waiting"}\n\n' % (name, ref))
    fr = next(cloud_stream._frames(frame.encode().splitlines(keepends=True)))
    app.event({"id": 42, "kind": fr["event"], "data": cloud_stream._decode(fr, 0)[1]})
    key = name if len(name) <= 14 else name[:12]
    ln = next(x for x in app.screen()[1:] if f" {key}" in x)
    assert "waiting" in ln and "running" not in ln


# -- Copilot PR #85 (F-CP-C) ---------------------------------------------------------------------------------------

def _reader_keys(chunks, settle=0.3):
    r = rt(chunks=chunks)
    r.raw = r.raw_factory()
    t = threading.Thread(target=r._reader, daemon=True)
    t.start()
    time.sleep(settle)
    r.stop.set()
    t.join(2)
    out = []
    while not r.q.empty():
        out.append(r.q.get())
    return out


def test_split_escape_sequences_stay_whole():
    """4921809612: an arrow split across reads is one key, not Escape + '[' + 'A'; a lone ESC still arrives."""
    assert _reader_keys([b"\x1b", b"[A"]) == ["\x1b[A"]
    assert _reader_keys([b"\x1bO", b"B"]) == ["\x1bOB"]
    assert _reader_keys([b"x\x1b[5", b"~y"]) == ["x", "\x1b[5~", "y"]
    assert _reader_keys([b"\x1b"]) == ["\x1b"]


def test_owner_follows_pane_record(monkeypatch, tmp_path):
    """4921809643/4922612926: after a hand-over the pane lives while the new owner does, though the old one died."""
    r = rt(owner_pid=111, alive=lambda pid: pid == 222, owner_of=lambda: 222)
    assert r.tick(100.0) is None
    r = rt(owner_pid=111, alive=lambda pid: pid == 222, owner_of=lambda: None)
    assert r.tick(100.0) == "owner"
    pj = tmp_path / ".superlite" / "runs-tui" / "pane.json"
    pj.parent.mkdir(parents=True)
    pj.write_text(json.dumps({"backend": "herdr", "pane_id": "w9", "owner_pid": 222}))
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "w9")
    r = rt(owner_pid=111, alive=lambda pid: pid == 222, root=tmp_path)  # default lookup reads pane.json
    assert r.tick(100.0) is None
    pj.write_text(json.dumps({"backend": "herdr", "pane_id": "w9", "owner_pid": 333}))
    assert r.tick(100.0) == "owner"


def test_backoff_with_generator_stream():
    """4921809684: a generator fails inside _consume; the backoff still grows 1/2/4/8."""
    class GenProv(Prov):
        def workspace_events(self, after=0):
            self.calls.append(("events", after))
            raise err(None, "network")
            yield  # a generator, like cloud_client's

    r = rt(prov=GenProv())
    sleeps = []

    def sleep(t):
        sleeps.append(t)
        if len(sleeps) == 5:
            r.stop.set()

    r.sleep = sleep
    r.stream_loop()
    assert sleeps == [1, 2, 4, 8, 8]


def test_prefer_is_a_verb(monkeypatch, tmp_path, capsys):
    """4921809561: `runs_tui prefer off` writes the preference; it never launches the app."""
    import agent_specs
    import term_io
    monkeypatch.setattr(term_io, "supported", lambda i, o: pytest.fail("launched the app"))
    assert runs_tui.main(["--root", str(tmp_path), "prefer", "off"]) == 0
    assert capsys.readouterr().out.strip() == "prefer: off"
    assert json.loads(agent_specs.preferences_path().read_text())["runs_tui_auto"] is False


class FakeConsole:
    """kernel32 stand-in for the Windows stdin poll: records are (EventType, bKeyDown, uChar)."""

    def __init__(self, records):
        self.records, self.waits = list(records), []

    def GetStdHandle(self, n):
        return 7

    def WaitForSingleObject(self, h, ms):
        self.waits.append(ms)
        return 0 if self.records else 258  # WAIT_TIMEOUT

    def PeekConsoleInputW(self, h, buf, n, ref):
        got = self.records[:n]
        for rec, (typ, down, ch) in zip(buf, got):
            rec.EventType, rec.Event.KeyEvent.bKeyDown, rec.Event.KeyEvent.uChar = typ, down, ch
        ref._obj.value = len(got)
        return 1

    def ReadConsoleInputW(self, h, buf, n, ref):
        del self.records[:n]
        ref._obj.value = n
        return 1


def test_windows_ready_is_bounded():
    """4922612987: the Windows poll waits at most 0.1 s and is True only for a character ReadConsoleW returns,
    so the reader never parks in ReadConsoleW holding read_lock while a hand-off waits."""
    stdin = type("S", (), {"fileno": lambda self: 0})()
    k = FakeConsole([])
    ready = runs_tui._stdin_ready(stdin, kernel32=k)
    assert ready() is False and k.waits == [100]
    k.records = [(1, 0, ord("a")), (16, 0, 0), (1, 1, 0)]  # key-up, focus, shift-down: nothing to read
    assert ready() is False and k.records == []  # drained, so the next poll does not spin on them
    k.records = [(1, 1, 0), (1, 1, ord("x"))]
    assert ready() is True and len(k.records) == 2  # left for ReadConsoleW
    assert all(ms == 100 for ms in k.waits)


def test_runtime_poll_and_reload_reach_the_open_detail(tmp_path):
    """Copilot 4921809757 at runtime: _apply_runs (poll) and _load (reconnect) go through the App, so an open
    detail sees the new status/waiting_on."""
    import runs_app
    d = tmp_path / ".superlite" / "runs-tui"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"welcomed": True}))
    clock = Clock(T0)
    fake = runs_fake.FakeFactory(clock=clock)
    app = runs_app.App(fake, tmp_path, clock, lambda: (COLS, ROWS))
    for _ in range(80):
        if "swarm-lint" in app.model.selected()["ref"]:
            break
        app.key("down")
    app.key("enter")
    assert app.detail.mode() == "nudge"
    r = runs_tui.Runtime(app, fake, out=io.StringIO(), raw_factory=lambda: None, clock=clock, root=tmp_path)
    row = dict(app.model._runs[app.detail.ref], status="waiting", waiting_on="question")
    r._apply_runs([row])
    assert app.detail.mode() == "answer"
    r._apply_runs([dict(row, status="running", waiting_on=None)])
    assert app.detail.mode() == "nudge"
    fake.visible_runs = lambda: [dict(row)]
    r._load()
    assert app.detail.mode() == "answer"


def test_stream_picks_up_a_reopened_run_after_a_clean_end(tmp_path):
    """A run reopened while the workspace stream is between connections: the next connection carries its queued
    status to the open detail and the list, so the box leaves reopen mode."""
    import runs_app
    d = tmp_path / ".superlite" / "runs-tui"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"welcomed": True}))
    clock = Clock(T0)
    fake = runs_fake.FakeFactory(clock=clock, script=False)
    app = runs_app.App(fake, tmp_path, clock, lambda: (COLS, ROWS))
    for _ in range(80):
        if "cache-warmup" in app.model.selected()["ref"]:
            break
        app.key("down")
    app.key("enter")
    assert app.detail.mode() == "reopen"
    r = runs_tui.Runtime(app, fake, out=io.StringIO(), raw_factory=lambda: None, clock=clock, root=tmp_path)
    ends = []

    def sleep(t):
        ends.append(t)
        if len(ends) == 1:
            assert fake.nudge(app.detail.ref, "try again") == "reopened"  # reopened elsewhere (another client)
        else:
            r.stop.set()

    r.sleep = sleep
    r.stream_loop()
    assert ends == [1.0, 1.0]  # two clean ends: the stream asked again after the first
    assert app.detail.run["status"] == "queued" and app.detail.mode() == "nudge"
    assert app.model._runs[app.detail.ref]["status"] == "queued"


def test_innomd_watches_the_file_without_plan_view(monkeypatch):
    monkeypatch.setitem(sys.modules, "plan_view", None)  # its import fails
    assert runs_tui.Runtime._innomd_cmd("/t/p.md") == ["innomd", "-W", "/t/p.md"]


# -- draining queued keys --------------------------------------------------------------------------------

def looped(monkeypatch, items, app=None, drain_s=60.0, **kw):
    """A runtime whose queue already holds items; draws are counted, not painted."""
    monkeypatch.setattr(runs_tui, "DRAIN_S", drain_s, raising=False)
    r = rt(app=app, **kw)
    r.draws = []
    r._last = "painted"

    def draw():
        r._last = "painted"
        r.draws.append(list(r.app.seen))
    r.draw = draw
    for i in items:
        r.q.put(i)
    return r


def test_queued_keys_are_handled_in_order_before_one_redraw(monkeypatch):
    r = looped(monkeypatch, [*"abc", runs_tui._WAKE, *"de", runs_tui._EOF])
    assert r._loop() is None
    assert r.draws == [list("abcde")]  # one frame, with every key in it, before the end of input


def test_quit_in_a_burst_drops_the_keys_behind_it(monkeypatch):
    r = looped(monkeypatch, ["a", "q", "b"], app=App(keys={"q": "quit"}))
    assert r._loop() == "quit" and r.app.seen == ["a", "q"]


def test_slow_keys_still_redraw_between_them(monkeypatch):
    r = looped(monkeypatch, [*"abc", runs_tui._EOF], drain_s=0.0)
    assert r._loop() is None
    assert r.draws == [["a"], ["a", "b"], ["a", "b", "c"]]


def test_a_hand_off_redraws_before_the_next_key(monkeypatch):
    ran = []
    r = looped(monkeypatch, ["a", "o", "b", runs_tui._EOF], app=App(keys={"o": "innomd:/x.md"}), run_cmd=ran.append)
    r._enter_raw()
    r._last = "painted"  # run() draws before the first key
    assert r._loop() is None
    assert len(ran) == 1 and r.draws == [["a", "o"], ["a", "o", "b"]]


def test_a_pasted_line_break_in_a_burst_is_not_enter(monkeypatch):
    r = looped(monkeypatch, ["\x1b[200~", "a", "\r", "b", "\x1b[201~", "\r", runs_tui._EOF])
    assert r._loop() is None
    assert r.app.seen == ["a", " ", "b", "enter"] and len(r.draws) == 1


def test_a_dead_owner_ends_the_loop_after_the_burst(monkeypatch):
    r = looped(monkeypatch, [*"ab"], owner_pid=4242, alive=lambda pid: False)
    assert r._loop() == "owner" and r.app.seen == ["a", "b"]


def test_a_long_hand_off_does_not_count_as_idle(monkeypatch):
    t = [100.0]
    r = looped(monkeypatch, ["o", "b", runs_tui._EOF], app=App(keys={"o": "innomd:/x.md"}), clock=lambda: t[0],
               run_cmd=lambda argv: t.__setitem__(0, t[0] + 5000))
    m = r.app.model
    m.idle_left = lambda now: m.idle_s - (now - m.touched[-1])
    r._enter_raw()
    r._last = "painted"
    assert r._loop() is None and r.app.seen == ["o", "b"]


def test_a_slow_first_key_ends_the_burst(monkeypatch):
    r = looped(monkeypatch, [*"ab", runs_tui._EOF], drain_s=0.03)
    t = [0.0]
    monkeypatch.setattr(runs_tui, "time", type("Time", (), {"monotonic": staticmethod(lambda: t[0])}))
    real = r.app.key
    r.app.key = lambda k: (t.__setitem__(0, t[0] + 0.1), real(k))[1]  # each key takes 100 ms
    assert r._loop() is None
    assert r.draws == [["a"], ["a", "b"]]


@pytest.mark.skipif(not hasattr(__import__("signal"), "SIGWINCH"), reason="no SIGWINCH")
def test_resize_signal_never_waits_on_the_event_queue():
    """A resize lands while the main loop is inside q.get(): the handler must not wait on the queue's lock,
    which the interrupted main thread holds (a hang that froze the pane on its welcome screen)."""
    import signal
    r = rt(signals=True)
    saved: dict = {}
    r._install_signals(saved)
    try:
        handler = signal.getsignal(signal.SIGWINCH)
        held = getattr(r.q, "mutex", None)  # what an interrupted q.get() holds, if the queue has one
        if held is not None:
            held.acquire()
        try:
            t = threading.Thread(target=handler, args=(signal.SIGWINCH, None), daemon=True)
            t.start()
            t.join(2)
            assert not t.is_alive(), "the SIGWINCH handler blocked on the event queue"
        finally:
            if held is not None:
                held.release()
        assert r.q.get_nowait() is runs_tui._WAKE
    finally:
        r._restore_signals(saved)
