"""Runs TUI runtime and entry point: terminal loop, stream thread, exits, pane verbs."""
import argparse
import ctypes
import os
import queue
import shlex
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402
import runs_pane  # noqa: E402

ENTER = "\x1b[?1049h\x1b[?25l\x1b[?2004h"  # bracketed paste: a pasted line break must not be Enter
LEAVE = "\x1b[?2004l\x1b[?25h\x1b[?1049l"
BACKOFF = (1, 2, 4, 8)
POLL_S = 10
VERBS = ("open", "close", "auto", "prefer", "clean")
PASTE_S = 5.0  # a paste with no end marker this old is over
ESC_WAIT = 0.05  # a lone ESC this old is the Escape key, not the start of a split sequence
DRAIN_S = 0.03  # keys already queued are handled together for this long, then the screen is redrawn
KEY_NAMES = {
    "\x1b[A": "up", "\x1bOA": "up", "\x1b[B": "down", "\x1bOB": "down",
    "\x1b[C": "right", "\x1bOC": "right", "\x1b[D": "left", "\x1bOD": "left",
    "\r": "enter", "\n": "newline", "\x1b": "esc", "\x7f": "backspace", "\x08": "backspace",
    "\x1bOP": "f1", "\x1b[11~": "f1", "\x1b[[A": "f1",
    "\x1b[5~": "pgup", "\x1b[6~": "pgdn", "\x03": "ctrl-c",
    "\t": "tab", "\x1b[Z": "shift-tab",
    "\x1b[H": "home", "\x1bOH": "home", "\x1b[1~": "home", "\x1b[7~": "home",
    "\x1b[F": "end", "\x1bOF": "end", "\x1b[4~": "end", "\x1b[8~": "end",
}
_EOF = object()
_WAKE = object()


