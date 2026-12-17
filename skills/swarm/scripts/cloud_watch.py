"""T13: watch pane. Prints a cloud run's live events; input lines nudge, approve or cancel."""
from __future__ import annotations

import argparse
import datetime
import math
import os
import queue
import shutil
import signal
import sys
import threading
import time
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402
import cloud_config  # noqa: E402
import factory_api  # noqa: E402
import cloud_stream  # noqa: E402
import agent_panel  # noqa: E402
import agent_screen  # noqa: E402
import line_editor  # noqa: E402
import reply_echo  # noqa: E402
import term_io  # noqa: E402
from terminal_text import clean  # noqa: E402
from cloud_questions import (LETTERS, answer_text, expand_shorthand, parse_questions,  # noqa: E402,F401
                             question_lines, strip_question_block)

PLAN_MARKER = "Reply approve to start"
ANSWERED = ("question", "plan")  # waits a typed line answers (respond) rather than nudges
TERMINAL = {"done", "failed", "cancelled"}


def use_color(stream=None) -> bool:
    stream = stream if stream is not None else sys.stdout
    try:
        tty = bool(stream.isatty())
    except (AttributeError, ValueError):
        tty = False
    return tty and not os.environ.get("NO_COLOR")


_STYLES = {"dim": "2", "bold": "1", "green": "32", "red": "31", "yellow": "33", "dim_italic": "2;3"}


def _sty(text: str, style: str, color: bool) -> str:
    """Wrap already-cleaned text in ANSI, per line so multi-line output stays styled."""
    if not color or not text:
        return text
    code = _STYLES[style]
    return "\n".join(f"\x1b[{code}m{ln}\x1b[0m" if ln else ln for ln in text.split("\n"))


def _status_line(d: dict) -> str:
    line = f"{clean(d.get('run', ''))} {clean(d.get('to', ''))}".strip()
    if d.get("result"):
        line += f": {clean(d['result'])}"
    return line


def _block(text: str) -> list[str]:
    return text.split("\n")


def render(event: dict, color: bool | None = None) -> str | None:
    if not isinstance(event, dict):
        return None
    color = use_color() if color is None else color
    d = event.get("data")
    d = d if isinstance(d, dict) else {}
    kind = event.get("kind")
    if kind == "text":
        text = strip_question_block(clean(d.get("text"), keep_newlines=True)).strip("\n")
        if not text.strip():
            return None
        lines = _block(text)
        return "\n".join([f"\u23fa {lines[0]}"] + [f"  {ln}" for ln in lines[1:]])
    if kind == "thinking":
        text = clean(d.get("text"), keep_newlines=True).strip("\n")
        head = _sty("\u273b Thinking\u2026", "dim_italic", color)
        if not text.strip():
            return head
        return head + "\n" + _sty("\n".join(f"  {ln}" for ln in _block(text)), "dim_italic", color)
    if kind == "tool":
        tool = clean(d.get("tool"))
        if not tool:
            return None
        target = clean(d.get("target"))
        tail = f"({target})" if target else ""
        return "\u23fa " + _sty(tool, "bold", color) + tail
    if kind == "file":
        path = clean(d.get("path"))
        return _sty(f"  \u23bf  {path}", "dim", color) if path else None
    if kind == "nudge":
        text = clean(d.get("text"))
        if not text:
            return None
        by = clean(d.get("by")) if d.get("by") else ""
        return _sty(f"\u00bb nudge from {by}: {text}" if by else f"\u00bb nudge: {text}", "yellow", color)
    if kind == "rename":
        return f"renamed {clean(d.get('from'))} to {clean(d.get('to'))}: {clean(d.get('why'))}"
    if kind == "given":
        line = f"{clean(d.get('name'))} given to {clean(d.get('to'))}"
        email = d.get("to_email") or d.get("email")
        if email:
            line += f" ({clean(email)})"
        return line
    if kind == "status":
        line = _status_line(d)
        to = d.get("to")
        if to == "done":
            return _sty(f"\u2713 {line}", "green", color)
        if to in TERMINAL:
            return _sty(f"\u2717 {line}", "red", color)
        return _sty(f"\u00b7 {line}", "dim", color)
    if kind == "question":  # echo: the text event already showed this message (reply_echo)
        txt, qs = clean(d.get("text")), parse_questions(d.get("questions"))
        head = reply_echo.marker(qs) if event.get("echo") else (f"? {txt}" if txt else "?" if qs else None)
        return "\n".join([head, *(question_lines(qs, lambda t: _sty(t, "dim", color)) if qs else [])]) if head else None
    if kind == "result":
        txt = clean(strip_question_block(str(d.get("result") or d.get("text") or ""))).strip()
        return _sty(f"\u2713 result: {txt}", "green", color) if txt and not event.get("echo") else None
    return None


