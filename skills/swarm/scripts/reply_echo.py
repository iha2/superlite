"""One reply, shown once. At the end of a turn the server sends the agent's message three times: a `text` event,
a `question` event (the message minus its questions block and its `Reply to answer` line) and a `result` event.
Echoes remembers the last message a `text` event showed and marks a `question` or `result` that repeats it, so the
feed shows a short marker instead. An older server also caps a `text` event: a repeat of a capped one shows only
the rest."""
import sys
import re
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cloud_questions import _BLOCK  # noqa: E402
from terminal_text import clean  # noqa: E402

ACK = re.compile(r"[A-Z][A-Z_]{2,15}[.!]?")  # READY, DONE.: a prime or hand-off ack, never a main-agent message
TEXT_CAP = 4000  # where an older server cut a text event's message (events stored then stay cut), no other event's
_MARKER = re.compile(r"(?:\A|\n)[ \t]*Reply to answer\s*\Z")  # ends a question turn; the question event drops the line


def _body(text) -> str:
    """The message without its questions block and its closing `Reply to answer` line."""
    return _MARKER.sub("", _BLOCK.sub("", str(text or "")))


def norm(text) -> str:
    """A message reduced for comparison: its _body, control characters and whitespace collapsed."""
    return " ".join(clean(_body(text)).split())


def _raw(ev: dict) -> str:
    d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    return str((d.get("result") if ev.get("kind") == "result" else None) or d.get("text") or "")


def _text(ev: dict) -> str:
    return norm(_raw(ev))


def _child(ev: dict) -> bool:
    """A subagent's text: tagged with its Agent call, or (untagged, from an older server) a bare one-word ack."""
    d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    tagged = isinstance(d.get("agent"), str) and bool(d["agent"])
    return tagged or bool(ACK.fullmatch(str(d.get("text") or "").strip()))


class Echoes:
    def __init__(self) -> None:
        self._last = ""  # the last message a text event showed, normalised
        self._cut = ""  # that message as sent, when the server capped it: a repeat carries more than was shown

    def mark(self, ev):
        """`ev`, or a copy when it is a question or result repeating the last shown message: with `echo: True`, or,
        when that message was capped, with only the rest of the text."""
        if not isinstance(ev, dict):
            return ev
        kind = ev.get("kind")
        if kind == "text":
            t = _text(ev)
            if t and not _child(ev):  # a subagent's message is not the main reply its turn end repeats
                raw = _raw(ev)
                self._last, self._cut = t, raw if len(raw) >= TEXT_CAP else ""
        elif kind in ("question", "result") and self._last:
            if _text(ev) == self._last:
                return {**ev, "echo": True}
            if self._cut and _raw(ev).startswith(self._cut):
                return self._rest(ev)
        return ev

    def _rest(self, ev: dict) -> dict:
        """A repeat of the capped message, reduced to what the cap left out; the whole message then counts as shown."""
        rest = _body(_raw(ev))[len(self._cut):]
        self._last, self._cut = _text(ev), ""
        if not rest.strip():
            return {**ev, "echo": True}
        key = "result" if ev["kind"] == "result" and ev["data"].get("result") else "text"
        return {**ev, "data": {**ev["data"], key: "\u2026" + rest}}


def marker(qs: list) -> str:
    """The short line a question event shows when its message is already on the feed."""
    n = len(qs)
    return f"? {n} question{'s' if n != 1 else ''} \u2014 answer below" if n else "? waiting on your answer"
