"""Run detail: one run's feed, prompt and input, routed through the real cloud_watch."""
import sys
import threading
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402
import cloud_watch  # noqa: E402
import runs_render  # noqa: E402
from terminal_text import clean  # noqa: E402

LOGIN_EXPIRED = "⚿ login expired · run /superlite:factory login"
MAX_EVENTS = 1000
_SYMS = {"question": ("?", "?", "answer?"), "plan": ("▤", "=", "approve?"),
         "running": ("⠋", "*", "running"), "queued": ("◌", ".", "queued"),
         "waiting": ("◔", "~", "waiting"), "done": ("✓", "+", "done"),
         "failed": ("✗", "x", "failed"), "cancelled": ("⊘", "/", "cancelled")}


# mode -> (box title, placeholder)
MODES = {"nudge": ("nudge", "type a nudge and press ⏎"), "answer": ("answer", "type your answer and press ⏎"),
         "approve": ("approve?", "/approve or type a change"), "ended": ("run ended", "")}


class Detail:
    def __init__(self, provider, run: dict):
        self.p = provider
        self.run = dict(run)
        self.ref = run["ref"]
        self.state = cloud_watch.WatchState()
        self._events: list[dict] = []
        self._lock = threading.Lock()
        self._confirming = False

    # -- data ---------------------------------------------------------
    def start(self) -> None:
        """Load history, mark it as history, then take the wait from the server."""
        try:
            self._load_history(self.p.events(self.ref))
        except cloud_client.CloudError:
            pass
        try:
            task = self.p.task(self.ref)
            self.state.seed(task)
            self._take_wait(task)
        except cloud_client.CloudError:
            self.state.history_until = 0

    def _load_history(self, evs) -> None:
        try:
            evs = [e for e in evs if isinstance(e, dict)]
        except TypeError:  # not iterable
            evs = []
        ids = [e["id"] for e in evs if isinstance(e.get("id"), int)]
        self.state.history_until = max(ids, default=0)
        with self._lock:
            self._events = evs[-MAX_EVENTS:]

    def _take_wait(self, task) -> None:
        if not isinstance(task, dict):
            return
        for k in ("status", "waiting_on"):
            if k in task:
                self.run[k] = task[k]

    def on_event(self, ev: dict) -> None:
        if not isinstance(ev, dict):
            return
        with self._lock:
            self._events.append(ev)
            del self._events[:-MAX_EVENTS]
        d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if ev.get("kind") == "status" and d.get("to"):
            self.run["status"] = d["to"]
            if d["to"] != "waiting":
                self.run["waiting_on"] = None
        notes: list[str] = []
        for action, text in self.state.observe(ev):
            try:
                if action == "refresh":
                    self.state.seed(self.p.task(self.ref))
                elif action == "respond":
                    self.p.respond(self.ref, text)
                else:
                    self.p.nudge(self.ref, text)
            except cloud_client.CloudError as e:
                notes.append(self._err(e))
        for n in notes:
            self._note(n)

    def _note(self, text: str) -> None:
        with self._lock:
            self._events.append({"kind": "_note", "data": {"text": text}})

    def ended(self) -> bool:
        return self.run.get("status") in cloud_watch.TERMINAL

    def feed_lines(self, color: bool = False) -> list:
        with self._lock:
            evs = list(self._events)
        out: list[str] = []
        for ev in evs:
            if ev.get("kind") == "_note":
                out.append(ev["data"]["text"])
                continue
            s = cloud_watch.render(ev, color=color)
            if s:
                out.extend(s.split("\n"))
        return out

    # -- input --------------------------------------------------------
    def _wait(self) -> str | None:
        on = self.state.get()
        if on is None and self.run.get("status") == "waiting":
            on = self.run.get("waiting_on")
        return on

    def mode(self) -> str:
        """nudge, answer, approve or ended: what the input box is for."""
        if self.ended():
            return "ended"
        return {"question": "answer", "plan": "approve"}.get(self._wait(), "nudge")

    def prompt(self) -> str:
        if self.ended():
            return "run ended"
        on = self._wait()
        return {"question": "answer› ", "plan": "approve?› "}.get(on, "nudge› ")

    @staticmethod
    def _err(e) -> str:
        if getattr(e, "status", None) == 401:
            return LOGIN_EXPIRED
        return f"✗ {clean(e)}"

    def _send(self, line: str):
        said: list[str] = []
        try:
            res = cloud_watch.handle_input(self.p, self.ref, line, self.state, say=said.append)
        except cloud_client.CloudError as e:
            return None, self._err(e)
        return res, " ".join(said)

    def submit(self, line: str) -> str:
        if self.ended():
            return "run ended"
        text = line.strip()
        if not text:
            return ""
        if text == "/cancel":
            self._confirming = True
            return (f"⊘ cancel {clean(self.run.get('name', self.ref))}? "
                    "this stops the run for everyone · y cancel · N keep")
        res, said = self._send(text)
        if res is None:
            return said
        if res in ("respond", "approve"):
            self.run["status"], self.run["waiting_on"] = "queued", None
        if res == "approve":
            return "→ approved"
        if res == "respond":
            return "→ answered"
        if res == "nudge":
            return "→ sent"
        if res == "hold":
            return said or "· answer held until the run waits for it"
        return f"✗ {said}" if said else "✗ not sent"

    def confirm(self, key: str) -> str:
        if not self._confirming:
            return ""
        self._confirming = False
        if key not in ("y", "Y"):
            return "kept running"
        res, said = self._send("/cancel")
        if res == "cancel":
            return "⊘ cancel sent"
        return said or "✗ cancel not sent"

    # -- header -------------------------------------------------------
    def header(self, pos: int, total: int, opts: dict) -> str:
        opts = opts or {}
        status = self.run.get("status", "")
        on = self._wait() if status == "waiting" else None
        key = on if on in ("question", "plan") else (status if status in _SYMS else "waiting")
        uni, asc, word = _SYMS[key]
        sym = asc if opts.get("ascii") else uni
        arrow = "<-" if opts.get("ascii") else "←"
        badge = sym if opts.get("compact") else f"{sym} {word}"
        st = f"{status} ({on})" if on else status
        who = self.run.get("started_by") or self.run.get("owner_handle") or ""
        name = clean(self.run.get("name", self.ref))
        parts = [name, st] + ([clean(who)] if who else [])
        tag = f"   {'=' if opts.get('ascii') else '▤'} p plan" if runs_render.has_plan(self.run) else ""
        rest = f"{' · '.join(parts)}{tag}   [{pos}/{total}]"
        if not opts.get("color"):
            return f"{arrow} {badge} {rest}"
        code = runs_render._COLOR.get({"plan": "approve", "question": "answer"}.get(key, key))
        b, off = "\x1b[1m", "\x1b[0m"
        return f"{b}{arrow} {off}\x1b[{code}m{badge}{off} {b}{rest}{off}"