class WatchState:
    """What the run waits on: written by the event loop (observe), read by the input thread (route).

    The worker emits a `question` event before it moves the run to `waiting`, and the server rejects an answer
    until then. A plain line typed in that gap is held and sent once the `waiting` status arrives."""

    def __init__(self) -> None:
        self.locked = threading.Lock()
        self.waiting_on: str | None = None
        self.confirmed = False  # the run's status is `waiting` for what waiting_on names
        self.pending: list[str] = []
        self.spent: str | None = None  # the wait the last answer used up, reopened if that answer fails
        self.questions: list[dict] = []  # the question wait's structured questions (parse_questions), or []
        self._spent_qs: list[dict] = []
        self.history_until = 0  # events up to this id are history: shown, but they never open or close a wait

    def seed(self, task) -> None:
        """Start from the run's current state, so a cursor past the question still answers it."""
        if not isinstance(task, dict) or task.get("status") != "waiting":
            return
        on = task.get("waiting_on")
        with self.locked:
            if on in ("question", "plan"):
                qs = parse_questions(task.get("questions")) if on == "question" else []
                if qs or self.waiting_on != on:  # a row without questions keeps the ones the event gave
                    self.questions = qs
                self.waiting_on, self.confirmed = on, True

    def observe(self, event) -> list[tuple[str, str]]:
        """Track the wait; return what to do now: ("respond" | "nudge", text) or ("refresh", "")."""
        if not isinstance(event, dict) or self._historical(event):
            return []
        d = event.get("data")
        d = d if isinstance(d, dict) else {}
        kind = event.get("kind")
        with self.locked:
            if kind == "question":
                self.waiting_on, self.confirmed = "question", False
                self.questions = parse_questions(d.get("questions"))
            elif kind == "result" and PLAN_MARKER in str(d.get("result") or d.get("text") or ""):
                self.waiting_on, self.confirmed, self.questions = "plan", False, []
            elif kind == "status" and d.get("to") == "waiting":
                if self.waiting_on is None:
                    return [("refresh", "")]  # the cursor skipped what it waits on: ask the server
                if self.waiting_on in ANSWERED and self.pending:
                    return [("respond", self._take())]  # one answer per wait
                self.confirmed = True
            elif kind == "status":
                self.waiting_on, self.confirmed, self.questions = None, False, []
                return [("nudge", t) for t in self._drain()]  # the wait never came: keep the text as a nudge
        return []

    def _historical(self, event) -> bool:
        eid = event.get("id")
        return self.history_until > 0 and isinstance(eid, int) and eid <= self.history_until

    def restore(self) -> None:
        """An answer failed in transit: the run may still wait, so keep the wait open for a retry."""
        with self.locked:
            self.waiting_on, self.confirmed = self.spent or "question", True
            if self.waiting_on == "question":
                self.questions = self._spent_qs

    def _drain(self) -> list[str]:
        out, self.pending = self.pending, []
        return out

    def _take(self) -> str:
        """Consume the wait with every held line as one answer (caller holds the lock)."""
        self._spend()
        return "\n".join(self._drain())

    def _spend(self) -> None:
        """Use up the open wait (caller holds the lock); kept in spent so a failed answer can reopen it."""
        self.spent, self._spent_qs = self.waiting_on, self.questions
        self.waiting_on, self.confirmed, self.questions = None, False, []

    def open_questions(self) -> list[dict]:
        """The structured questions of the open question wait, or []."""
        with self.locked:
            return list(self.questions) if self.waiting_on == "question" else []

    def route(self, text: str) -> str:
        """"respond" (and the wait is used up), "hold" (kept until the run waits) or "nudge" for a plain line.
        At a plan gate a typed line is a change to the plan: an answer, since a parked run never reads a nudge."""
        with self.locked:
            if self.waiting_on not in ANSWERED:
                return "nudge"
            if self.confirmed:
                self._spend()
                return "respond"
            self.pending.append(text)
            return "hold"

    def get(self) -> str | None:
        with self.locked:
            return self.waiting_on


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _answer(client, ref: str, text: str, state: WatchState | None = None, say=_stderr) -> str:
    """Send an answer; return "respond", "nudge" or "failed". The server no longer waiting (409): keep the text
    as a nudge. Any other failure: the run may still wait, so the wait stays open and the answer can be typed
    again."""
    try:
        client.respond(ref, text)
        return "respond"
    except cloud_client.CloudError as e:
        if getattr(e, "status", None) == 409:
            say(clean(e) + " (sent as a nudge)")
            client.nudge(ref, text)
            return "nudge"
        if state is not None:
            state.restore()
        say(clean(e) + " (answer not sent: type it again)")
        return "failed"


