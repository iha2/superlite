"""Runs TUI runtime and entry point: terminal loop, stream thread, exits, pane verbs."""
import argparse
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

ENTER = "\x1b[?1049h\x1b[?25l"
LEAVE = "\x1b[?25h\x1b[?1049l"
BACKOFF = (1, 2, 4, 8)
POLL_S = 10
VERBS = ("open", "close", "auto", "clean")
KEY_NAMES = {
    "\x1b[A": "up", "\x1bOA": "up", "\x1b[B": "down", "\x1bOB": "down",
    "\x1b[C": "right", "\x1bOC": "right", "\x1b[D": "left", "\x1bOD": "left",
    "\r": "enter", "\n": "enter", "\x1b": "esc", "\x7f": "backspace", "\x08": "backspace",
    "\x1bOP": "f1", "\x1b[11~": "f1", "\x1b[[A": "f1",
    "\x1b[5~": "pgup", "\x1b[6~": "pgdn", "\x03": "ctrl-c",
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


def _open_url(url: str) -> None:
    import webbrowser
    webbrowser.open(url)


def _stdin_ready(stdin):
    """A poll that returns within 0.1 s so a hand-off never waits on a blocked read; None if unsupported."""
    try:
        fd = stdin.fileno()
        import select
    except (AttributeError, ValueError, OSError, ImportError):
        return None
    if sys.platform == "win32":
        return None
    return lambda: bool(select.select([fd], [], [], 0.1)[0])


class Runtime:
    def __init__(self, app, provider, *, out, raw_factory, vt_factory=None, clock=time.time, sleep=None,
                 owner_pid=None, alive=runs_pane.alive, close=None, run_cmd=subprocess.run, open_url=None,
                 interval=1.0, ready=None, signals=False, root=None):
        self.root = root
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
            lines = self.app.screen()
            size = getattr(self.app, "size", None)
            rows = size()[1] if callable(size) else None
            # Erase each row before painting it: an erase after a full-width row hits the pending-wrap cell and
            # deletes the last column ("7s ag"). Clear below only when the frame is shorter than the screen.
            frame = "\x1b[H" + "\r\n".join(f"\x1b[2K{ln}" for ln in lines)
            if rows is None or len(lines) < rows:
                frame += "\r\n\x1b[J" if lines else "\x1b[J"
            cursor = getattr(self.app, "cursor", None)
            at = cursor() if callable(cursor) else None
            # The real cursor sits in the input box when there is one; hidden everywhere else.
            frame += f"\x1b[{at[0]};{at[1]}H\x1b[?25h" if at else "\x1b[?25l"
            if frame != self._last and self.raw is not None:
                self._last = frame
                self._write(frame)

    # -- input --------------------------------------------------------
    def _reader(self) -> None:
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        while not self.stop.is_set():
            data = None
            with self.read_lock:
                if self.raw is not None and (self.ready is None or self.ready()):
                    data = self.raw.read()
            if data is None:
                self.stop.wait(0.005)
                continue
            if data == b"":
                self.q.put(_EOF)
                return
            for k in split_keys(dec.decode(bytes(data))):
                self.q.put(k)

    def _handle_key(self, key: str, now: float):
        """Return "close" (q or Ctrl-C: leave, then close the pane) or None."""
        self.app.model.touch(now)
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
            return ["innomd", path]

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
        if self.owner_pid is not None and not self.alive(self.owner_pid):
            return "owner"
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
            self.app.model.load(runs, self.clock())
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
            try:
                if need_load:
                    self._after = max(self._after, self._load())
                    need_load = False
                events = getattr(self.provider, "workspace_events", None)
                if events is None:
                    return self._poll()
                it = events(after=self._after)
                self._set_conn("live")
                fails = 0
                if self._consume(it):
                    return
                self.sleep(1.0)  # the stream ended cleanly: ask again, never spin
            except cloud_client.PROVIDER_ERRORS as e:  # the thread must outlive any provider failure
                status = getattr(e, "status", None)
                if status == 401:
                    return self._set_conn("expired")
                if status == 404:
                    return self._poll()
                need_load = True
                self._set_conn("disconnected")
                self.sleep(BACKOFF[min(fails, len(BACKOFF) - 1)])
                fails += 1

    def _apply_runs(self, runs: list) -> None:
        now = self.clock()
        with self.lock:
            for r in runs:
                self.app.model.apply(r, now)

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

    def _loop(self):
        """Keys and ticks until the pane should end; -> "owner" / "idle" / "quit", or None for EOF."""
        while True:
            try:
                item = self.q.get(timeout=self.interval)
            except queue.Empty:
                item = _WAKE
            now = self.clock()
            if item is _EOF:
                return None
            if item is not _WAKE:
                out = self._handle_key(item, now)
                if out == "close":
                    return "quit"
                if out == "quit":
                    return None
            reason = self.tick(now)
            if reason is not None:
                return reason
            self.draw()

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


def pane_cmd(owner: int) -> str:
    cli = Path(_HERE, "superlite-cli").as_posix()  # forward slashes: bash on Windows eats a backslash path
    return f"bash {shlex.quote(str(cli))} runs_tui --owner-pid {owner}"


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
        print(runs_pane.verb(root, a.verb, pane_cmd(owner), owner))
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
    app.model.idle_s = a.idle * 60 if a.idle > 0 else 0
    rt = Runtime(app, provider, out=sys.stdout, raw_factory=lambda: term_io.RawInput(sys.stdin),
                 vt_factory=lambda: term_io.VTOutput(sys.stdout), owner_pid=a.owner_pid,
                 ready=_stdin_ready(sys.stdin), signals=True, root=root)
    return rt.run()


if __name__ == "__main__":
    sys.exit(main())
