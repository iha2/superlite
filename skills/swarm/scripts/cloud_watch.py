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
import term_io  # noqa: E402
from terminal_text import clean  # noqa: E402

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
    if kind == "result":
        txt = d.get("result") or d.get("text")
        return _sty(f"\u2713 result: {clean(txt)}", "green", color) if txt else None
    return None


def handle_input(client, ref: str, line: str) -> None:
    text = line.strip()
    if not text:
        return
    if text == "/approve":
        client.respond(ref, "approve")
    elif text == "/cancel":
        client.cancel(ref)
    else:
        client.nudge(ref, text)


def _read_input(client, ref: str) -> None:
    for line in sys.stdin:
        try:
            handle_input(client, ref, line)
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
    threading.Thread(target=_read_input, args=(client, a.ref), daemon=True).start()
    model = agent_panel.PanelModel(a.ref)
    mlock = threading.Lock()
    color = use_color()
    terminal = False
    offset = time.monotonic() - time.time()
    try:
        for ev in cloud_stream.events(cfg["url"], cfg["token"], a.ref, after=0 if a.after > 0 else a.after):
            if a.after > 0 and ev.get("id", 0) <= a.after:
                _replay(ev, model, mlock, color, offset)
                terminal = terminal or _is_terminal(ev)
                continue
            flat = agent_panel.flatten(ev)
            line = model.apply(flat, time.monotonic(), color) if flat is not None else render(ev)
            if line:
                print(line, flush=True)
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


def _feed_event(ev, model, mlock, screen, color, offset=None) -> None:
    flat = agent_panel.flatten(ev)
    if flat is not None:
        with mlock:
            at = _event_time(ev, offset)
            line = model.apply(flat, time.monotonic() if at is None else at, color)
    else:
        line = render(ev, color)
    if line:
        screen.feed(line)
    if _is_terminal(ev):
        with mlock:
            at = _event_time(ev, offset)
            model.finish_all(time.monotonic() if at is None else at)
        screen.redraw(time.monotonic())


def _replay(ev, model, mlock, color, offset=None):
    flat = agent_panel.flatten(ev)
    if flat is not None or _is_terminal(ev):
        with mlock:
            if flat is not None:
                model.apply(flat, _event_time(ev, offset), color)
            else:
                model.finish_all(_event_time(ev, offset))


def _pump(cfg, a, model, mlock, screen, color, stop=None) -> None:
    terminal = False
    offset = time.monotonic() - time.time()
    replaying = a.after > 0
    for ev in cloud_stream.events(cfg["url"], cfg["token"], a.ref, after=0 if a.after > 0 else a.after):
        if stop is not None and stop.is_set():
            return
        if a.after > 0 and ev.get("id", 0) <= a.after:
            _replay(ev, model, mlock, color, offset)
            continue
        if replaying:
            screen.redraw(time.monotonic())
            replaying = False
        _feed_event(ev, model, mlock, screen, color, offset)
        if _finished(ev, terminal):
            break
        terminal = terminal or _is_terminal(ev)
    if replaying and (stop is None or not stop.is_set()):
        screen.redraw(time.monotonic())


def _pump_main(cfg, a, model, mlock, screen, color, stop, errors):
    try:
        _pump(cfg, a, model, mlock, screen, color, stop)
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
            handle_input(client, a.ref, text)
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
                                 args=(cfg, a, model, mlock, screen, color, stop, errors), daemon=True).start()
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
