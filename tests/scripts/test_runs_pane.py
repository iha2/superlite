import json
import os
import subprocess

import pytest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import runs_pane  # noqa: E402


class Fake:
    def __init__(self, replies=None, rc_default=0):
        self.calls = []
        self.replies = replies or {}
        self.rc_default = rc_default

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        for key, (rc, out, err) in self.replies.items():
            if key in " ".join(argv):
                return subprocess.CompletedProcess(argv, rc, out, err)
        return subprocess.CompletedProcess(argv, self.rc_default, "", "")


HERDR = {"HERDR_ENV": "1", "HERDR_PANE_ID": "p-self"}
TMUX = {"TMUX": "/tmp/tmux-1/default,1,0"}
SPLIT = json.dumps({"result": {"pane": {"pane_id": "p-9"}}})


def rec(root):
    return json.loads((root / ".superlite/runs-tui/pane.json").read_text())


def test_backend():
    assert runs_pane.backend(HERDR) == "herdr"
    assert runs_pane.backend(TMUX) == "tmux"
    assert runs_pane.backend({"HERDR_ENV": "1", "TMUX": "x"}) == "herdr"
    assert runs_pane.backend({}) is None


def test_open_herdr(tmp_path):
    f = Fake({"pane split": (0, SPLIT, "")})
    out = runs_pane.open_pane(tmp_path, "py tui", 42, env=HERDR, run=f)
    assert out == "opened p-9"
    assert f.calls[0] == ["herdr", "pane", "split", "p-self", "--direction", "right", "--no-focus"]
    assert f.calls[1] == ["herdr", "pane", "run", "p-9", "py tui"]
    r = rec(tmp_path)
    assert (r["backend"], r["pane_id"], r["owner_pid"]) == ("herdr", "p-9", 42)
    assert "opened" in r