def split_keys(text: str) -> list:
    """Split decoded terminal input into raw key units: one char, or one whole escape sequence."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b" and i + 1 < n and text[i + 1] == "[":
            j = i + 2
            while j < n and not "@" <= text[j] <= "~":
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
        elif ch == "\x1b" and i + 2 < n and text[i + 1] == "O":
            out.append(text[i:i + 3])
            i += 3
        else:
            out.append(ch)
            i += 1
    return out


def _incomplete(text: str) -> int:
    """Index where a trailing, unfinished escape sequence starts (ESC, ESC [ ..., ESC O), else len(text)."""
    i = text.rfind("\x1b")
    if i < 0:
        return len(text)
    tail = text[i:]
    if tail == "\x1b" or tail == "\x1bO":
        return i
    if tail.startswith("\x1b[") and not any("@" <= c <= "~" for c in tail[2:]):
        return i
    return len(text)


def _open_url(url: str) -> None:
    import webbrowser
    webbrowser.open(url)


class _KeyEvent(ctypes.Structure):
    _fields_ = [("bKeyDown", ctypes.c_int32), ("wRepeatCount", ctypes.c_uint16), ("wVirtualKeyCode", ctypes.c_uint16),
                ("wVirtualScanCode", ctypes.c_uint16), ("uChar", ctypes.c_uint16), ("dwControlKeyState", ctypes.c_uint32)]


class _Event(ctypes.Union):
    _fields_ = [("KeyEvent", _KeyEvent), ("_pad", ctypes.c_byte * 16)]


class _InputRecord(ctypes.Structure):
    _fields_ = [("EventType", ctypes.c_uint16), ("Event", _Event)]


def _win_kernel32():
    import term_io
    k = term_io._real_kernel32()
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.WaitForSingleObject.restype = ctypes.c_uint32
    for name in ("PeekConsoleInputW", "ReadConsoleInputW"):
        getattr(k, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    return k


def _win_ready(kernel32=None):
    """Windows poll, bounded at 0.1 s: True only when ReadConsoleW has a character to return at once. Records it would
    skip (key-ups, focus, mouse) are drained, so the reader never parks inside ReadConsoleW holding read_lock."""
    k = kernel32 or _win_kernel32()
    h = k.GetStdHandle(-10)  # STD_INPUT_HANDLE
    recs = (_InputRecord * 16)()

    def ready():
        n = ctypes.c_uint32(0)
        if k.WaitForSingleObject(h, 100) != 0 or not k.PeekConsoleInputW(h, recs, 16, ctypes.byref(n)):
            return False
        if any(r.EventType == 1 and r.Event.KeyEvent.bKeyDown and r.Event.KeyEvent.uChar for r in recs[:n.value]):
            return True
        if n.value:
            k.ReadConsoleInputW(h, recs, n.value, ctypes.byref(n))
        return False
    return ready


def _stdin_ready(stdin, kernel32=None):
    """A poll that returns within 0.1 s so a hand-off never waits on a blocked read; None if unsupported."""
    try:
        fd = stdin.fileno()
        import select
    except (AttributeError, ValueError, OSError, ImportError):
        return None
    if kernel32 is not None or sys.platform == "win32":
        try:
            return _win_ready(kernel32)
        except (OSError, AttributeError):
            return None
    return lambda: bool(select.select([fd], [], [], 0.1)[0])


class Runtime:
    def __init__(self, app, provider, *, out, raw_factory, vt_factory=None, clock=time.time, sleep=None,
                 owner_pid=None, alive=runs_pane.alive, close=None, run_cmd=subprocess.run, open_url=None,
                 interval=1.0, ready=None, signals=False, root=None, owner_of=None):
        self.root = root
        self.owner_of = owner_of or (lambda: runs_pane.owner_of(root))  # pane.json follows a hand-over
        self.app, self.provider, self.out, self.clock = app, provider, out, clock
        self.raw_factory, self.vt_factory = raw_factory, vt_factory
        self.owner_pid, self.alive = owner_pid, alive
        self.close = close or (lambda: runs_pane.self_close(root=root))
        self.open_url = open_url or _open_url
        self.run_cmd, self.interval, self.ready, self.signals = run_cmd, interval, ready, signals
        self.stop = threading.Event()
        self.sleep = sleep or self.stop.wait
        self.lock = threading.RLock()       # app, output
        self.read_lock = threading.Lock()   # the reader owns stdin while it holds this
        self.q: queue.Queue = queue.Queue()
        self.raw = None
        self._vt = None
        self._last = None
        self._last_tick = float("-inf")
        self._pasting = None  # the time the open paste began, else None
        if hasattr(app, "wake"):
            app.wake = lambda: self.q.put(_WAKE)  # a finished send repaints at once

    # -- terminal -----------------------------------------------------
    def _write(self, s: str) -> None:
        try:
            self.out.write(s)
            self.out.flush()
        except (OSError, ValueError):
            pass

    def _enter_raw(self) -> None:
        raw = self.raw_factory()
        raw.__enter__()
        self.raw = raw
        self._write(ENTER)
        self._last = None

    def _leave_raw(self) -> None:
        raw, self.raw = self.raw, None
        self._write(LEAVE)
        if raw is not None:
            try:
                raw.__exit__(None, None, None)
            except OSError:
                pass

    def _enter(self) -> None:
        if self.vt_factory:
            vt = self.vt_factory()
            vt.__enter__()
            self._vt = vt
        entered = False
        try:
            self._enter_raw()
            entered = True
        finally:
            if not entered:  # any failure, KeyboardInterrupt included: restore the terminal, then let it propagate
                self._leave()

    def _leave(self) -> None:
        """Every exit path ends here; safe to call twice."""
        try:
            self._leave_raw()
        finally:
            vt, self._vt = self._vt, None
            if vt is not None:
                vt.__exit__(None, None, None)

    def _suspend(self, argv: list) -> None:
        """Hand the terminal to a child (innomd, installer) and take it back, whatever happens."""
        with self.read_lock:
            self._leave_raw()
            try:
                self.run_cmd(argv)
            except OSError:
                pass
            finally:
                self._enter_raw()

    def draw(self) -> None:
        with self.lock:
            whole = getattr(self.app, "frame", None)  # the screen and its cursor from one layout
            lines, at = whole() if callable(whole) else (self.app.screen(), None)
            size = getattr(self.app, "size", None)
            rows = size()[1] if callable(size) else None
            # Erase each row before painting it: an erase after a full-width row hits the pending-wrap cell and
            # deletes the last column ("7s ag"). Clear below only when the frame is shorter than the screen.
            frame = "\x1b[H" + "\r\n".join(f"\x1b[2K{ln}" for ln in lines)
            if rows is None or len(lines) < rows:
                frame += "\r\n\x1b[J" if lines else "\x1b[J"
            # The real cursor sits in the input box when there is one; hidden everywhere else.
            frame += f"\x1b[{at[0]};{at[1]}H\x1b[?25h" if at else "\x1b[?25l"
            if frame != self._last and self.raw is not None:
                self._last = frame
                self._write(frame)

    # -- input --------------------------------------------------------
    def _reader(self) -> None:
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        pending, since = "", 0.0  # an escape sequence split across reads waits here for its tail
        while not self.stop.is_set():
            data = None
            with self.read_lock:
                if self.raw is not None and (self.ready is None or self.ready()):
                    data = self.raw.read()
            if data is None:
                if pending and time.monotonic() - since >= ESC_WAIT:
                    pending = self._emit(pending, final=True)  # nothing followed: a lone Escape key
                self.stop.wait(0.005)
                continue
            if data == b"":
                self._emit(pending, final=True)
                self.q.put(_EOF)
                return
            pending = self._emit(pending + dec.decode(bytes(data)), final=self.ready is None)
            since = time.monotonic()

    def _emit(self, text: str, final: bool) -> str:
        """Queue every complete key in text; return the unfinished escape tail (nothing when final)."""
        cut = len(text) if final else _incomplete(text)
        for k in split_keys(text[:cut]):
            self.q.put(k)
        return text[cut:]

    def _handle_key(self, key: str, now: float):
        """Return "close" (q or Ctrl-C: leave, then close the pane) or None."""
        with self.lock:  # the stream thread updates the model under this lock
            self.app.model.touch(now)
        if key in ("\x1b[200~", "\x1b[201~"):
            self._pasting = now if key == "\x1b[200~" else None
            return None
        if self._pasting is not None and (key == "\x1b" or now - self._pasting > PASTE_S):
            self._pasting = None  # an unterminated paste that went quiet: Enter is Enter again
        elif self._pasting is not None:
            self._pasting = now  # activity keeps a long paste open: only an idle one expires
        if self._pasting is not None and key in ("\r", "\n"):  # a pasted line break is never Enter
            with self.lock:
                in_form = getattr(self.app, "view", "") == "new"
            key = "\n" if in_form else " "
        key = KEY_NAMES.get(key, key)
        if key == "ctrl-c":
            return "close"
        with self.lock:
            res = self.app.key(key)
        if res == "quit":
            return "close"
        if isinstance(res, str) and res.startswith("innomd:"):
            self._suspend(self._innomd_cmd(res[len("innomd:"):]))
        elif isinstance(res, str) and res.startswith("browser:"):
            try:
                self.open_url(res[len("browser:"):])
            except (*runs_pane.RECOVERABLE, webbrowser.Error):  # a missing browser must not end the TUI
                pass
        elif res == "install":
            self._suspend(self._install_cmd())
        return None

    @staticmethod
    def _innomd_cmd(path: str) -> list:
        try:
            import plan_view
            return list(plan_view.innomd_cmd(path))
        except ImportError:
            return ["innomd", "-W", path]

    @staticmethod
    def _install_cmd() -> list:
        try:
            import plan_view
            return list(plan_view.install_cmd())
        except ImportError:
            return ["uv", "tool", "install", "innomd==0.5.1"]

    # -- ticks --------------------------------------------------------
    def tick(self, now: float):
        """Return "owner" / "idle" when the pane should close, else None. Ticks a fake factory once a second."""
        if now - self._last_tick >= self.interval and hasattr(self.provider, "tick"):
            self._last_tick = now
            self.provider.tick(now)
        owner = self.owner_of() or self.owner_pid
        if owner is not None and not self.alive(owner):
            return "owner"
        poll = getattr(self.app, "poll_send", None)
        if poll is not None:
            with self.lock:
                poll()
        with self.lock:  # idle_left iterates the runs the stream thread adds under this lock
            left = self.app.model.idle_left(now)
        if left is not None and left <= 0:
            return "idle"
        return None

    # -- stream -------------------------------------------------------
    def _set_conn(self, conn: str) -> None:
        with self.lock:
            self.app.conn = conn
        self.draw()

    def _load(self) -> int:
        """Load the snapshot; return the event id it already reflects, so the stream never replays history."""
        last = getattr(self.provider, "last_event_id", None)
        cursor = int(last() or 0) if last is not None else 0  # taken first: later events re-apply harmlessly
        runs = list(self.provider.visible_runs())
        with self.lock:
            self.app.load_runs(runs)  # the app also syncs an open detail
        return cursor

    def _consume(self, it) -> bool:
        """Apply each stream event, advancing self._after; True when the runtime was stopped meanwhile."""
        for ev in it:
            if self.stop.is_set():
                return True
            if isinstance(ev, dict):
                self._after = max(self._after, ev.get("id", self._after))
            with self.lock:
                self.app.event(ev)
            self.draw()
        return False

    def stream_loop(self) -> None:
        fails, need_load = 0, True
        self._after = 0  # the newest event id applied; kept on self so a mid-stream failure resumes from it
        while not self.stop.is_set():
            mark = None
            try:
                if need_load:
                    self._after = max(self._after, self._load())
                    need_load = False
                events = getattr(self.provider, "workspace_events", None)
                if events is None:
                    return self._poll()
                it = events(after=self._after)  # a generator: connecting happens inside _consume
                mark = self._after
                self._set_conn("live")
                if self._consume(it):
                    return
                fails = 0
                self.sleep(1.0)  # the stream ended cleanly: ask again, never spin
            except cloud_client.PROVIDER_ERRORS as e:  # the thread must outlive any provider failure
                status = getattr(e, "status", None)
                if status == 401:
                    return self._set_conn("expired")
                if status == 404:
                    return self._poll()
                if mark is not None and self._after > mark:
                    fails = 0  # events arrived before the drop: a fresh run of failures
                need_load = True
                self._set_conn("disconnected")
                self.sleep(BACKOFF[min(fails, len(BACKOFF) - 1)])
                fails += 1

    def _apply_runs(self, runs: list) -> None:
        with self.lock:
            self.app.apply_runs(runs)  # the app also syncs an open detail

    def _poll(self) -> None:
        """No event stream: refresh the list every POLL_S seconds."""
        visible = getattr(self.provider, "visible_runs", None)
        if visible is None:
            return self._set_conn("disconnected")
        while not self.stop.is_set():
            try:
                self._apply_runs(list(visible()))
                self._set_conn("polling")
            except cloud_client.PROVIDER_ERRORS as e:
                if getattr(e, "status", None) == 401:
                    return self._set_conn("expired")
                self._set_conn("disconnected")
            self.sleep(POLL_S)

    # -- main loop ----------------------------------------------------
    def _install_signals(self, saved: dict) -> None:
        """Route SIGTERM to a clean exit and SIGWINCH to a redraw (main thread only); `saved` takes the old handlers."""
        if not (self.signals and threading.current_thread() is threading.main_thread()):
            return

        def _term(*_):
            raise KeyboardInterrupt
        saved[signal.SIGTERM] = signal.signal(signal.SIGTERM, _term)
        if hasattr(signal, "SIGWINCH"):
            def _winch(*_):
                self._last = None
                self.q.put(_WAKE)
            saved[signal.SIGWINCH] = signal.signal(signal.SIGWINCH, _winch)

    @staticmethod
    def _restore_signals(saved: dict) -> None:
        for sig, old in saved.items():
            if old is not None:
                signal.signal(sig, old)

    def _burst(self):
        """The next queued item, then those already waiting behind it, for at most DRAIN_S: a redraw per key would
        fall behind key repeat and keep the view moving after the user stops."""
        try:
            yield self.q.get(timeout=self.interval)
            until = time.monotonic() + DRAIN_S
            while time.monotonic() < until:
                yield self.q.get_nowait()
        except queue.Empty:
            return

    def _loop(self):
        """Keys and ticks until the pane should end; -> "owner" / "idle" / "quit", or None for EOF."""
        while True:
            eof = keys = False
            now = None
            for item in self._burst():
                now = self.clock()  # taken before the key: time spent in a hand-off is not idle time
                if item is _EOF:
                    eof = True
                    break
                if item is _WAKE:
                    continue
                keys = True
                if self._handle_key(item, now) == "close":
                    return "quit"
                if self._last is None:  # the terminal was handed to a child and came back blank: repaint it first
                    break
            if eof and not keys:
                return None
            reason = self.tick(self.clock() if now is None else now)
            if reason is not None:
                return reason
            self.draw()
            if eof:
                return None

    def run(self) -> int:
        saved = {}
        reason = None
        self._enter()
        try:
            self._install_signals(saved)
            threading.Thread(target=self._reader, daemon=True).start()
            threading.Thread(target=self.stream_loop, daemon=True).start()
            self.draw()
            reason = self._loop()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop.set()
            try:
                self._leave()
            finally:
                self._restore_signals(saved)
        if reason in ("owner", "idle", "quit"):
            self.close()
        else:  # EOF or a signal: the pane is going away, so is its record
            runs_pane.forget(self.root)
        return 0


# -- entry point -------------------------------------------------------
def _provider():
    """The active factory's provider; None when it is not logged in."""
    import factory_registry
    try:
        return factory_registry.provider(factory_registry.active())
    except (factory_registry.FactoryError, OSError, ValueError, KeyError):
        return None


class _Polling:
    """Wraps a provider for the runs TUI: a missing or 404 verb falls back to runs() and a poll, for the session.

    Today's cloud has no GET /api/runs or /api/events (404); its tasks carry `id`, not `ref`."""

    def __init__(self, inner):
        self._inner = inner
        self._missing = {n for n in ("visible_runs", "workspace_events") if not hasattr(inner, n)}

    def __getattr__(self, name):
        if name in ("workspace_events", "last_event_id") and self._missing:
            raise AttributeError(name)
        if name == "workspace_events":
            return self._events
        return getattr(self._inner, name)

    def _gone(self, e, verb) -> bool:
        if getattr(e, "status", None) != 404:
            return False
        self._missing.add(verb)
        return True

    def _events(self, after=0):
        try:
            yield from self._inner.workspace_events(after=after)
        except cloud_client.CloudError as e:
            self._gone(e, "workspace_events")
            raise

    def visible_runs(self):
        if "visible_runs" not in self._missing:
            try:
                return self._inner.visible_runs()
            except cloud_client.CloudError as e:
                if not self._gone(e, "visible_runs"):
                    raise
        return [r if r.get("ref") else dict(r, ref=r.get("id") or r.get("name"))
                for r in self._inner.runs(all=False) or [] if isinstance(r, dict)]


def _adapt(provider):
    return _Polling(provider)


def pane_cmd(owner: int, root=None) -> str:
    cli = Path(_HERE, "superlite-cli").as_posix()  # forward slashes: bash on Windows eats a backslash path
    at = f" --root {shlex.quote(Path(root).resolve().as_posix())}" if root is not None else ""  # not the pane's cwd
    return f"bash {shlex.quote(str(cli))} runs_tui{at} --owner-pid {owner}"


def _wire_send(app, provider) -> None:
    """Give the app what the new-run form needs from the registry and the folder."""
    import cloud_factory
    import factory_registry
    app.origin = lambda root: cloud_factory.origin_repo(str(root)) or ""
    name = getattr(provider, "name", "")

    def safe(fn, default):
        try:
            return fn(name)
        except (OSError, ValueError, KeyError, factory_registry.FactoryError):
            return default
    app.orch_default = lambda: safe(factory_registry.orchestrator_default, "ai")
    app.superlite_ok = lambda: safe(factory_registry.superlite_enabled, False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="runs_tui")
    ap.add_argument("--idle", type=float, default=20, help="minutes idle before the pane closes (0 = never)")
    ap.add_argument("--owner-pid", type=int, default=None)
    ap.add_argument("--root", default=None)
    ap.add_argument("verb", nargs="*")
    a, extra = ap.parse_known_args(argv)
    a.verb = a.verb + extra  # verb flags such as --if-auto pass through
    root = Path(a.root) if a.root else Path.cwd()
    if a.verb and a.verb[0] in VERBS:
        # a given pid may be a short-lived shell: re-resolve to the session that owns it
        owner = runs_pane.session_pid(a.owner_pid)
        print(runs_pane.verb(root, a.verb, pane_cmd(owner, root), owner))
        return 0
    import term_io
    if not term_io.supported(sys.stdin, sys.stdout):
        print("runs_tui needs an interactive terminal", file=sys.stderr)
        return 1
    provider = _provider()
    if provider is None:
        print("not logged in: run /superlite:factory login", file=sys.stderr)
        return 1
    provider = _adapt(provider)
    import runs_app
    import shutil
    app = runs_app.App(provider, root, time.time, lambda: tuple(shutil.get_terminal_size((100, 30))))
    import cloud_watch
    app.color = cloud_watch.use_color(sys.stdout)
    _wire_send(app, provider)
    app.model.idle_s = a.idle * 60 if a.idle > 0 else 0
    rt = Runtime(app, provider, out=sys.stdout, raw_factory=lambda: term_io.RawInput(sys.stdin),
                 vt_factory=lambda: term_io.VTOutput(sys.stdout), owner_pid=a.owner_pid,
                 ready=_stdin_ready(sys.stdin), signals=True, root=root)
    return rt.run()


if __name__ == "__main__":
    sys.exit(main())