def handle_input(client, ref: str, line: str, state: WatchState | None = None, say=_stderr) -> str | None:
    """Send one typed line; return what was done: "approve", "cancel", "respond", "nudge", "hold", "failed"
    (not sent) or None."""
    text = line.strip()
    if not text:
        return None
    if text == "/approve":
        client.respond(ref, "approve")
        return "approve"
    if text == "/cancel":
        client.cancel(ref)
        return "cancel"
    if state is None:
        client.nudge(ref, text)
        return "nudge"
    text = expand_shorthand(text, state.open_questions()) or text
    action = state.route(text)
    if action == "respond":
        return _answer(client, ref, text, state, say)
    if action == "nudge":
        client.nudge(ref, text)
    else:
        say("\u00b7 answer held until the run waits for it")
    return action


def _do(client, ref: str, action: str, text: str, state: WatchState | None, say=_stderr) -> None:
    if action == "refresh":
        if state is not None:
            state.seed(client.task(ref))
    elif action == "respond":
        _answer(client, ref, text, state, say)
    else:
        client.nudge(ref, text)


def _send(client, ref: str, actions, state: WatchState | None = None, say=_stderr) -> None:
    for action, text in actions:
        try:
            _do(client, ref, action, text, state, say)
        except cloud_client.CloudError as e:
            say(clean(e))


def _start_state(client, ref: str, state: WatchState) -> None:
    """Mark the run's events so far as history, then take its wait from the server.

    The order matters: an event after the marked id is live and updates the state itself."""
    try:
        evs = client.events(ref)
        ids = [e.get("id") for e in evs if isinstance(e, dict)] if isinstance(evs, list) else []
        state.history_until = max([i for i in ids if isinstance(i, int)], default=0)
    except cloud_client.CloudError:
        pass  # no marker: every streamed event counts as live
    try:
        state.seed(client.task(ref))
    except cloud_client.CloudError:
        state.history_until = 0  # no snapshot to stand in for history: let the replay set the wait


def _read_input(client, ref: str, state: WatchState | None = None) -> None:
    for line in sys.stdin:
        try:
            handle_input(client, ref, line, state)
        except cloud_client.CloudError as e:
            print(clean(e), file=sys.stderr, flush=True)


def _is_terminal(ev) -> bool:
    d = ev.get("data") if isinstance(ev, dict) else None
    return isinstance(d, dict) and ev.get("kind") == "status" and d.get("to") in TERMINAL


