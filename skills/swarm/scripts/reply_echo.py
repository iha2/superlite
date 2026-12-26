"""One reply, shown once. At the end of a turn the server sends the agent's message three times: a `text` event,
a `question` event (the message minus its questions block and its `Reply to answer` line) and a `result` event.
Echoes remembers the last message a `text` event showed and marks a `question` or `result` that repeats it, so the
feed shows a short marker instead. An older server also caps a `text` event: a repeat of a capped one completes
it (restore), or shows only the rest where the feed is already printed."""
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
_CLOSERS = ("Reply to answer", "```superlite-questions")  # what follows a message and is not part of it


def _body(text) -> str:
    """The message without its questions block and its closing `Reply to answer` line."""
    return _MARKER.sub("", _BLOCK.sub("", str(text or "")))


def _unclip(body: str) -> str:
    """`body` without a last line the cap may have cut out of the closing line or a questions block's fence."""
    head, _, last = body.rpartition("\n")
    last = last.strip()
    return head.rstrip() if last and any(s.startswith(last) for s in _CLOSERS) else body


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
        when that message was capped, with only the rest of the text, and `whole`: the full message, for a feed
        that can still change the capped one (restore)."""
        if not isinstance(ev, dict):
            return ev
        kind = ev.get("kind")
        if kind == "text":
            t = _text(ev)
            if t and not _child(ev):  # a subagent's message is not the main reply its turn end repeats
                raw = _raw(ev)
                self._last, self._cut = t, raw if len(raw) == TEXT_CAP else ""
        elif kind in ("question", "result") and self._last:
            if _text(ev) == self._last:
                return {**ev, "echo": True}
            return self._rest(ev) if self._cut else ev
        return ev

    def _rest(self, ev: dict) -> dict:
        """A repeat of the capped message, reduced to what the cap left out; the whole message then counts as shown.
        Any other event comes back as it is. Both sides are compared as bodies: the question event has no block."""
        full, cut = _body(_raw(ev)).lstrip(), _BLOCK.sub("", self._cut).strip()
        # As shown first: a message may really have a line that starts like the closing line.
        seen = next((c for c in (cut, _body(cut), _unclip(cut)) if c and full.startswith(c)), "")
        if not seen:
            return ev
        rest = full[len(seen):]
        self._last, self._cut = _text(ev), ""
        if not rest.strip():  # only a clipped closing line or fence is wrong on the feed: restore drops it
            return {**ev, "echo": True, "whole": _raw(ev)}
        key = "result" if ev["kind"] == "result" and ev["data"].get("result") else "text"
        return {**ev, "data": {**ev["data"], key: "\u2026" + rest}, "whole": _raw(ev)}


def restore(events: list, ev: dict) -> dict:
    """Give the capped text in `events` that `ev` (from mark) repeats its whole message, so it renders as if it was
    never cut, and return `ev` as an echo. When that text is not there any more, `ev` keeps the rest."""
    whole = ev.get("whole")
    for i in range(len(events) - 1, -1, -1) if whole else ():
        old = events[i]
        if old.get("kind") == "text" and len(_raw(old)) == TEXT_CAP and not _child(old):
            events[i] = {**old, "data": {**old["data"], "text": whole}}
            return {**ev, "echo": True}
    return ev


def marker(qs: list) -> str:
    """The short line a question event shows when its message is already on the feed."""
    n = len(qs)
    return f"? {n} question{'s' if n != 1 else ''} \u2014 answer below" if n else "? waiting on your answer"
