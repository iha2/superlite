"""Pane manager and CLI verbs for the runs TUI (herdr / tmux). Never raises."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import state  # noqa: E402

# What a verb may meet and still answer with a string: OS, subprocess, bad-value and wrong-shape failures.
RECOVERABLE = (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError, LookupError, RuntimeError,
               ImportError)
NO_MUX = "no multiplexer: run superlite-cli runs_tui"
USAGE = "usage: runs_tui open [--if-auto] | close [--if-owner] | auto on|off|status | prefer on|off | clean"


def _dir(root):
    return state.runs_tui_dir(root)


def backend(env=None):
    env = os.environ if env is None else env
    if env.get("HERDR_ENV"):
        return "herdr"
    if env.get("TMUX"):
        return "tmux"
    return None


def _sh(run, argv):
    """-> (rc, stdout, stderr); never raises. Under pytest only an injected run may execute: no real panes."""
    if run is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return 1, "", "refused under pytest"
    try:
        p = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=10)
        return p.returncode, p.stdout or "", (p.stderr or "").strip()
    except RECOVERABLE as e:  # verbs must never raise
        return 1, "", str(e) or type(e).__name__


def _read(path):
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


STILL_ACTIVE = 259


def _win_alive(pid, kernel32=None):
    """Read-only Windows liveness: OpenProcess + GetExitCodeProcess (os.kill(pid, 0) sends CTRL_C_EVENT there)."""
    import ctypes
    k = kernel32
    if k is None:
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return getattr(ctypes, "get_last_error", lambda: 0)() == 5  # ERROR_ACCESS_DENIED: it exists, we may not look
    try:
        code = ctypes.c_ulong(0)
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def alive(pid, kernel32=None):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if kernel32 is not None or os.name == "nt":
            return _win_alive(pid, kernel32)
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, OverflowError, AttributeError):
        return False


HARNESSES = frozenset({"claude", "codex", "cursor", "cursor-agent", "gemini", "opencode", "pi"})
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "fish", "uv"})
MAX_HOPS = 12


def _ps(pid):
    """-> (ppid, comm) for pid via `ps`, or None; never raises."""
    rc, out, _ = _sh(None, ["ps", "-o", "ppid=,comm=", "-p", str(pid)])
    parts = out.strip().split(None, 1)
    if rc != 0 or len(parts) != 2:
        return None
    try:
        return int(parts[0]), parts[1].strip()
    except ValueError:
        return None


def _is_shell(name):
    return name in SHELLS or name.startswith("python")


def session_pid(start=None, ps=None):
    """Pid of the agent session that owns a pane: nearest known harness ancestor of `start`
    (default: our parent), else the nearest non-shell ancestor, else `start`. Never raises."""
    try:
        start = os.getppid() if start is None else int(start)
    except (TypeError, ValueError, OverflowError):
        start = os.getppid()
    try:
        ps = ps or _ps
        pid, fallback = start, None
        for _ in range(MAX_HOPS):
            if pid <= 1:
                break
            info = ps(pid)
            if not info:
                break
            ppid, comm = info
            name = os.path.basename(str(comm).strip()).lstrip("-").lower()
            if name.endswith(".exe"):
                name = name[:-4]
            if name in HARNESSES:
                return pid
            if fallback is None and not _is_shell(name):
                fallback = pid
            pid = int(ppid)
        return fallback if fallback is not None else start
    except RECOVERABLE:  # never raise
        return start


def _exists(be, pane_id, run):
    argv = ["herdr", "pane", "get", pane_id] if be == "herdr" else ["tmux", "display", "-p", "-t", pane_id]
    return _sh(run, argv)[0] == 0


def _focused(run):
    """Id of the focused pane from `herdr pane list`, or None."""
    rc, out, _ = _sh(run, ["herdr", "pane", "list"])
    if rc != 0:
        return None
    try:
        d = json.loads(out)
        d = d.get("result", d) if isinstance(d, dict) else d
        panes = d.get("panes", []) if isinstance(d, dict) else d
        for p in panes:
            if isinstance(p, dict) and p.get("focused") and p.get("pane_id"):
                return p["pane_id"]
    except (ValueError, TypeError, AttributeError):
        pass
    return None


def _herdr_split(run, env):
    env = os.environ if env is None else env
    tail = ["--direction", "right", "--no-focus"]
    target = env.get("HERDR_PANE_ID")
    if not target:
        return _sh(run, ["herdr", "pane", "split", "--current", *tail])
    rc, out, err = _sh(run, ["herdr", "pane", "split", target, *tail])
    if rc != 0:  # our pane is gone: split the focused one instead
        alt = _focused(run)
        if alt and alt != target:
            return _sh(run, ["herdr", "pane", "split", alt, *tail])
    return rc, out, err


class _Lock:
    """Project-scoped cross-process lock around the check/split/record sequence of open_pane."""

    def __init__(self, root):
        self.path = _dir(root) / "pane.lock"
        self.f = None

    def __enter__(self):
        import base
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+b")
        base._lock(self.f)
        return self

    def __exit__(self, *exc):
        import base
        try:
            base._unlock(self.f)
        finally:
            self.f.close()
        return False


def open_pane(root, cmd, owner_pid, env=None, run=None):
    be = backend(env)
    if be is None:
        return NO_MUX
    with _Lock(root):
        return _open_locked(root, cmd, owner_pid, be, env, run)


def _open_locked(root, cmd, owner_pid, be, env, run):
    pj = _dir(root) / "pane.json"
    cur = _read(pj)
    pid = cur.get("pane_id")
    if pid and cur.get("backend") == be and _exists(be, pid, run):
        cur["owner_pid"] = owner_pid
        try:
            _write(pj, cur)
        except OSError:
            pass
        return f"already open {pid}"
    if be == "herdr":
        rc, out, err = _herdr_split(run, env)
        if rc != 0:
            return f"open failed: {err}"
        try:
            new = json.loads(out)["result"]["pane"]["pane_id"]
        except (ValueError, KeyError, TypeError):
            return "open failed: bad herdr reply"
        rc, _, err = _sh(run, ["herdr", "pane", "run", new, cmd])
        if rc != 0:
            return f"open failed: {err}"
    else:
        rc, out, err = _sh(run, ["tmux", "split-window", "-h", "-d", "-P", "-F", "#{pane_id}", cmd])
        new = out.strip()
        if rc != 0 or not new:
            return f"open failed: {err}"
    try:
        _write(pj, {"backend": be, "pane_id": new, "owner_pid": owner_pid, "opened": time.time()})
    except OSError as e:
        return f"open failed: {e}"
    return f"opened {new}"


def close_pane(root, env=None, run=None, owner=None):
    """Close the recorded pane; with `owner`, only when that session still owns it (SessionEnd).

    Holds open_pane's lock across read/check/close/unlink so a concurrent hand-over cannot be closed by the old owner.
    """
    if not (_dir(root) / "pane.json").exists():
        return "nothing open"
    with _Lock(root):
        return _close_locked(root, run, owner)


def _close_locked(root, run, owner):
    pj = _dir(root) / "pane.json"
    cur = _read(pj)
    pid = cur.get("pane_id")
    if not pid:
        return "nothing open"
    if owner is not None and cur.get("owner_pid") not in (None, owner):
        return f"kept {pid}: owned by {cur.get('owner_pid')}"
    argv = ["herdr", "pane", "close", pid] if cur.get("backend") == "herdr" else ["tmux", "kill-pane", "-t", pid]
    _sh(run, argv)
    try:
        pj.unlink()
    except OSError:
        pass
    return f"closed {pid}"


def forget(root, env=None):
    """Delete pane.json when it records the pane this process runs in; never raises."""
    if root is None:
        return
    env = os.environ if env is None else env
    be = backend(env)
    me = env.get("HERDR_PANE_ID") if be == "herdr" else env.get("TMUX_PANE") if be == "tmux" else None
    pj = _dir(root) / "pane.json"
    cur = _read(pj)
    if me and cur.get("backend") == be and cur.get("pane_id") == me:
        try:
            pj.unlink()
        except OSError:
            pass


def owner_of(root, env=None):
    """owner_pid recorded for the pane this process runs in, or None; lets a running pane follow a hand-over."""
    if root is None:
        return None
    env = os.environ if env is None else env
    be = backend(env)
    me = env.get("HERDR_PANE_ID") if be == "herdr" else env.get("TMUX_PANE") if be == "tmux" else None
    cur = _read(_dir(root) / "pane.json")
    if not me or cur.get("backend") != be or cur.get("pane_id") != me:
        return None
    v = cur.get("owner_pid")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def self_close(env=None, run=None, root=None):
    env = os.environ if env is None else env
    forget(root, env)
    if backend(env) == "herdr" and env.get("HERDR_PANE_ID"):
        _sh(run, ["herdr", "pane", "close", env["HERDR_PANE_ID"]])


def _pref():
    try:
        import agent_specs
        v = _read(agent_specs.preferences_path()).get("runs_tui_auto")
        return v if isinstance(v, bool) else None
    except RECOVERABLE:  # never raise
        return None


def _auto_state(root, env=None):
    """(on, source): env > state.json > preferences.json > default on."""
    env = os.environ if env is None else env
    if str(env.get("SUPERLITE_NO_RUNS_PANE", "")).strip() not in ("", "0"):
        return False, "env"
    v = _read(_dir(root) / "state.json").get("auto")
    if isinstance(v, bool):
        return v, "state"
    v = _pref()
    if v is not None:
        return v, "preferences"
    return True, "default"


def _prefer(on):
    """Write the global runs_tui_auto preference (every project)."""
    import agent_specs
    path = agent_specs.preferences_path()
    prefs = _read(path)
    prefs["runs_tui_auto"] = on
    try:
        _write(path, prefs)
    except OSError as e:
        return f"prefer failed: {e}"
    return f"prefer: {'on' if on else 'off'}"


def _auto(root, env=None):
    return _auto_state(root, env)[0]


def verb(root, argv, cmd, owner_pid, env=None, run=None):
    try:
        return _verb(root, argv, cmd, owner_pid, env, run)
    except RECOVERABLE as e:  # verbs must never raise
        return f"runs_tui failed: {e}"


def _verb(root, argv, cmd, owner_pid, env, run):
    argv = list(argv or [])
    head, rest = (argv[0] if argv else ""), argv[1:]
    if head == "open":
        if "--if-auto" in rest and not _auto(root, env):
            return "auto off"
        return open_pane(root, cmd, owner_pid, env=env, run=run)
    if head == "close":  # --if-owner (SessionEnd): only the owning session closes; a bare close always does
        return close_pane(root, env=env, run=run, owner=owner_pid if "--if-owner" in rest else None)
    if head == "prefer" and rest[:1] in (["on"], ["off"]):
        return _prefer(rest[0] == "on")
    if head == "auto" and rest[:1] in (["on"], ["off"], ["status"]):
        if rest[0] == "status":
            on, src = _auto_state(root, env)
            word = "on" if on else "off"
            return f"auto: {word} (default)" if src == "default" else f"auto: {word}" if src == "state" else f"auto: {word} ({src})"
        on = rest[0] == "on"
        sj = _dir(root) / "state.json"
        state = _read(sj)
        state["auto"] = on
        try:
            _write(sj, state)
        except OSError as e:
            return f"auto failed: {e}"
        if not on:
            close_pane(root, env=env, run=run)
        return f"auto: {rest[0]}"
    if head == "clean":
        shutil.rmtree(_dir(root) / "plans", ignore_errors=True)
        return "cleaned"
    return USAGE
