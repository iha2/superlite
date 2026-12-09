"""PanelModel: agent events to tree rows and feed lines."""

import terminal_text

_GREEN, _DIM, _RED, _OFF = "\x1b[32m", "\x1b[2m", "\x1b[31m", "\x1b[0m"


def _tok(n: int) -> str:
    return str(n) if n < 1000 else f"{n / 1000:.1f}k"


def _clock(start, end) -> str:
    if start is None or end is None:
        return "?:??"
    s = max(0, int(end - start))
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
        self.end_seq = 0


class PanelModel:
    def __init__(self, run: str) -> None:
        self.run = terminal_text.clean(run)
        self._agents: dict[str, _Agent] = {}
        self._main_start: float | None = None
        self._main_end: float | None = None
        self._main_seen = False
        self._main_finished = False
        self._end_seq = 0

    def running(self) -> int:
        return sum(1 for a in self._agents.values() if a.state == "running")

    def _tokens(self) -> int:
        return sum(a.tokens for a in self._agents.values())

    def apply(self, event: dict, at: float | None, color: bool = False) -> str | None:
        if not isinstance(event, dict) or event.get("kind") != "agent":
            return None
        i, state = event.get("id"), event.get("state")
        if not isinstance(i, str) or (at is not None and not isinstance(at, (int, float))):
            return None
        if not self._main_seen:
            self._main_start = at
            self._main_seen = True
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
        tier = terminal_text.clean(event.get("tier")).strip()
        if state in ("update", "done", "failed") and a.tier == "?" and tier not in ("", "?"):
            a.tier = tier
        tk = event.get("tokens")
        if state == "update":
            if a.state == "running" and isinstance(tk, int):
                a.tokens = tk
            return None
        if state in ("done", "failed") and a.state == "running":
            self._finish(a, state, at)
            if isinstance(tk, int) and tk:
                a.tokens = tk
            if state == "done":
                line = f"■ {a.type} finished {a.task}"
                return f"{_DIM}{line}{_OFF}" if color else line
            line = f"■ {a.type} failed {a.task}"
            return f"{_RED}{line}{_OFF}" if color else line
        return None

    def _finish(self, agent, state, at):
        self._end_seq += 1
        agent.state, agent.end, agent.end_seq = state, at, self._end_seq

    def mark(self, at: float | None) -> None:
        """Any run event: the coordinator is running from the first one, even before a subagent starts."""
        if not self._main_seen:
            self._main_start = at
            self._main_seen = True

    def finish_all(self, at: float | None) -> None:
        for a in self._agents.values():
            if a.state == "running":
                self._finish(a, "done", at)
        if not self._main_finished:
            self._main_end = at
            self._main_finished = True
            if not self._main_seen:
                self._main_start = at
                self._main_seen = True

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
        ms = self._main_start if self._main_seen else now
        main_run = not self._main_finished
        main_clock = _clock(ms, now if main_run else self._main_end)
        out.append(self._paint(self._cut(f"● main  {main_clock}", width), main_run,
                               "done", color))
        order = self._order()
        budget -= 1
        hidden = 0
        if len(order) > budget:
            keep_n = max(budget - 1, 0)
            run = [t for t in order if t[0].state == "running"]
            ended = sorted((t for t in order if t[0].state != "running"),
                           key=lambda t: t[0].end_seq, reverse=True)
            chosen = {t[0].id for t in (run + ended)[:keep_n]}
            hidden = len(order) - len(chosen)
            order = [t for t in order if t[0].id in chosen]
        for a, depth in order:
            end = now if a.state == "running" else a.end
            text = (f"{'  ' * depth}└ ● {a.type} ({a.tier}) {a.task}  "
                    f"{_clock(a.start, end)} {_tok(a.tokens)}")
            out.append(self._paint(self._cut(text, width), a.state == "running", a.state, color))
        if hidden:
            out.append(self._cut(f"  +{hidden} more", width))
        return out