def _finished(ev, terminal_seen: bool) -> bool:
    """True when nothing more is worth waiting for: a terminal status that embeds its result, or a result after one.

    A bare terminal status is not final: the stream (bounded by its grace period) may still deliver the result."""
    if _is_terminal(ev):
        return bool(ev["data"].get("result"))
    return terminal_seen and isinstance(ev, dict) and ev.get("kind") == "result"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cloud watch")
    p.add_argument("ref")
    p.add_argument("--after", type=int, default=0)
    p.add_argument("--follow", action="store_true", help="stream even when an agent runs this without a terminal")
    a = p.parse_args(argv)
    if not a.follow and factory_api.agent_without_tty():
        args = [a.ref, *(["--after", str(a.after)] if a.after else [])]  # keep the cursor: the terminal must skip too
        print(factory_api.watch_handoff(factory_api.watch_command("cloud", args), a.ref))
        return 0
    cfg = cloud_config.load()
    if not cfg or not cfg.get("url") or not cfg.get("token"):
        print("not logged in: run superlite-cli cloud login", file=sys.stderr)
        return 1
    client = cloud_client.Client(cfg["url"], cfg["token"])
    if _panel_ok(sys.stdin, sys.stdout):
        return _watch_panel(client, cfg, a)
    return _watch_plain(client, cfg, a)


def _panel_ok(stdin, stdout) -> bool:
    return term_io.supported(stdin, stdout)


def _mask(e, token: str) -> str:
    return clean(str(e).replace(token, "***"))


