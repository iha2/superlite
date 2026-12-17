"""A run's events laid out like Claude Code's transcript, so the feed reads as a markdown document.

layout() turns events into exactly one feed item per event, so a scroll anchor (event, row) and the eviction count
stay put when the view changes. An item renders to rows at a width (rows(cols)) and may render to none.

- Agent messages lead: rendered markdown, an accent ⏺ marker, a blank line before and after.
- Tool calls are dim one-liners cut to the width, never wrapped. By default a run of them between two messages is
  one summary line (`⎿ 6 tool calls (Bash ×5, Skill ×1)`), drawn by the run's first event; verbose shows each.
- A subagent's lines (events tagged `agent`, and on older servers a bare one-word ack like `READY`) are not the
  main agent's: hidden by default (the agents strip under the input box carries them), indented under the agent's
  task in verbose. The main agent's own Agent and Task calls are on the strip too, so only verbose lists them.
- A run of status events is one dim line (`· queued → running`). A resume after a wait (an answer or a nudge)
  starts with a thin rule carrying the time and, when known, the answer: `──── you answered: btree · 04:06 ────`.
"""
from __future__ import annotations

import datetime
import os
import re
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import event_render  # noqa: E402
import md_render  # noqa: E402
import reply_echo  # noqa: E402
import runs_render  # noqa: E402
from terminal_text import clean  # noqa: E402

QUIET = ("tool", "file", "thinking")  # between two messages: collapsed into one summary line
ACCENT = "1;36"
TERMINAL = event_render.TERMINAL
PARKED = ("waiting", *TERMINAL)  # leaving one of these for queued or running is a new turn
AGENT_TOOLS = ("Agent", "Task")
_ACK = re.compile(r"[A-Z][A-Z_]{2,15}[.!]?")  # READY, DONE.: a prime or hand-off ack, never a main-agent message


