"""Background agents under the run detail's input box, like Claude Code: one dim line per running subagent or
background task (spinner, description, type, elapsed, tools, tokens), and finished ones for RECENT_S seconds.

Built from the run's `agent` events (start, update, done, failed). A server older than those events only sends
`tool` events; then each Agent or Task call counts as running until the turn ends (a result, or the run leaving
running)."""
import datetime

from terminal_text import clean

RECENT_S = 30  # how long a finished agent stays on the strip
MAX_LINES = 5
TASK_CELLS = 60
SPIN, ASPIN = "◐◓◑◒", "-\\|/"
_MARK = {"done": ("✓", "+", "32"), "failed": ("✗", "x", "31")}
_TURN_END = {"waiting", "done", "failed", "cancelled", "error"}
_RUN_END = {"done", "failed", "cancelled", "error"}  # an agent still running at one of these died with the run


def _when(ev):
    """The event's time in epoch seconds: the server's `at`, else when the live stream delivered it."""
    t = ev.get("at")
    if isinstance(t, str):
        try:
            return datetime.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    elif isinstance(t, (int, float)) and not isinstance(t, bool):
        return float(t)
    seen = ev.get("_seen")
    return float(seen) if isinstance(seen, (int, float)) else None


def _data(ev):
    return ev.get("data") if isinstance(ev.get("data"), dict) else {}


def _new(i, t, task="", typ=""):
    return {"id": i, "task": task, "type": typ, "state": "running", "start": t, "end": None,
            "tokens": 0, "tools": 0, "background": False}


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _by_id(events) -> list:
    """Events in server order: two streams can deliver them out of order. Unnumbered ones keep their place."""
    last, keys = 0, []
    for n, e in enumerate(events):
        i = e.get("id") if isinstance(e, dict) else None
        last = i if isinstance(i, int) else last
        keys.append((last, n))
    return [e for _, e in sorted(zip(keys, events), key=lambda p: p[0])]


def agents(events, ended: bool = False) -> list:
    """The run's agents in start order. With the run ended, an agent with no end event is dropped."""
    found: dict = {}
    for ev in _by_id(events):
        if isinstance(ev, dict) and ev.get("kind") == "status" and _data(ev).get("to") in _RUN_END:
            found = {i: a for i, a in found.items() if a["state"] != "running"}  # they ended with the run
            continue
        if not isinstance(ev, dict) or ev.get("kind") != "agent":
            continue
        d = _data(ev)
        i = d.get("id")
        if not isinstance(i, str):
            continue
        t = _when(ev)
        a = found.setdefault(i, _new(i, t))
        for k in ("task", "type"):
            if isinstance(d.get(k), str) and d[k]:
                a[k] = d[k]
        a["tokens"] = max(a["tokens"], _int(d.get("tokens")))
        a["tools"] = max(a["tools"], _int(d.get("tools")))
        a["background"] = a["background"] or d.get("background") is True
        if d.get("state") in _MARK and a["state"] == "running":
            a["state"], a["end"] = d["state"], t
    if found:  # an older server sends no tool count: count each agent's own (tagged) tool events instead
        own: dict = {}
        for ev in events:
            if isinstance(ev, dict) and ev.get("kind") == "tool" and _data(ev).get("agent") in found:
                own[_data(ev)["agent"]] = own.get(_data(ev)["agent"], 0) + 1
        for i, c in own.items():
            found[i]["tools"] = max(found[i]["tools"], c)
    out = list(found.values()) if found else _from_tools(events)
    return [a for a in out if not (ended and a["state"] == "running")]


def _from_tools(events) -> list:
    out: list = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        d, kind = _data(ev), ev.get("kind")
        if kind == "tool" and d.get("tool") in ("Agent", "Task"):
            out.append(_new(ev.get("id"), _when(ev), clean(d.get("target") or "") or "agent"))
        elif kind == "result" or (kind == "status" and (d.get("to") or d.get("status")) in _TURN_END):
            _finish_running(out, _when(ev))
    return out


def _finish_running(agents: list, at) -> None:
    """A turn ended: every agent still running finished at `at`."""
    for a in agents:
        if a["state"] == "running":
            a["state"], a["end"] = "done", at


def _dur(s, short=False) -> str:
    s = max(int(s), 0)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m" if short else f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


def _num(n) -> str:
    return f"{n / 1000:.0f}k" if n >= 1000 else str(n)


def _task(a) -> str:
    first = next((ln for ln in str(a["task"]).splitlines() if ln.strip()), "")
    t = clean(first).strip() or "agent"
    return t if len(t) <= TASK_CELLS else t[:TASK_CELLS - 1] + "…"


def _line(a, now, o) -> str:
    ascii_ = o.get("ascii")
    sep = " - " if ascii_ else " · "
    running = a["state"] == "running"
    if running:
        frames = ASPIN if ascii_ else SPIN
        mark, code = frames[int(o.get("spin", 0)) % len(frames)], "36"
    else:
        uni, asc, code = _MARK[a["state"]]
        mark = asc if ascii_ else uni
    parts = [_task(a)] + ([clean(a["type"])] if a["type"] else [])
    start = a["start"] if a["start"] is not None else now
    parts.append(_dur((now if running else (a["end"] or now)) - start, short=not running))
    if running and a["tools"]:
        parts.append(f"{a['tools']} tool" + ("s" if a["tools"] != 1 else ""))
    if running and a["tokens"]:
        parts.append(f"{_num(a['tokens'])} tokens")
    return "  " + _paint(mark, code, o) + " " + _paint(sep.join(parts), "2", o)


def _paint(s, code, o) -> str:
    return f"\x1b[{code}m{s}\x1b[0m" if o.get("color") else s


def lines(items, now, o, cap: int = MAX_LINES) -> list:
    """Running agents first, then the ones that finished in the last RECENT_S seconds (newest first); at most `cap`
    lines (never more than MAX_LINES), the last one saying how many more there are. Empty when there are none."""
    cap = min(cap, MAX_LINES)
    run = [a for a in items if a["state"] == "running"]
    fin = [a for a in items if a["state"] != "running" and a["end"] is not None and now - a["end"] < RECENT_S]
    shown = run + sorted(fin, key=lambda a: -a["end"])
    if cap <= 0 or not shown:
        return []
    if len(shown) <= cap:
        return [_line(a, now, o) for a in shown]
    if cap == 1:
        return ["  " + _paint(f"{len(run)} agents running" if run else f"{len(shown)} agents", "2", o)]
    keep = shown[:cap - 1]
    return [_line(a, now, o) for a in keep] + ["  " + _paint(f"+{len(shown) - len(keep)} more", "2", o)]
