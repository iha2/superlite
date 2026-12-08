"""T13: watch pane. Prints a cloud run's live events; input lines nudge, approve or cancel."""
from __future__ import annotations

import argparse
import os
import re
import sys
import threading
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402
import cloud_config  # noqa: E402
import factory_api  # noqa: E402
import cloud_stream  # noqa: E402

PLAN_MARKER = "Reply approve to start"
TERMINAL = {"done", "failed", "cancelled"}
_WS = re.compile(r"[\r\n\t]+")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(v, keep_newlines: bool = False) -> str:
    """Strip control chars from server data. keep_newlines keeps \n (multi-line messages); everything else is stripped."""
    s = str(v if v is not None else "")
    if keep_newlines:
        s = re.sub(r"\r\n|\r", "\n", s).replace("\t", " ")
        return "\n".join(_CTRL.sub("", ln) for ln in s.split("\n"))
    return _CTRL.sub("", _WS.sub(" ", s))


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
        text = clean(d.get("text"), keep_newlines=True).strip("\n")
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
    if kind == "question":
        txt = clean(d.get("text"))
        return f"? {txt}" if txt else None
    if kind == "result":
        txt = d.get("result") or d.get("text")
        return _sty(f"\u2713 result: {clean(txt)}", "green", color) if txt else None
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
        self.history_until = 0  # events up to this id are history: shown, but they never open or close a wait

    def seed(self, task) -> None:
        """Start from the run's current state, so a cursor past the question still answers it."""
        if not isinstance(task, dict) or task.get("status") != "waiting":
            return
        on = task.get("waiting_on")
        with self.locked:
            if on in ("question", "plan"):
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
            elif kind == "result" and PLAN_MARKER in str(d.get("result") or d.get("text") or ""):
                self.waiting_on, self.confirmed = "plan", False
            elif kind == "status" and d.get("to") == "waiting":
                if self.waiting_on is None:
                    return [("refresh", "")]  # the cursor skipped what it waits on: ask the server
                if self.waiting_on == "question" and self.pending:
                    return [("respond", self._take())]  # one answer per wait
                self.confirmed = True
            elif kind == "status":
                self.waiting_on, self.confirmed = None, False
                return [("nudge", t) for t in self._drain()]  # the wait never came: keep the text as a nudge
        return []

    def _historical(self, event) -> bool:
        eid = event.get("id")
        return isinstance(eid, int) and eid <= self.history_until

    def restore(self) -> None:
        """An answer failed in transit: the run may still wait, so keep the wait open for a retry."""
        with self.locked:
            self.waiting_on, self.confirmed = "question", True

    def _drain(self) -> list[str]:
        out, self.pending = self.pending, []
        return out

    def _take(self) -> str:
        """Consume the question wait with every held line as one answer (caller holds the lock)."""
        self.waiting_on, self.confirmed = None, False
        return "\n".join(self._drain())

    def route(self, text: str) -> str:
        """"respond" (and the wait is used up), "hold" (kept until the run waits) or "nudge" for a plain line."""
        with self.locked:
            if self.waiting_on != "question":
                return "nudge"
            if self.confirmed:
                self.waiting_on, self.confirmed = None, False
                return "respond"
            self.pending.append(text)
            return "hold"

    def get(self) -> str | None:
        with self.locked:
            return self.waiting_on


def _answer(client, ref: str, text: str, state: WatchState | None = None) -> None:
    """Send an answer. The server no longer waiting (409): keep the text as a nudge. Any other failure: the run
    may still wait, so the wait stays open and the answer can be typed again."""
    try:
        client.respond(ref, text)
    except cloud_client.CloudError as e:
        if getattr(e, "status", None) == 409:
            print(clean(e) + " (sent as a nudge)", file=sys.stderr, flush=True)
            client.nudge(ref, text)
            return
        if state is not None:
            state.restore()
        print(clean(e) + " (answer not sent: type it again)", file=sys.stderr, flush=True)


def handle_input(client, ref: str, line: str, state: WatchState | None = None) -> None:
    text = line.strip()
    if not text:
        return
    if text == "/approve":
        client.respond(ref, "approve")
    elif text == "/cancel":
        client.cancel(ref)
    elif state is None:
        client.nudge(ref, text)
    else:
        action = state.route(text)
        if action == "respond":
            _answer(client, ref, text, state)
        elif action == "nudge":
            client.nudge(ref, text)
        else:
            print("\u00b7 answer held until the run waits for it", file=sys.stderr, flush=True)


def _do(client, ref: str, action: str, text: str, state: WatchState | None) -> None:
    if action == "refresh":
        if state is not None:
            state.seed(client.task(ref))
    elif action == "respond":
        _answer(client, ref, text, state)
    else:
        client.nudge(ref, text)


def _send(client, ref: str, actions, state: WatchState | None = None) -> None:
    for action, text in actions:
        try:
            _do(client, ref, action, text, state)
        except cloud_client.CloudError as e:
            print(clean(e), file=sys.stderr, flush=True)


def _start_state(client, ref: str, state: WatchState) -> None:
    """Mark the run's events so far as history, then take its wait from the server.

    The order matters: an event after the marked id is live and updates the state itself."""
    try:
        ids = [e.get("id") for e in client.events(ref) if isinstance(e, dict)]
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
    state = WatchState()
    _start_state(client, a.ref, state)
    threading.Thread(target=_read_input, args=(client, a.ref, state), daemon=True).start()
    terminal = False
    try:
        for ev in cloud_stream.events(cfg["url"], cfg["token"], a.ref, after=a.after):
            held = state.observe(ev)
            line = render(ev)
            if line:
                print(line, flush=True)
            _send(client, a.ref, held, state)
            if _finished(ev, terminal):
                return 0
            terminal = terminal or _is_terminal(ev)
    except cloud_client.CloudError as e:
        print(clean(str(e).replace(cfg["token"], "***")), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