def test_open_tmux(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    out = runs_pane.open_pane(tmp_path, "py tui", 7, env=TMUX, run=f)
    assert out == "opened %5"
    assert f.calls[0] == ["tmux", "split-window", "-h", "-d", "-P", "-F", "#{pane_id}", "py tui"]
    assert rec(tmp_path)["backend"] == "tmux"


def test_open_idempotent(tmp_path):
    f = Fake({"pane split": (0, SPLIT, "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=f)
    f.calls.clear()
    out = runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=f)
    assert out == "already open p-9"
    assert f.calls == [["herdr", "pane", "get", "p-9"]]


def test_owner_pid_updated(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f)
    assert runs_pane.open_pane(tmp_path, "c", 99, env=TMUX, run=f) == "already open %5"
    assert rec(tmp_path)["owner_pid"] == 99


def test_stale_record_reopens(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f)
    g = Fake({"display": (1, "", "no pane"), "split-window": (0, "%8\n", "")})
    assert runs_pane.open_pane(tmp_path, "c", 2, env=TMUX, run=g) == "opened %8"
    assert rec(tmp_path)["pane_id"] == "%8"


def test_no_multiplexer(tmp_path):
    f = Fake()
    out = runs_pane.open_pane(tmp_path, "c", 1, env={}, run=f)
    assert out == "no multiplexer: run superlite-cli runs_tui"
    assert f.calls == []
    assert not (tmp_path / ".superlite").exists()


def test_close(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f)
    f.calls.clear()
    assert runs_pane.close_pane(tmp_path, env=TMUX, run=f) == "closed %5"
    assert f.calls == [["tmux", "kill-pane", "-t", "%5"]]
    assert not (tmp_path / ".superlite/runs-tui/pane.json").exists()
    h = Fake({"pane split": (0, SPLIT, "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=h)
    h.calls.clear()
    runs_pane.close_pane(tmp_path, env=HERDR, run=h)
    assert h.calls == [["herdr", "pane", "close", "p-9"]]


def test_close_holds_pane_lock(tmp_path, monkeypatch):
    """Regression (Copilot 4922809059): the owner read, the close and the unlink run under open_pane's lock."""
    f = Fake({"split-window": (0, "%5\n", "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f)
    held = []
    real = runs_pane._Lock

    class Spy(real):
        def __enter__(self):
            held.append(True)
            return super().__enter__()

        def __exit__(self, *exc):
            held.append(False)
            return super().__exit__(*exc)

    seen = []
    read = runs_pane._read
    monkeypatch.setattr(runs_pane, "_Lock", Spy)
    monkeypatch.setattr(runs_pane, "_read", lambda p: seen.append(("read", held[-1:] == [True])) or read(p))
    g = Fake()
    g.__class__ = type("G", (Fake,), {"__call__": lambda self, argv, **kw: seen.append(("kill", held[-1:] == [True]))
                                      or Fake.__call__(self, argv, **kw)})
    assert runs_pane.close_pane(tmp_path, env=TMUX, run=g, owner=1) == "closed %5"
    assert ("read", True) in seen and ("kill", True) in seen
    assert all(ok for _, ok in seen)


def test_close_nothing(tmp_path):
    f = Fake()
    assert runs_pane.close_pane(tmp_path, env=TMUX, run=f) == "nothing open"
    assert f.calls == []


def test_self_close():
    f = Fake()
    runs_pane.self_close(env=HERDR, run=f)
    assert f.calls == [["herdr", "pane", "close", "p-self"]]
    g = Fake()
    runs_pane.self_close(env=TMUX, run=g)
    runs_pane.self_close(env={}, run=g)
    assert g.calls == []


def test_alive():
    assert runs_pane.alive(os.getpid())
    assert not runs_pane.alive(0)
    assert not runs_pane.alive(-5)
    assert not runs_pane.alive(2 ** 22 + 99999999)


def test_auto_verbs(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    v = lambda *a, **k: runs_pane.verb(tmp_path, list(a), "c", 1, env=TMUX, run=f, **k)
    assert v("auto", "status") == "auto: on (default)"
    assert v("open", "--if-auto").startswith("opened")
    assert v("auto", "off") == "auto: off"
    assert json.loads((tmp_path / ".superlite/runs-tui/state.json").read_text())["auto"] is False
    assert not (tmp_path / ".superlite/runs-tui/pane.json").exists()
    assert v("open", "--if-auto") == "auto off"
    assert v("auto", "status") == "auto: off"
    assert v("auto", "on") == "auto: on"
    assert v("open").startswith("opened")
    assert v("close").startswith("closed")
    assert v("bogus").startswith("usage")


def test_clean(tmp_path):
    p = tmp_path / ".superlite/runs-tui/plans/r"
    p.mkdir(parents=True)
    (p / "a.md").write_text("x")
    out = runs_pane.verb(tmp_path, ["clean"], "c", 1, env={}, run=Fake())
    assert out == "cleaned"
    assert not (tmp_path / ".superlite/runs-tui/plans").exists()


def test_subprocess_failure_never_raises(tmp_path):
    f = Fake(rc_default=1, replies={"split": (1, "", "boom")})
    assert runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f) == "open failed: boom"
    assert runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=f) == "open failed: boom"

    def raising(argv, **kw):
        raise FileNotFoundError("no tmux")

    assert runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=raising).startswith("open failed:")
    runs_pane.self_close(env=HERDR, run=raising)
    # bad json from herdr
    g = Fake({"pane split": (0, "not json", "")})
    assert runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=g).startswith("open failed:")
    # corrupt records and close failure
    d = tmp_path / ".superlite/runs-tui"
    d.mkdir(parents=True, exist_ok=True)
    (d / "pane.json").write_text("{bad")
    assert runs_pane.close_pane(tmp_path, env=TMUX, run=raising) == "nothing open"
    (d / "pane.json").write_text(json.dumps({"backend": "tmux", "pane_id": "%1", "owner_pid": 1}))
    assert runs_pane.close_pane(tmp_path, env=TMUX, run=raising).startswith("closed")


def test_writes_only_under_runs_tui(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    runs_pane.open_pane(tmp_path, "c", 1, env=TMUX, run=f)
    runs_pane.verb(tmp_path, ["auto", "off"], "c", 1, env=TMUX, run=f)
    runs_pane.verb(tmp_path, ["clean"], "c", 1, env=TMUX, run=f)
    files = {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()}
    assert files == {".superlite/runs-tui/state.json", ".superlite/runs-tui/pane.lock"}


def test_herdr_current_without_pane_id(tmp_path):
    f = Fake({"pane split": (0, SPLIT, "")})
    runs_pane.open_pane(tmp_path, "c", 1, env={"HERDR_ENV": "1"}, run=f)
    assert f.calls[0] == ["herdr", "pane", "split", "--current", "--direction", "right", "--no-focus"]


def test_herdr_falls_back_to_focused_pane(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(list(argv))
        if argv[:3] == ["herdr", "pane", "split"] and argv[3] == "p-self":
            return subprocess.CompletedProcess(argv, 1, "", "gone")
        if argv[:3] == ["herdr", "pane", "list"]:
            out = json.dumps({"result": {"panes": [{"pane_id": "p-1"}, {"pane_id": "p-2", "focused": True}]}})
            return subprocess.CompletedProcess(argv, 0, out, "")
        if argv[:3] == ["herdr", "pane", "split"]:
            return subprocess.CompletedProcess(argv, 0, SPLIT, "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert runs_pane.open_pane(tmp_path, "c", 1, env=HERDR, run=run) == "opened p-9"
    assert ["herdr", "pane", "split", "p-2", "--direction", "right", "--no-focus"] in calls


def test_auto_precedence(tmp_path):
    import agent_specs
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    st = tmp_path / ".superlite/runs-tui/state.json"
    st.parent.mkdir(parents=True)
    status = lambda env=None: runs_pane.verb(tmp_path, ["auto", "status"], "c", 1, env=env or {}, run=Fake())
    assert status() == "auto: on (default)"
    prefs.write_text(json.dumps({"runs_tui_auto": False}))
    assert status() == "auto: off (preferences)"
    st.write_text(json.dumps({"auto": True}))
    assert status() == "auto: on"  # state beats preferences
    assert status({"SUPERLITE_NO_RUNS_PANE": "1"}) == "auto: off (env)"  # env beats state
    st.unlink()
    prefs.write_text(json.dumps({"runs_tui_auto": True}))
    assert status() == "auto: on (preferences)"
    prefs.write_text("{bad")
    assert status() == "auto: on (default)"


def test_if_auto_respects_env_opt_out(tmp_path):
    f = Fake({"split-window": (0, "%5\n", "")})
    env = dict(TMUX, SUPERLITE_NO_RUNS_PANE="1")
    assert runs_pane.verb(tmp_path, ["open", "--if-auto"], "c", 1, env=env, run=f) == "auto off"
    assert f.calls == []
    assert runs_pane.verb(tmp_path, ["open"], "c", 1, env=env, run=f).startswith("opened")


def test_verb_never_raises(tmp_path):
    def boom(argv, **kw):
        raise RuntimeError("x")

    assert isinstance(runs_pane.verb(tmp_path, ["open", "--if-auto"], "c", 1, env=TMUX, run=boom), str)
    assert isinstance(runs_pane.verb(None, ["open"], "c", 1, env=TMUX, run=boom), str)


def _ps(table):
    return lambda pid: table.get(pid)


def test_session_pid_finds_harness_skipping_shells():
    t = {10: (9, "/usr/local/bin/bash"), 9: (8, "-zsh"), 8: (7, "/usr/local/bin/claude"), 7: (1, "/sbin/launchd")}
    assert runs_pane.session_pid(10, _ps(t)) == 8


def test_session_pid_harness_beyond_non_shell():
    t = {10: (9, "uv"), 9: (8, "node"), 8: (7, "bash"), 7: (6, "codex"), 6: (1, "login")}
    assert runs_pane.session_pid(10, _ps(t)) == 7


def test_session_pid_no_harness_uses_nearest_non_shell():
    t = {10: (9, "bash"), 9: (8, "python3.12"), 8: (7, "tmux: server"), 7: (1, "launchd")}
    assert runs_pane.session_pid(10, _ps(t)) == 8


def test_session_pid_all_shells_or_ps_failure_returns_start():
    assert runs_pane.session_pid(10, _ps({10: (9, "bash"), 9: (1, "sh")})) == 10
    assert runs_pane.session_pid(10, _ps({})) == 10

    def boom(pid):
        raise OSError("no ps")

    assert runs_pane.session_pid(10, boom) == 10


def test_session_pid_loop_bound():
    calls = []

    def ps(pid):
        calls.append(pid)
        return (pid % 2 + 2, "bash")  # 2<->3 cycle, never reaches a harness

    assert runs_pane.session_pid(2, ps) == 2
    assert len(calls) <= runs_pane.MAX_HOPS


def test_session_pid_default_start_is_parent(monkeypatch):
    seen = []
    monkeypatch.setattr(os, "getppid", lambda: 555)
    runs_pane.session_pid(ps=lambda pid: seen.append(pid))
    assert seen == [555]


# -- F-FR-3: the suite must never open (or close) a real herdr/tmux pane -------------------------------------

def test_real_subprocess_refused_under_pytest(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(runs_pane.subprocess, "run", lambda *a, **k: calls.append(a) or pytest.fail("real subprocess"))
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "p-dev")
    assert runs_pane.open_pane(tmp_path, "c", 1) == "open failed: refused under pytest"
    assert runs_pane.verb(tmp_path, ["open"], "c", 1) == "open failed: refused under pytest"
    runs_pane.self_close()  # would close the developer's own pane
    assert calls == []


def test_conftest_strips_multiplexer_vars():
    import conftest
    assert set(conftest.MUX_VARS) >= {"HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "TMUX",
                                       "TMUX_PANE"}
    assert not [k for k in conftest.MUX_VARS if k in os.environ]
    assert os.environ.get("SUPERLITE_NO_RUNS_PANE") == "1"


def test_e2e_env_drops_multiplexer(monkeypatch, tmp_path):
    import factory_e2e
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "p-dev")
    monkeypatch.setenv("TMUX", "/tmp/x,1,0")
    env = factory_e2e.env(tmp_path)
    assert not [k for k in env if k.startswith(("HERDR_", "TMUX"))]
    assert env["SUPERLITE_NO_RUNS_PANE"] == "1"


# -- Copilot PR #85 (F-CP-C) ---------------------------------------------------------------------------------------

class FakeK32:
    """kernel32 stand-in for the read-only Windows liveness probe."""

    def __init__(self, handle=9, code=259):
        self.handle, self.code, self.closed = handle, code, []

    def OpenProcess(self, access, inherit, pid):
        self.access = access
        return self.handle

    def GetExitCodeProcess(self, h, ref):
        ref._obj.value = self.code
        return 1

    def CloseHandle(self, h):
        self.closed.append(h)


def test_alive_windows_never_signals(monkeypatch):
    """4922612778: on Windows os.kill(pid, 0) is CTRL_C_EVENT; liveness asks OpenProcess/GetExitCodeProcess."""
    def boom(*a):
        raise AssertionError("os.kill must not run on Windows")
    k = FakeK32()
    assert runs_pane.alive(1234, kernel32=k) is True and k.closed == [9] and k.access == 0x1000
    assert runs_pane.alive(1234, kernel32=FakeK32(code=0)) is False  # exited
    assert runs_pane.alive(1234, kernel32=FakeK32(handle=0)) is False  # no such process
    with monkeypatch.context() as m:
        seen = []
        m.setattr(runs_pane, "_win_alive", lambda pid, k=None: seen.append(pid) or True)
        m.setattr(os, "kill", boom)
        m.setattr(os, "name", "nt")
        assert runs_pane.alive(55) is True
    assert seen == [55]


@pytest.mark.skipif(os.name != "nt", reason="real kernel32")
def test_alive_windows_real():
    assert runs_pane.alive(os.getpid()) is True
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert runs_pane.alive(p.pid) is False


def test_open_is_serialized_across_callers(tmp_path):
    """4921809332: overlapping opens split once; the second reuses the recorded pane."""
    import threading
    import time
    n = []

    def run(argv, **kw):
        if "split-window" in argv:
            n.append(1)
            time.sleep(0.2)  # wide window for a racing caller
            return subprocess.CompletedProcess(argv, 0, f"%{len(n)}\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    outs = []
    ts = [threading.Thread(target=lambda o=o: outs.append(runs_pane.open_pane(tmp_path, "c", o, env=TMUX, run=run)))
          for o in (1, 2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert len(n) == 1, outs
    assert sorted(o.split()[0] for o in outs) == ["already", "opened"]


def test_close_if_owner_keeps_a_handed_over_pane(tmp_path):
    """4921809423: SessionEnd of a session that no longer owns the pane leaves it open; bare close always closes."""
    pj = tmp_path / ".superlite/runs-tui/pane.json"
    pj.parent.mkdir(parents=True)
    pj.write_text(json.dumps({"backend": "tmux", "pane_id": "%5", "owner_pid": 222}))
    f = Fake()
    assert runs_pane.verb(tmp_path, ["close", "--if-owner"], "c", 111, env=TMUX, run=f).startswith("kept %5")
    assert f.calls == [] and pj.exists()
    assert runs_pane.verb(tmp_path, ["close", "--if-owner"], "c", 222, env=TMUX, run=f) == "closed %5"
    assert not pj.exists()
    pj.write_text(json.dumps({"backend": "tmux", "pane_id": "%6", "owner_pid": 222}))
    assert runs_pane.verb(tmp_path, ["close"], "c", 111, env=TMUX, run=f) == "closed %6"


def test_prefer_writes_global_preference(tmp_path):
    """4921809561: prefer on|off sets runs_tui_auto for every project."""
    import agent_specs
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps({"agent_specs": True}))
    assert runs_pane.verb(tmp_path, ["prefer", "off"], "c", 1, env={}, run=Fake()) == "prefer: off"
    assert json.loads(prefs.read_text()) == {"agent_specs": True, "runs_tui_auto": False}
    assert runs_pane.verb(tmp_path, ["auto", "status"], "c", 1, env={}, run=Fake()) == "auto: off (preferences)"
    assert runs_pane.verb(tmp_path, ["prefer", "on"], "c", 1, env={}, run=Fake()) == "prefer: on"
    assert json.loads(prefs.read_text())["runs_tui_auto"] is True


def test_owner_of_reads_this_panes_record(tmp_path):
    """4921809643/4922612926: the running pane learns its current owner from pane.json."""
    pj = tmp_path / ".superlite/runs-tui/pane.json"
    pj.parent.mkdir(parents=True)
    pj.write_text(json.dumps({"backend": "herdr", "pane_id": "p-self", "owner_pid": 222}))
    assert runs_pane.owner_of(tmp_path, HERDR) == 222
    assert runs_pane.owner_of(tmp_path, {"HERDR_ENV": "1", "HERDR_PANE_ID": "other"}) is None
    assert runs_pane.owner_of(None, HERDR) is None