def _watch_plain(client, cfg, a) -> int:
    state = WatchState()
    _start_state(client, a.ref, state)
    threading.Thread(target=_read_input, args=(client, a.ref, state), daemon=True).start()
    model = agent_panel.PanelModel(a.ref)
    mlock = threading.Lock()
    color = use_color()
    terminal, echoes = False, reply_echo.Echoes()
    offset = time.monotonic() - time.time()
    try:
        for ev in cloud_stream.events(cfg["url"], cfg["token"], a.ref, after=0 if a.after > 0 else a.after):
            held = state.observe(ev)
            if a.after > 0 and ev.get("id", 0) <= a.after:
                _replay(ev, model, mlock, color, offset)
                _send(client, a.ref, held, state)
                terminal = terminal or _is_terminal(ev)
                continue
            flat = agent_panel.flatten(ev)
            line = model.apply(flat, time.monotonic(), color) if flat is not None else render(echoes.mark(ev))
            if line:
                print(line, flush=True)
            _send(client, a.ref, held, state)
            if _finished(ev, terminal):
                return 0
            terminal = terminal or _is_terminal(ev)
    except cloud_client.CloudError as e:
        print(_mask(e, cfg["token"]), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


def _event_time(ev, offset=None):
    value = ev.get("at")
    if value is None and isinstance(ev.get("data"), dict):
        value = ev["data"].get("at")
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
                value = dt.replace(tzinfo=dt.tzinfo or datetime.timezone.utc).timestamp()
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        datetime.datetime.fromtimestamp(value, datetime.timezone.utc)
        if offset is None:
            offset = time.monotonic() - time.time()
        at = offset + value
        return at if math.isfinite(at) else None
    except (ValueError, OverflowError, OSError):
        return None


def _feed_event(ev, model, mlock, screen, color, offset=None, echoes=None) -> None:
    flat = agent_panel.flatten(ev)
    at = _event_time(ev, offset)
    with mlock:
        model.mark(time.monotonic() if at is None else at)
    if flat is not None:
        with mlock:
            at = _event_time(ev, offset)
            line = model.apply(flat, time.monotonic() if at is None else at, color)
    else:
        line = render(echoes.mark(ev) if echoes is not None else ev, color)
    if line:
        screen.feed(line)
    if _is_terminal(ev):
        with mlock:
            at = _event_time(ev, offset)
            model.finish_all(time.monotonic() if at is None else at)
        screen.redraw(time.monotonic())


def _replay(ev, model, mlock, color, offset=None):
    flat = agent_panel.flatten(ev)
    with mlock:
        model.mark(_event_time(ev, offset))  # no time on a replayed event: the clock shows ?:??
    if flat is not None or _is_terminal(ev):
        with mlock:
            if flat is not None:
                model.apply(flat, _event_time(ev, offset), color)
            else:
                model.finish_all(_event_time(ev, offset))


def _pump(cfg, a, model, mlock, screen, color, stop=None, client=None, state=None) -> None:
    terminal, echoes = False, reply_echo.Echoes()
    offset = time.monotonic() - time.time()
    replaying = a.after > 0
    for ev in cloud_stream.events(cfg["url"], cfg["token"], a.ref, after=0 if a.after > 0 else a.after):
        if stop is not None and stop.is_set():
            return
        if state is not None:
            _send(client, a.ref, state.observe(ev), state, lambda m: screen.feed("\u2717 " + m))
        if a.after > 0 and ev.get("id", 0) <= a.after:
            _replay(ev, model, mlock, color, offset)
            continue
        if replaying:
            screen.redraw(time.monotonic())
            replaying = False
        _feed_event(ev, model, mlock, screen, color, offset, echoes)
        if _finished(ev, terminal):
            break
        terminal = terminal or _is_terminal(ev)
    if replaying and (stop is None or not stop.is_set()):
        screen.redraw(time.monotonic())


def _pump_main(cfg, a, model, mlock, screen, color, stop, errors, client=None, state=None):
    try:
        _pump(cfg, a, model, mlock, screen, color, stop, client, state)
    except BaseException as e:
        errors.append(e)
    finally:
        stop.set()


def _raise_pump_error(errors):
    if errors:
        raise errors[0]


def _watch_panel(client, cfg, a) -> int:
    out = sys.stdout
    color = use_color(out)
    model = agent_panel.PanelModel(a.ref)
    mlock = threading.Lock()
    stop = threading.Event()
    winch = threading.Event()
    submissions = queue.Queue()
    errors = []
    state = WatchState()
    _start_state(client, a.ref, state)

    def rows(now, width, max_rows):
        with mlock:
            return model.rows(now, width, max_rows, color)

    def size():
        s = shutil.get_terminal_size((80, 24))
        return s.columns, s.lines

    screen = agent_screen.Screen(out, size, rows)

    def ticker():
        # the SIGWINCH handler only sets winch; without SIGWINCH the tick polls the size
        while not stop.is_set():
            winch.wait(1.0)
            winch.clear()
            if not stop.is_set():
                screen.redraw(time.monotonic())

    def submit(text):
        try:
            if handle_input(client, a.ref, text, state, screen.feed) not in ("hold", "failed"):
                screen.feed("\u2192 sent")
        except cloud_client.CloudError as e:
            screen.feed("\u2717 " + _mask(e, cfg["token"]))

    def submit_worker():
        while not stop.is_set():
            try:
                text = submissions.get(timeout=0.1)
            except queue.Empty:
                continue
            if not stop.is_set():
                submit(text)

    def keys(raw):
        ed = line_editor.LineEditor()
        while not stop.is_set():
            data = raw.read()
            if not data:
                return
            dirty = False
            for act, text in ed.feed(data):
                if act == "submit":
                    submissions.put(text)
                    dirty = True
                elif act == "exit":
                    stop.set()
                    return
                elif act == "redraw":
                    dirty = True
            if dirty:
                screen.set_input(ed.buf, ed.cur)
            if b"\x0c" in data:
                screen.refresh(time.monotonic())

    main_thread = threading.current_thread() is threading.main_thread()
    saved = {}
    if main_thread:
        def _term(*_):
            raise KeyboardInterrupt
        saved[signal.SIGTERM] = signal.signal(signal.SIGTERM, _term)
        if term_io.watches_resize():
            saved[signal.SIGWINCH] = signal.signal(signal.SIGWINCH, lambda *_: winch.set())
    err = None
    rc = 0
    try:
        with term_io.RawInput(sys.stdin) as raw, term_io.VTOutput(out):
            try:
                screen.start()
                threading.Thread(target=ticker, daemon=True).start()
                threading.Thread(target=submit_worker, daemon=True).start()
                threading.Thread(target=keys, args=(raw,), daemon=True).start()
                threading.Thread(target=_pump_main,
                                 args=(cfg, a, model, mlock, screen, color, stop, errors, client, state), daemon=True).start()
                stop.wait()
                _raise_pump_error(errors)
            except cloud_client.CloudError as e:
                err, rc = _mask(e, cfg["token"]), 1
            except KeyboardInterrupt:
                rc = 0
            finally:
                stop.set()
                winch.set()
                screen.close()
                raw.close()
    finally:
        for sig, old in saved.items():
            if old is not None:
                signal.signal(sig, old)
    if err is not None:
        print(err, file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