def _paint(s: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{s}\x1b[0m" if color and s else s


def _fit(s: str, n: int) -> str:
    """s cut to n display cells (md_render.cells) with an ellipsis."""
    if md_render.cells(s) <= n:
        return s
    out, w, _ = runs_render._walk(s, max(n - 1, 0), runs_render._tw)
    return out + "…" if n > 0 else ""


def wrap_plain(ln: str, cols: int) -> tuple:
    """A plain feed line wrapped to cols; ⏺ blocks and indented lines keep a two-space hanging indent."""
    lead = runs_render.strip(ln)[:2]
    return tuple(runs_render.wrap(ln, cols, "  " if lead[:1] == "⏺" or lead == "  " else ""))


class Item(str):
    """One event's feed rows. parts: ("wrap", text) | ("cut", text, style) | ("doc", Doc) | ("rule", label).
    Its text is the parts' text, so a search of the feed finds the words. An item that is only plain lines equals
    the same plain string."""

    def __new__(cls, parts=(), top: bool = False, color: bool = False):
        self = super().__new__(cls, "\n".join(str(p[1]) for p in parts))
        self.parts, self.top, self.color = tuple(parts), bool(top and parts), bool(color)
        return self

    def _plain(self) -> bool:
        return not self.top and all(p[0] == "wrap" for p in self.parts)

    def _key(self):
        return ("item", self.top, self.color, self.parts)

    def __eq__(self, other):
        if isinstance(other, Item):
            return self._key() == other._key()
        if isinstance(other, str) and not isinstance(other, md_render.Doc):
            return self._plain() and str.__eq__(self, other)
        return NotImplemented

    def __ne__(self, other):
        r = self.__eq__(other)
        return r if r is NotImplemented else not r

    def __hash__(self):
        return str.__hash__(self) if self._plain() else hash(self._key())

    def rows(self, cols: int) -> tuple:
        out: list = [""] if self.top else []
        for p in self.parts:
            if p[0] == "doc":
                out += p[1].rows(cols)
            elif p[0] == "wrap":
                out += wrap_plain(p[1], cols)
            elif p[0] == "cut":
                out.append(_paint(_fit(p[1], cols), p[2], self.color))
            else:  # rule
                label = _fit(f"──── {p[1]} ", cols)
                out.append(_paint(label + "─" * max(cols - md_render.cells(label), 0), "2", self.color))
        return tuple(out)


def clock_time(at) -> str:
    """HH:MM in local time for an event's ISO or epoch `at`, or "" when it has none."""
    try:
        if isinstance(at, (int, float)) and not isinstance(at, bool):
            dt = datetime.datetime.fromtimestamp(at)
        elif isinstance(at, str) and at:
            dt = datetime.datetime.fromisoformat(at.replace("Z", "+00:00"))
            dt = dt.astimezone() if dt.tzinfo else dt
        else:
            return ""
    except (ValueError, OverflowError, OSError):
        return ""
    return dt.strftime("%H:%M")


def _kind(ev) -> str:
    return ev.get("kind") if isinstance(ev, dict) else ""


def _data(ev) -> dict:
    d = ev.get("data") if isinstance(ev, dict) else None
    return d if isinstance(d, dict) else {}


def _tool_line(ev) -> str:
    d = _data(ev)
    target = " ".join(clean(d.get("target")).split())
    return f"  ⎿ {clean(d.get('tool'))}" + (f"  {target}" if target else "")


def _sub(ev) -> bool:
    """A subagent's event: tagged with its Agent call, or (untagged, from an older server) a bare one-word ack."""
    d = _data(ev)
    if isinstance(d.get("agent"), str) and d["agent"]:
        return True
    return _kind(ev) == "text" and bool(_ACK.fullmatch(str(d.get("text") or "").strip()))


def _agent_names(events: list) -> dict:
    names: dict = {}
    for e in events:
        d = _data(e)
        if _kind(e) == "agent" and isinstance(d.get("id"), str) and clean(d.get("task")):
            names[d["id"]] = next((ln for ln in clean(d["task"]).splitlines() if ln.strip()), "")
    return names


def _sub_parts(ev, names: dict) -> list:
    """A subagent's line, indented under its agent: `    T1 seed · text` or `      ⎿ Bash  ls`, dim, never wrapped."""
    d = _data(ev)
    if _kind(ev) == "tool":
        return [("cut", "    " + _tool_line(ev), "2")] if clean(d.get("tool")) else []
    if _kind(ev) == "file":
        path = clean(d.get("path"))
        return [("cut", f"        {path}", "2")] if path else []
    text = " ".join(clean(d.get("text")).split())
    if not text:
        return []
    who = names.get(d.get("agent"), "")
    return [("cut", "    " + (f"{who} · " if who else "") + text, "2")]


def _quiet(group: list, color: bool, verbose: bool, names: dict | None = None) -> list:
    """Parts for each event of a run of tool, file and thinking events (and subagent lines)."""
    mine = [e for e in group if not _sub(e)]
    tools = [e for e in mine if _kind(e) == "tool" and clean(_data(e).get("tool"))
             and (verbose or clean(_data(e).get("tool")) not in AGENT_TOOLS)]
    if verbose:
        out = []
        for e in group:
            if _sub(e):
                out.append(_sub_parts(e, names or {}))
            elif _kind(e) == "tool":
                out.append([("cut", _tool_line(e), "2")] if any(e is t for t in tools) else [])
            elif _kind(e) == "file":
                path = clean(_data(e).get("path"))
                out.append([("cut", f"      {path}", "2")] if path else [])
            else:
                s = event_render.render_feed(e, color)
                out.append([("wrap", ln) for ln in s] if s else [])
        return out
    if len(tools) == 1:
        head = ("cut", _tool_line(tools[0]), "2")
    elif tools:
        counts: dict = {}
        for e in tools:
            name = clean(_data(e).get("tool"))
            counts[name] = counts.get(name, 0) + 1
        names = sorted(counts, key=lambda n: -counts[n])  # stable: ties keep first-seen order
        head = ("cut", f"  ⎿ {len(tools)} tool calls (" + ", ".join(f"{n} ×{counts[n]}" for n in names) + ")", "2")
    elif any(_kind(e) in ("thinking", "file") for e in mine):
        head = ("cut", "  ✻ Thinking…", "2")
    else:
        return [[] for _ in group]  # only subagent lines and Agent calls: the strip shows them
    return [[head]] + [[] for _ in group[1:]]


def _chain(tos: list, result, color: bool) -> tuple:
    line = " → ".join(t for i, t in enumerate(tos) if i == 0 or t != tos[i - 1])
    if result:
        line += f": {clean(result)}"
    last = tos[-1]
    if last == "done":
        return ("wrap", event_render._sty(f"✓ {line}", "green", color))
    if last in TERMINAL:
        return ("wrap", event_render._sty(f"✗ {line}", "red", color))
    return ("cut", f"· {line}", "2")


def _turn(ev, nudged: bool) -> str:
    ans = ev.get("answer") if isinstance(ev, dict) else None
    if isinstance(ans, (tuple, list)) and len(ans) == 2:
        verb, text = clean(ans[0]), " ".join(clean(ans[1]).split())
        label = f"you {verb}: {text}" if text else f"you {verb}"
    else:
        label = "resumed after a nudge" if nudged else "resumed"
    t = clock_time(ev.get("at") if ev.get("at") is not None else ev.get("_seen"))
    return f"{label} · {t}" if t else label


def _statuses(group: list, prev: str | None, nudged: bool, color: bool, collapse: bool = True) -> tuple:
    """Parts and loudness for each event of a run of status events, and the last status."""
    out: list = [([], False) for _ in group]
    seg: list = []  # indexes of the current segment; a resume starts a new one

    def close():
        if seg:
            tos = [clean(_data(group[k]).get("to")) for k in seg]
            first = group[seg[0]]
            rule = [("rule", _turn(first, nudged))] if first.get("_resume") else []
            line = _chain(tos, _data(group[seg[-1]]).get("result"), color) if collapse else \
                ("wrap", event_render._other(first, "status", _data(first), color))
            out[seg[0]] = (rule + [line], bool(rule))

    for k, e in enumerate(group):
        to = clean(_data(e).get("to"))
        if not to:
            continue
        if prev in PARKED and to in ("queued", "running"):
            close()
            seg = [k]
            group[k] = {**e, "_resume": True}
        else:
            seg.append(k)
        prev = to
    close()
    return out, prev


def layout(events: list, color: bool = False, verbose: bool = False, collapse: bool = True) -> list:
    """One Item (or plain note line) per event. collapse=False keeps one line per status (an append-only stream)."""
    out: list = []
    prev_loud = None  # loudness of the last item with rows; None before the first
    last_status, nudged = None, False
    names = _agent_names(events) if verbose else {}
    i, n = 0, len(events)
    while i < n:
        ev, k = events[i], _kind(events[i])
        j = i + 1
        if k in QUIET or _sub(ev):
            while j < n and (_kind(events[j]) in QUIET or _sub(events[j])):
                j += 1
            group = [(p, False, False) for p in _quiet(events[i:j], color, verbose, names)]
        elif k == "status":
            while collapse and j < n and _kind(events[j]) == "status":
                j += 1
            parts, last_status = _statuses(list(events[i:j]), last_status, nudged, color, collapse)
            group = [(p, loud, False) for p, loud in parts]
            nudged = False
        elif k == "_note":
            group = [([("wrap", _data(ev).get("text", ""))], False, False)]
        else:
            group = [_single(ev, color)]
            nudged = nudged or k == "nudge"
        for parts, loud, tail in group:
            top = bool(parts) and prev_loud is not None and not tail and (loud or prev_loud)
            out.append(Item(parts, top, color))
            if parts:
                prev_loud = loud
        i = j
    return out


def _single(ev, color: bool) -> tuple:
    """(parts, loud, tail) for an event that is not grouped. tail: drawn under the item before, with no gap."""
    k = _kind(ev)
    if k == "text":
        lines = event_render.render_feed(ev, color) or []
        lines = [md_render.Doc(ln.src, color, _paint("⏺", ACCENT, color) + " ", "  ")
                 if isinstance(ln, md_render.Doc) else ln for ln in lines]
        return _parts(lines), True, False
    lines = event_render.render_feed(ev, color) or []
    if k == "question":
        return _parts(lines), not ev.get("echo"), bool(ev.get("echo"))
    if k == "result":
        return _parts(lines), False, True
    return _parts(lines), False, False


def _parts(lines: list) -> list:
    return [("doc", ln) if isinstance(ln, md_render.Doc) else ("wrap", ln) for ln in lines if ln is not None]


class Flow:
    """The watch pane's append-only stream laid out like the run feed's one-line-per-tool view: render() gives an
    event's text, a blank line first where the feed has one, or None. Repeated replies are hidden (reply_echo)."""

    KEEP = 64  # recent events kept for context (spacing, the last status, a nudge before a resume)

    def __init__(self):
        self._echoes = reply_echo.Echoes()
        self._evs: list = []

    def mark(self, ev):
        return self._echoes.mark(ev)

    def render(self, ev, color: bool = False, width: int | None = None) -> str | None:
        if not isinstance(ev, dict):
            return None
        self._evs = [*self._evs[-(self.KEEP - 1):], self._echoes.mark(ev)]
        item = layout(self._evs, color, verbose=True, collapse=False)[-1]
        cols = width or shutil.get_terminal_size((100, 24)).columns
        rows = item.rows(cols) if hasattr(item, "rows") else wrap_plain(item, cols)
        return "\n".join(rows) if rows else None
