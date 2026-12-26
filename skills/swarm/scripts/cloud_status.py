"""Status line wrapper: prints the user's own status line, plus `ATTACHED <run>` while this session is attached.

Run states and notices are never shown here; `/superlite:runs` lists them. It also syncs the run entries, every SYNC_EVERY seconds.

install/restore edit ~/.claude/settings.json and put it back byte for byte. Never prints the token.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import base  # noqa: E402
import state  # noqa: E402

SYNC_EVERY = 15.0
_PREV_NAME = "superlite-statusline-prev.json"
_WRAPPER = re.compile(r'bash "([^"\n]+)[/\\]skills[/\\]swarm[/\\]scripts[/\\]superlite-cli" cloud statusline')


def _home() -> Path:
    h = os.environ.get("SUPERLITE_HOME")
    return Path(h) if h else Path.home() / state.DIR_NAME


def _claude_home() -> Path:
    h = os.environ.get("CLAUDE_HOME")
    return Path(h) if h else Path.home() / ".claude"


def _side(settings: Path) -> Path:
    return settings.with_name(_PREV_NAME)


def _locked(required: bool):
    """One install, refresh or restore at a time, over both files: a logout never meets a half-done refresh.
    Without `required` it goes on when no lock can be had (a read-only folder, a disk without locks)."""
    def wrap(fn):
        @functools.wraps(fn)
        def run(settings, *args):
            lock = Path(settings).with_name("superlite-statusline.lock")
            f = None
            try:
                lock.parent.mkdir(parents=True, exist_ok=True)
                f = open(lock, "a+", encoding="utf-8")
                base._lock(f)
            except OSError:
                if f is not None:
                    f.close()
                if required:
                    raise
                return fn(settings, *args)
            with f:
                try:
                    return fn(settings, *args)
                finally:
                    base._unlock(f)
        return run
    return wrap


def _is_wrapper(cur) -> bool:
    return isinstance(cur, dict) and _WRAPPER.fullmatch(str(cur.get("command"))) is not None


def _memory(side: Path) -> dict | None:
    """What install remembered; None while logged out. A damaged file, or one that remembers our own wrapper,
    counts as: the user had no status line."""
    try:
        mem = json.loads(side.read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError:
        mem = None
    if not isinstance(mem, dict):
        mem = {"existed": True}
    if _is_wrapper(mem.get("prev")) or "written" not in mem:
        mem.update(had=False, prev=None, written="")
    return mem


def _is_ours(cur, mem: dict, command: str | None) -> bool:
    """The statusLine is one of our wrappers: the new command, one the memory names, or any that looks like one
    (a refresh cut off between its two writes leaves the memory behind)."""
    if not isinstance(cur, dict):
        return False
    if cur.get("command") and cur.get("command") in (command, mem.get("command")) or _is_wrapper(cur):
        return True
    try:
        written = json.loads(mem.get("written") or "")["statusLine"]
    except (ValueError, KeyError, TypeError):
        return False
    return isinstance(written, dict) and written.get("command") == cur.get("command")


@_locked(required=False)
def install(settings: Path, command: str) -> None:
    """Point statusLine at command, remembering what was there. Calling it twice keeps the first memory."""
    settings = Path(settings)
    side = _side(settings)
    raw = settings.read_bytes() if settings.exists() else None
    data = json.loads(raw.decode("utf-8")) if raw and raw.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("settings.json is not an object")
    cur = data.get("statusLine")
    mem = _memory(side)
    if isinstance(cur, dict) and cur.get("command") == command and mem is not None:
        return
    if isinstance(cur, dict) and mem is not None and _is_ours(cur, mem, command):
        if cur.get("command") != command:  # a newer plugin install: keep the original memory, update the command
            data["statusLine"] = {"type": "command", "command": command}
            out = (json.dumps(data, indent=2) + "\n").encode("utf-8")
            # byte-identical restore only while settings.json is still as the first install left it
            mem["written"] = out.decode("utf-8") if raw.decode("utf-8") == mem.get("written") else ""
            mem["command"] = command  # the wrapper now installed, whether or not the bytes can be restored
            side.write_text(json.dumps(mem), encoding="utf-8")
            settings.write_bytes(out)
        return
    memory = {"existed": raw is not None, "orig": raw.decode("utf-8") if raw is not None else None,
              "had": "statusLine" in data, "prev": cur}
    lost = _is_wrapper(cur)  # our own wrapper with its memory gone: never remember it as the user's line
    if lost:
        memory.update(had=False, prev=None)
    data["statusLine"] = {"type": "command", "command": command}
    out = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    memory["written"] = "" if lost else out.decode("utf-8")
    memory["command"] = command
    side.parent.mkdir(parents=True, exist_ok=True)
    side.write_text(json.dumps(memory), encoding="utf-8")
    settings.write_bytes(out)


def _version(root: Path) -> tuple | None:
    """The version a plugin folder is named after (cache/<marketplace>/superlite/4.6.1), as a sort key, or None.
    A pre-release (4.8.0-rc1) comes before its final version."""
    m = re.fullmatch(r"(\d+(?:\.\d+)+)(?:-([\w.-]+))?(?:\+.*)?", root.name)
    if not m:
        return None
    pre = tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.findall(r"\d+|[A-Za-z]+", m.group(2) or ""))
    return tuple(int(n) for n in m.group(1).split(".")), not m.group(2), pre


def _outdated(command: str, root: Path) -> bool:
    """The wrapper runs from an older version folder of this plugin in the same plugin cache, or from a folder
    that is gone. A folder without a version (a marketplace copy, a checkout) is updated in place: leave it."""
    m = _WRAPPER.fullmatch(command)
    if not m:
        return False
    old = Path(m.group(1))
    if not (old / "skills" / "swarm" / "scripts" / "superlite-cli").exists():
        return True
    was, now = _version(old), _version(root)
    if not was or not now or was >= now:
        return False
    old, root = old.resolve(), root.resolve()
    return old.parent == root.parent or (old.parent.name == root.parent.name
                                         and old.parents[2:3] == root.parents[2:3])


def _replace_file(path: Path, data: bytes, expect: bytes | None = None) -> bool:
    """Write `path` in one step, through a link and with its mode kept: other sessions read it meanwhile.
    With `expect`, only while the file still holds those bytes. True when written."""
    path = Path(os.path.realpath(path))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")

    def swap() -> bool:
        if expect is not None and path.read_bytes() != expect:
            return False
        os.replace(tmp, path)
        return True

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        shutil.copymode(path, tmp)
        return base._win_retry(swap)  # on Windows a reader can block it for a moment
    finally:
        Path(tmp).unlink(missing_ok=True)  # already moved, unless nothing was written


def _swap(text: str, data: dict, old: str, command: str) -> str:
    """settings.json with statusLine.command replaced and, when that string is easy to find, every other byte kept."""
    data["statusLine"] = {**data["statusLine"], "command": command}
    for escaped in (True, False):
        was = json.dumps(old, ensure_ascii=escaped)
        new = text.replace(was, json.dumps(command, ensure_ascii=escaped))
        if text.count(was) == 1 and json.loads(new) == data:  # it was the status line, not the same text elsewhere
            return new
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


@_locked(required=True)
def refresh(settings: Path, root: Path) -> bool:
    """After an upgrade: point our own, outdated wrapper at the plugin folder `root`. True when it changed.

    Runs unasked at session start, so it touches nothing but that command: not another status line, not a
    file it cannot read or the user made read-only, and nothing while logged out."""
    settings = Path(settings)
    side = _side(settings)
    mem = _memory(side)
    if mem is None or not os.access(settings, os.R_OK | os.W_OK):
        return False
    raw = settings.read_bytes()
    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
    except ValueError:
        return False
    cur = data.get("statusLine") if isinstance(data, dict) else None
    old = cur.get("command") if isinstance(cur, dict) else None
    command = f'bash "{root / "skills" / "swarm" / "scripts" / "superlite-cli"}" cloud statusline'
    if not isinstance(old, str) or old == command or not _outdated(old, root):
        return False
    new = _swap(text, data, old, command)
    if not _replace_file(settings, new.encode("utf-8"), raw):
        return False  # changed meanwhile: the next session tries again
    mem["written"] = new if text == mem.get("written") else ""
    mem["command"] = command
    _replace_file(side, json.dumps(mem).encode("utf-8"))
    return True


def restore(settings: Path) -> None:
    """Undo install, for a logout. Nothing is written, not even the lock, when there is nothing to undo."""
    if _side(Path(settings)).exists():
        _restore(settings)


@_locked(required=False)
def _restore(settings: Path) -> None:
    """Undo install. Byte-identical when settings.json is as install left it; else only statusLine is reverted,
    and only while it is still ours: a line the user set after the login stays."""
    settings = Path(settings)
    side = _side(settings)
    mem = _memory(side)
    if mem is None:
        return
    cur = settings.read_bytes().decode("utf-8") if settings.exists() else None
    if cur and cur == mem.get("written"):
        if mem.get("existed"):
            settings.write_bytes(mem["orig"].encode("utf-8"))
        else:
            settings.unlink(missing_ok=True)
    elif cur is not None:
        try:
            data = json.loads(cur)
        except ValueError:
            data = None
        if isinstance(data, dict) and _is_ours(data.get("statusLine"), mem, mem.get("command")):
            if mem.get("had"):
                data["statusLine"] = mem.get("prev")
            else:
                data.pop("statusLine", None)
            settings.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    side.unlink(missing_ok=True)


def _attached_name(client) -> str | None:
    """The attached run's current name, or None when nothing is attached or the run has ended (then detach)."""
    import cloud_hook
    live = cloud_hook.refresh_attached(client)
    if not live:
        return None
    if live.get("lost") or live.get("status") in cloud_hook.ENDED:
        cloud_hook.clear_attach()
        return None
    return live["run"]


