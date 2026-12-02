"""PanelModel: agent events to tree rows and feed lines."""

import terminal_text

_GREEN, _DIM, _RED, _OFF = "\x1b[32m", "\x1b[2m", "\x1b[31m", "\x1b[0m"


def _tok(n: int) -> str:
    return str(n) if n < 1000 else f"{n / 1000:.1f}k"


def _clock(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60}:{s % 60:02d}"


def flatten(wire: dict) -> dict | None:
    """Turn a cloud_stream agent event into the flat dict PanelModel.apply takes."""
    if not isinstance(wire, dict) or wire.get("kind") != "agent":
        return None
    data = wire.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        return None
    return {**data, "kind": "agent"}


class _Agent:
    def __init__(self, id, parent, type, tier, task, start):
        self.id, self.parent, self.type, self.tier, self.task = id, parent, type, tier, task
        self.start = start
        self.end = None
        self.state = "running"
        self.tokens = 0
        self.seq = 0


class PanelModel:
    def __init__(self, run: str) -> None:
        self.run = terminal_text.clean(run)
        self._agents: dict[str, _Agent] = {}
        self._main_start: float | None = None
        self._main_end: float | None = None

    def running(self) -> int:
        return sum(1 for a in self._agents.values() if a.state == "running")

    def _tokens(self) -> int:
        return sum(a.tokens for a in self._agents.values())

    def apply(self, event: dict, at: float, color: bool = False) -> str | None:
        if not isinstance(event, dict) or event.get("kind") != "agent":
            return None
        i, state = event.get("id"), event.get("state")
        if not isinstance(i, str) or not isinstance(at, (int, float)):
            return None
        if self._main_start is None:
            self._main_start = at
        if state == "start":
            if i in self._agents:
                return None
            parent = event.get("parent")
            a = _Agent(i, parent if isinstance(parent, str) else None,
                       terminal_text.clean(event.get("type") or "agent"),
                       terminal_text.clean(event.get("tier") or "?"),
                       terminal_text.clean(event.get("task") or ""), at)
            a.seq = len(self._agents)
            tk = event.get("tokens")
            a.tokens = tk if isinstance(tk, int) else 0
            self._agents[i] = a
            sym = f"{_GREEN}▶{_OFF}" if color else "▶"
            return f"{sym} {a.type} ({a.tier}) started {a.task}"
        a = self._agents.get(i)
        if a is None:
            return None
        tk = event.get("tokens")
        if state == "update":
            if a.state == "running" and isinstance(tk, int):
                a.tokens = tk
            return None
        if state in ("done", "failed") and a.state == "running":
            a.state, a.end = state, at
            if isinstance(tk, int) and tk:
                a.tokens = tk
            if state == "done":
                line = f"■ {a.type} finished {a.task}"
                return f"{_DIM}{line}{_OFF}" if color else line
            line = f"■ {a.type} failed {a.task}"
            return f"{_RED}{line}{_OFF}" if color else line
        return None

    def finish_all(self, at: float) -> None:
        for a in self._agents.values():
            if a.state == "running":
                a.state, a.end = "done", at
        if self._main_end is None:
            self._main_end = at
            if self._main_start is None:
                self._main_start = at

    def _order(self) -> list[tuple[_Agent, int]]:
        kids: dict[str | None, list[_Agent]] = {}
        for a in self._agents.values():
            parent = a.parent if a.parent in self._agents and a.parent != a.id else None
            kids.setdefault(parent, []).append(a)
        out: list[tuple[_Agent, int]] = []
        seen = set()

        def walk(pid, depth):
            for c in kids.get(pid, []):
                if c.id in seen:
                    continue
                seen.add(c.id)
                out.append((c, depth))
                walk(c.id, depth + 1)

        walk(None, 1)
        for a in self._agents.values():
            if a.id not in seen:
                seen.add(a.id)
                out.append((a, 1))
                walk(a.id, 2)
        return out

    @staticmethod
    def _cut(text: str, width: int) -> str:
        return terminal_text.cut(text, width)

    def _paint(self, text: str, running: bool, state: str, color: bool) -> str:
        if not color:
            return text
        c = _GREEN if running else (_RED if state == "failed" else _DIM)
        return text.replace("●", f"{c}●{_OFF}", 1)

    def rows(self, now: float, width: int, max_rows: int, color: bool) -> list[str]:
        header = f"agents · {self.run} · {self.running()} running · {_tok(self._tokens())} tokens"
        out = [self._cut(header, width)]
        budget = max_rows - 1
        if budget <= 0:
            return out[:max(max_rows, 0)]
        ms = self._main_start if self._main_start is not None else now
        main_run = self._main_end is None
        main_el = (now if main_run else self._main_end) - ms
        out.append(self._paint(self._cut(f"● main  {_clock(main_el)}", width), main_run,
                               "done", color))
        order = self._order()
        budget -= 1
        hidden = 0
        if len(order) > budget:
            keep_n = max(budget - 1, 0)
            run = [t for t in order if t[0].state == "running"]
            ended = sorted((t for t in order if t[0].state != "running"),
                           key=lambda t: t[0].end if t[0].end is not None else 0, reverse=True)
            chosen = {t[0].id for t in (run + ended)[:keep_n]}
            hidden = len(order) - len(chosen)
            order = [t for t in order if t[0].id in chosen]
        for a, depth in order:
            end = now if a.end is None else a.end
            text = (f"{'  ' * depth}└ ● {a.type} ({a.tier}) {a.task}  "
                    f"{_clock(end - a.start)} {_tok(a.tokens)}")
            out.append(self._paint(self._cut(text, width), a.state == "running", a.state, color))
        if hidden:
            out.append(self._cut(f"  +{hidden} more", width))
        return out
