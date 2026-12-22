"""One reply, shown once. At the end of a turn the server sends the agent's message three times: a `text` event,
a `question` event (the message minus its questions block) and a `result` event. Echoes remembers the last message
a `text` event showed and marks a `question` or `result` that repeats it, so the feed shows a short marker instead."""
import sys
import re
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cloud_questions import _BLOCK  # noqa: E402
from terminal_text import clean  # noqa: E402

ACK = re.compile(r"[A-Z][A-Z_]{2,15}[.!]?")  # READY, DONE.: a prime or hand-off ack, never a main-agent message


def norm(text) -> str:
    """A message reduced for comparison: questions block removed, control characters and whitespace collapsed."""
    return " ".join(clean(_BLOCK.sub("", str(text or ""))).split())


def _text(ev: dict) -> str:
    d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    return norm(d.get("result") or d.get("text")) if ev.get("kind") == "result" else norm(d.get("text"))


def _child(ev: dict) -> bool:
    """A subagent's text: tagged with its Agent call, or (untagged, from an older server) a bare one-word ack."""
    d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    tagged = isinstance(d.get("agent"), str) and bool(d["agent"])
    return tagged or bool(ACK.fullmatch(str(d.get("text") or "").strip()))


class Echoes:
    def __init__(self) -> None:
        self._last = ""  # the last message a text event showed, normalised

    def mark(self, ev):
        """`ev`, or a copy with `echo: True` when it is a question or result repeating the last shown message."""
        if not isinstance(ev, dict):
            return ev
        kind = ev.get("kind")
        if kind == "text":
            t = _text(ev)
            if t and not _child(ev):  # a subagent's message is not the main reply its turn end repeats
                self._last = t
        elif kind in ("question", "result") and self._last and _text(ev) == self._last:
            return {**ev, "echo": True}
        return ev


def marker(qs: list) -> str:
    """The short line a question event shows when its message is already on the feed."""
    n = len(qs)
    return f"? {n} question{'s' if n != 1 else ''} \u2014 answer below" if n else "? waiting on your answer"
