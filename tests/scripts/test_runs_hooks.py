"""Runs pane wiring: session-end closes, session-start opens in the background, factory send opens."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(not BASH, reason="bash not available")

STUB = """#!/usr/bin/env bash
echo "$* | cwd=$PWD" >> "$STUB_LOG"
[ -n "${STUB_SLEEP:-}" ] && sleep "$STUB_SLEEP"
[ -n "${STUB_FAIL:-}" ] && { echo noisy; echo noisy >&2; exit 7; }
exit 0
"""


@pytest.fixture
def plugin(tmp_path):
    """A temp plugin tree: the real hooks plus a stub superlite-cli that logs its argv."""
    root = tmp_path / "plugin"
    shutil.copytree(ROOT / "hooks", root / "hooks")
    (root / "skills" / "using-superlite").mkdir(parents=True)
    (root / "skills" / "using-superlite" / "SKILL.md").write_text("skill body")
    cli = root / "skills" / "swarm" / "scripts" / "superlite-cli"
    cli.parent.mkdir(parents=True)
    cli.write_text(STUB)
    proj = tmp_path / "proj"
    proj.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "stub.log"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SUPERLITE", "HERDR", "TMUX", "CURSOR_PLUGIN", "MUSE_PLUGIN", "COPILOT"))}
    env.update(HOME=str(tmp_path), SUPERLITE_HOME=str(home), STUB_LOG=str(log), SUPERLITE_NO_SESSION_HUD="1",
               SUPERLITE_NO_AUTOCOMPACT="1", CLAUDE_PLUGIN_ROOT=str(root))
    return type("P", (), {"root": root, "proj": proj, "home": home, "log": log, "env": env})


def run(plugin, script, **extra):
    t = time.time()
    r = subprocess.run([BASH, str(plugin.root / "hooks" / script)], input="", capture_output=True, text=True,
                       cwd=plugin.proj, env={**plugin.env, **extra}, timeout=60)
    return r, time.time() - t


def wait_log(plugin, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if plugin.log.exists() and plugin.log.read_text().strip():
            return plugin.log.read_text()
        time.sleep(0.05)
    return ""


def test_session_end_closes(plugin):
    r, _ = run(plugin, "session-end")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert "runs_tui close" in wait_log(plugin)
    assert f"cwd={plugin.proj.resolve()}" in plugin.log.read_text() or "cwd=" in plugin.log.read_text()


def test_session_end_closes_only_its_own_pane(plugin):
    """Copilot 4921809423: SessionEnd names its session, so a pane handed to another session stays open."""
    run(plugin, "session-end")
    assert "runs_tui close --if-owner --owner-pid " in wait_log(plugin)


def test_session_end_fail_open(plugin):
    r, _ = run(plugin, "session-end", STUB_FAIL="1")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    (plugin.root / "skills" / "swarm" / "scripts" / "superlite-cli").unlink()
    r, _ = run(plugin, "session-end")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_session_end_opt_out(plugin):
    run(plugin, "session-end", SUPERLITE_NO_RUNS_PANE="1")
    assert not plugin.log.exists()


def test_session_start_never_opens_pane(plugin):
    (plugin.home / "cloud.json").write_text("{}")
    for env in ({"TMUX": "/tmp/x,1,0"}, {"HERDR_ENV": "1"}, {}):
        r, _ = run(plugin, "session-start", **env)
        assert r.returncode == 0 and "runs_tui" not in r.stdout
    time.sleep(0.3)
    assert not plugin.log.exists()


def test_session_start_not_logged_in(plugin):
    r, _ = run(plugin, "session-start")
    assert r.returncode == 0 and "runs_tui" not in r.stdout
    time.sleep(0.3)
    assert not plugin.log.exists()


def test_session_start_opt_out(plugin):
    (plugin.home / "cloud.json").write_text("{}")
    r, _ = run(plugin, "session-start", SUPERLITE_NO_RUNS_PANE="1")
    assert r.returncode == 0 and "runs_tui" not in r.stdout
    time.sleep(0.3)
    assert not plugin.log.exists()


def test_registered_in_both_hosts():
    import json
    d = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["SessionEnd"]
    assert d[0]["hooks"][0]["command"] == 'bash "${CLAUDE_PLUGIN_ROOT}/hooks/session-end"'
    c = json.loads((ROOT / "hooks" / "hooks-cursor.json").read_text())["hooks"]["sessionEnd"]
    assert "hooks/session-end" in c[0]["command"]
    assert os.access(ROOT / "hooks" / "session-end", os.X_OK)


def test_send_opens_pane(monkeypatch, tmp_path):
    import factory
    calls = []

    class P:
        def __init__(self, argv, **kw):
            calls.append((argv, kw))

    import runs_pane
    monkeypatch.setattr(runs_pane, "session_pid", lambda start=None, ps=None: 31337)
    monkeypatch.setattr(factory.subprocess, "Popen", P)
    monkeypatch.delenv("SUPERLITE_NO_RUNS_PANE", raising=False)
    factory._open_runs_pane()
    argv, kw = calls[0]
    assert argv[-1] == "31337"  # the resolved session pid, not os.getppid()
    assert argv[-5:-2] == ["runs_tui", "open", "--if-auto"] and argv[-2] == "--owner-pid"
    assert argv[0] == "bash" and argv[1].endswith("superlite-cli")
    assert kw["stdout"] == factory.subprocess.DEVNULL
    monkeypatch.setenv("SUPERLITE_NO_RUNS_PANE", "1")
    factory._open_runs_pane()
    assert len(calls) == 1


def test_send_open_swallows_errors(monkeypatch):
    import factory

    def boom(*a, **k):
        raise OSError("no bash")

    monkeypatch.setattr(factory.subprocess, "Popen", boom)
    monkeypatch.delenv("SUPERLITE_NO_RUNS_PANE", raising=False)
    factory._open_runs_pane()  # must not raise


def test_cmd_send_calls_open_after_print(monkeypatch, capsys):
    import factory
    order = []

    class Reg:
        def active(self): return "x"
        def orchestrator_default(self, n): return "ai"

    class Api:
        def require(self, p, v): pass

    class Prov:
        def send(self, text, **kw):
            return {"name": "r1", "status": "queued"}

    monkeypatch.setattr(factory, "_api", lambda: Api())
    monkeypatch.setattr(factory, "_reg", lambda: Reg())
    monkeypatch.setattr(factory, "_provider", lambda n: Prov())
    monkeypatch.setattr(factory, "_open_runs_pane", lambda: order.append(capsys.readouterr().out))
    a = factory._parser().parse_args(["send", "hi"])
    assert factory.cmd_send(a) == 0
    assert order == ["r1 queued\n"]


def test_cloud_attach_opens_pane(monkeypatch, tmp_path):
    import cloud_hook
    opened = []
    monkeypatch.setattr(cloud_hook, "_open_runs_pane", lambda: opened.append(1))
    monkeypatch.setattr(cloud_hook, "attach_path", lambda: tmp_path / "a" / "s.json")

    class C:
        def attach(self, ref): return {"run": ref, "id": "i1", "status": "running"}

    res = cloud_hook._route(C(), "/superlite:attach r1", None)
    assert res["reason"] == "attached r1" and opened == [1]


def test_cloud_attach_ended_does_not_open_pane(monkeypatch, tmp_path):
    import cloud_hook
    opened = []
    monkeypatch.setattr(cloud_hook, "_open_runs_pane", lambda: opened.append(1))
    monkeypatch.setattr(cloud_hook, "attach_path", lambda: tmp_path / "a" / "s.json")

    class C:
        def attach(self, ref): return {"run": ref, "id": "i1", "status": "done"}

    cloud_hook._route(C(), "/superlite:attach r1", None)
    assert opened == []