def segment(attached: str | None = None) -> str:
    return f"ATTACHED {attached}" if attached else ""


def _prev_output(stdin_text: str) -> str:
    prev = (_memory(_side(_claude_home() / "settings.json")) or {}).get("prev")
    cmd = prev.get("command") if isinstance(prev, dict) else None
    if not cmd:
        return ""
    try:
        r = subprocess.run(cmd, shell=True, input=stdin_text, capture_output=True, text=True, timeout=5)
        return r.stdout.strip("\n")
    except (OSError, subprocess.SubprocessError):
        return ""


def _set_session(stdin_text: str) -> None:
    """The status line shows only its own session's attachment: the session_id its stdin carries, else none."""
    import cloud_hook
    try:
        data = json.loads(stdin_text or "{}")
    except ValueError:
        data = {}
    cloud_hook.set_session(cloud_hook.session_from(data), env_fallback=False)


def _maybe_sync(client, now=time.time) -> None:
    stamp = _home() / "entries-sync"
    try:
        if now() - stamp.stat().st_mtime < SYNC_EVERY:
            return
    except OSError:
        pass
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(str(now()), encoding="utf-8")
    import cloud_entries
    me = client.me()
    # /api/status, never /api/tasks: the server marks notices seen on a tasks call.
    runs = [{"owner": me.get("handle", ""), **r} for r in (client.status().get("runs") or []) if isinstance(r, dict)]
    if me.get("role") == "admin":
        return  # /api/status lists only the caller's live runs: syncing it would drop the entries of others' runs
    cloud_entries.sync(runs, _claude_home() / "skills", me.get("handle", ""), False)


def _make_client():
    import cloud_client
    import cloud_config
    cfg = cloud_config.load()
    if not cfg or not cfg.get("url") or not cfg.get("token"):
        return None
    return cloud_client.Client(cfg["url"], cfg["token"], 2.0)


def main(argv: list[str] | None = None) -> int:
    if argv == ["refresh"]:  # hooks/statusline-refresh
        try:
            refresh(_claude_home() / "settings.json", Path(__file__).resolve().parents[3])
        except OSError:
            pass
        return 0
    try:
        stdin_text = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    except OSError:
        stdin_text = ""
    prev = _prev_output(stdin_text)
    seg = ""
    _set_session(stdin_text)
    try:
        client = _make_client()
        if client is not None:
            seg = segment(_attached_name(client))
            try:
                _maybe_sync(client)
            except Exception:
                pass
    except Exception:
        seg = ""
    print(" · ".join(x for x in (prev, seg) if x))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
