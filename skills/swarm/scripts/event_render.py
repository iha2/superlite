"""How a cloud run's events read in a terminal: the watch pane prints render(), the runs pane feed keeps
render_feed() lines. Agent messages (text, a question's text) are markdown, drawn by md_render."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import md_render  # noqa: E402
import reply_echo  # noqa: E402
from terminal_text import clean  # noqa: E402
from cloud_questions import parse_questions, question_lines, strip_question_block  # noqa: E402

TERMINAL = {"done", "failed", "cancelled"}


def use_color(stream=None) -> bool:
    stream = stream if stream is not None else sys.stdout
    try:
        tty = bool(stream.isatty())
    except (AttributeError, ValueError):
        tty = False
    return tty and not os.environ.get("NO_COLOR")


_STYLES = {"dim": "2", "bold": "1", "green": "32", "red": "31", "yellow": "33", "cyan": "36", "dim_italic": "2;3"}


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


def render_feed(event: dict, color: bool | None = None) -> list | None:
    """The event's feed lines; an agent message is one md_render.Doc line, rendered when the feed is wrapped."""
    if not isinstance(event, dict):
        return None
    color = use_color() if color is None else color
    d = event.get("data")
    d = d if isinstance(d, dict) else {}
    kind = event.get("kind")
    if kind == "text":
        text = strip_question_block(clean(d.get("text"), keep_newlines=True)).strip("\n")
        return [md_render.Doc(text, color, "\u23fa ", "  ")] if text.strip() else None
    if kind == "question":  # echo: the text event already showed this message (reply_echo)
        txt, qs = clean(d.get("text"), keep_newlines=True).strip("\n"), parse_questions(d.get("questions"))
        more: list = []
        if event.get("echo"):
            head = reply_echo.marker(qs)
        elif event.get("whole"):  # the rest of a cut reply may start inside a code block: not markdown on its own
            head, *more = f"? {txt}".split("\n")
        else:
            head = md_render.Doc(txt, color, "? ", "  ") if txt.strip() else "?" if qs else None
        asked = question_lines(qs, lambda t: _sty(t, "dim", color)) if qs else []
        return [head, *(f"  {ln}" if ln else "" for ln in more), *asked] if head else None
    s = _other(event, kind, d, color)
    return s.split("\n") if s else None


def render(event: dict, color: bool | None = None, width: int | None = None) -> str | None:
    """The event as printed text; markdown is laid out at width (default: the terminal's)."""
    lines = render_feed(event, color)
    if not lines:
        return None
    cols = width or shutil.get_terminal_size((100, 24)).columns
    out: list[str] = []
    for ln in lines:
        out.extend(ln.rows(cols) if isinstance(ln, md_render.Doc) else [ln])
    return "\n".join(out)


def _other(event: dict, kind, d: dict, color: bool) -> str | None:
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
        target = " ".join(clean(d.get("target")).split())
        return _sty(f"  \u23bf {tool}" + (f"  {target}" if target else ""), "dim", color)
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
    if kind == "preview":
        url = clean(d.get("url"))
        if not url.startswith(("https://", "http://")) or " " in url:
            return None
        name = clean(d.get("label")) or clean(d.get("port"))
        return _sty(f"\u2197 preview {name} \u2192 {url}", "cyan", color)
    if kind == "result":
        txt = clean(strip_question_block(str(d.get("result") or d.get("text") or ""))).strip()
        return _sty(f"\u2713 result: {txt}", "green", color) if txt and not event.get("echo") else None
    return None
