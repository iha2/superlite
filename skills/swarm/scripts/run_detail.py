"""Run detail: one run's feed, prompt and input, routed through the real cloud_watch."""
import json
import sys
import threading
import time
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import agents_strip  # noqa: E402
import cloud_client  # noqa: E402
import cloud_watch  # noqa: E402
import feed_layout  # noqa: E402
import reply_echo  # noqa: E402
import runs_model  # noqa: E402
import runs_render  # noqa: E402
from terminal_text import clean  # noqa: E402

LOGIN_EXPIRED = "⚿ login expired · run /superlite:factory login"
MAX_EVENTS = 1000
HISTORY_WAIT_S = 0.2  # how long start() waits for the history worker before returning to the input loop
_SYMS = {"question": ("?", "?", "answer?"), "plan": ("▤", "=", "approve?"),
         "running": ("⠋", "*", "running"), "queued": ("◌", ".", "queued"),
         "waiting": ("◔", "~", "waiting"), "done": ("✓", "+", "done"),
         "failed": ("✗", "x", "failed"), "cancelled": ("⊘", "/", "cancelled")}


# mode -> (box title, placeholder while the box has the focus, and while it has not)
MODES = {"nudge": ("nudge", "type a nudge and press ⏎", "press i to type a nudge"),
         "answer": ("answer", "type your answer and press ⏎", "press i to type your answer"),
         "approve": ("approve?", "/approve or type a change", "press i, then /approve or type a change"),
         "reopen": ("reopen", "type an instruction to reopen this run ⏎", "press i to reopen this run"),
         "ended": ("run ended", *["cancelled runs are final · start a new run"] * 2)}
REOPENABLE = ("done", "failed")  # a message reopens these; a cancelled run is final
OLD_CLOUD = "✗ this cloud can't reopen runs yet"


class Detail:
    def __init__(self, provider, run: dict):
        self.p = provider
        self.run = dict(run)
        self.run["status"] = runs_model.canon_status(self.run.get("status"))
        self.ref = run["ref"]
        self.state = cloud_watch.WatchState()
        self._events: list[dict] = []
        self._lock = threading.Lock()
        self._order = threading.RLock()  # accepting a live event and applying it are one step across the two streams
        self._confirming = False
        self._stop = threading.Event()
        self._done = threading.Event()
        self._follow_owed = False  # a reopen came while a replay still ran: follow once it ends
        self._cursor = 0  # newest id read from the run's own stream: a follow resumes here, not at a workspace copy
        self._boundary: int | None = None  # newest event id before the task snapshot: later ids are live
        self._ids: set[int] = set()  # event ids on the feed, so the two streams never show one twice
        self._applied = 0  # newest live event id applied: an id at or below it is a copy or arrived late
        self._rev = 0  # bumped under _lock by every change to _events: feed() and agents() cache on it
        self._feed_cache = self._agents_cache = (None, None)  # (key, value), swapped whole: two threads draw
        self.dropped = 0  # events evicted from the front (one feed item each), so a scrolled view keeps its place
        self.verbose = False  # one line per tool call instead of one summary line per run of them
        self._failed_task = None  # the task row of a run that was already failed when opened
        self._answer = None  # (verb, text) the user just sent from here, shown on the next turn rule
        self._echoes = reply_echo.Echoes()  # a question or result repeating the shown reply renders short

    # -- data ---------------------------------------------------------
    def start(self) -> None:
        """Fix the history boundary, take the wait from the server, then load history in a worker so a live stream
        never blocks the caller. The order matters: an event after the boundary is live and updates the state itself."""
        self._boundary = self._last_id()
        try:
            task = self.p.task(self.ref)
            self.state.seed(task)
            self._take_wait(task)
            self._failed_task = task if self.run.get("status") == "failed" else None
        except cloud_client.CloudError:
            self._failed_task = None
            self._boundary = None  # no snapshot to stand in for history: let the replay set the wait
        self.state.history_until = self._boundary or 0
        self._stop.clear()
        self._done.clear()
        threading.Thread(target=self._history_worker, daemon=True).start()
        self._done.wait(HISTORY_WAIT_S)

    def close(self) -> None:
        """Cancel the history worker; it ends at the next event or when the stream ends."""
        self._stop.set()

    def _last_id(self) -> int | None:
        last = getattr(self.p, "last_event_id", None)
        try:
            n = int(last() or 0) if last is not None else 0
        except cloud_client.PROVIDER_ERRORS:
            n = 0
        return n if n > 0 else None

    def _history_worker(self) -> None:
        try:
            self._load_history(self.p.events(self.ref))
            if self._failed_task is not None and not self._stop.is_set():
                self._why_failed(self._failed_task)  # under the history, where the run ended
        except cloud_client.PROVIDER_ERRORS:
            pass
        finally:
            self._replay_ended()

    def _replay_ended(self) -> None:
        """A replay finished: follow the run now if a reopen arrived while it ran and the run is still live."""
        with self._lock:
            owed, self._follow_owed = self._follow_owed, False
            self._done.set()
        if owed and self.run.get("status") not in cloud_watch.TERMINAL:
            self._follow()

    def _follow(self) -> None:
        """Follow the run's own stream again after a reopen: it closed when the run ended, and the workspace stream
        carries only statuses, so without it the agent's replies never reach the feed. One follower at a time."""
        with self._lock:
            if self._stop.is_set():
                return
            if not self._done.is_set():
                self._follow_owed = True  # the running replay may end before the reopen's events
                return
            self._done.clear()
            after = self._cursor  # copies of what the workspace already delivered are dropped by id
        threading.Thread(target=self._follow_worker, args=(after,), daemon=True).start()

    def _follow_worker(self, after: int) -> None:
        try:
            self._load_history(self.p.events(self.ref, after=after))
        except cloud_client.PROVIDER_ERRORS:  # includes TypeError: a provider whose events() takes no after
            pass
        finally:
            self._replay_ended()

    def _load_history(self, evs) -> None:
        """Add the history of `evs` (ids up to the boundary), then the live events through on_event.

        Live events always go through on_event: the workspace stream carries only status events, so a resumed run's
        text, question and result reach the feed only from here (on_event drops the status copies it already has).
        With no boundary every event is live: the replay sets the wait, or, beside a workspace stream, it is only
        shown. Stops when cancelled."""
        try:
            it = iter(evs)
        except TypeError:  # not iterable
            return
        ws = getattr(self.p, "workspace_events", None) is not None
        for e in it:
            if self._stop.is_set():
                return
            if not isinstance(e, dict):
                continue
            eid = e.get("id")
            if isinstance(eid, int):
                self._cursor = max(self._cursor, eid)
            history = self._boundary is not None and isinstance(eid, int) and eid <= self._boundary
            if history or (ws and self._boundary is None):
                self._add(e)
            else:
                self.on_event(e)

    def _add(self, e: dict) -> bool:
        """Put `e` on the feed unless an event with its id is already there; True when added."""
        eid = e.get("id")
        with self._lock:
            if isinstance(eid, int):
                if eid in self._ids:
                    return False
                self._ids.add(eid)
            if e.get("at") is None:
                e = {**e, "_seen": time.time()}  # the live stream carries no time: the turn rule shows when it came
            self._events.append(reply_echo.restore(self._events, self._echoes.mark(e)))
            self._rev += 1
            if len(self._events) > MAX_EVENTS:
                for old in self._events[:-MAX_EVENTS]:
                    self._ids.discard(old.get("id"))
                self.dropped += len(self._events) - MAX_EVENTS
                del self._events[:-MAX_EVENTS]
        return True

    def _take_wait(self, task) -> None:
        if not isinstance(task, dict):
            return
        for k in ("status", "waiting_on"):
            if k in task:
                self.run[k] = runs_model.canon_status(task[k]) if k == "status" else task[k]

    def on_event(self, ev: dict) -> None:
        if not isinstance(ev, dict):
            return
        d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if ev.get("kind") == "status" and d.get("to"):
            ev = {**ev, "data": {**d, "to": runs_model.canon_status(d["to"])}}
            d = ev["data"]
        eid = ev.get("id")
        follow = failed = False
        with self._order:  # the two streams call this from two threads: an older event never lands after a newer one
            with self._lock:
                stale = isinstance(eid, int) and eid <= self._applied
                if isinstance(eid, int) and not stale:
                    self._applied = eid
                if self._answer and not stale and d.get("to") in ("queued", "running") and ev.get("kind") == "status":
                    ev, self._answer = {**ev, "answer": self._answer}, None  # only a fresh status opens the labelled turn
            self._add(ev)
            if stale:
                return  # the other stream's copy, or a question its waiting status beat: shown once, never re-applied
            if ev.get("kind") == "status" and d.get("to"):
                # reopened (here or elsewhere): its replies come on the run's own stream
                follow = d["to"] not in cloud_watch.TERMINAL and self.run.get("status") in cloud_watch.TERMINAL
                self.run["status"] = d["to"]
                if d["to"] != "waiting":
                    self.run["waiting_on"] = None
                failed = d["to"] == "failed"
            actions = self.state.observe(ev)
        if follow:
            self._follow()  # after the status is published, so the follower's own events see it
        if failed:  # fetched off the UI lock the caller holds
            threading.Thread(target=self._why_failed, daemon=True).start()
        self._act(actions)  # provider calls stay outside the critical section

    def _why_failed(self, task=None) -> None:
        """Put the run's error on the feed: a failed status event carries no reason, the task row does."""
        if task is None:
            try:
                task = self.p.task(self.ref)
            except cloud_client.PROVIDER_ERRORS:
                return
        why = task.get("error") if isinstance(task, dict) else None
        try:  # a sandbox error arrives as a JSON log line: its msg is the reason
            why = json.loads(why).get("msg") or why
        except (TypeError, ValueError, AttributeError):
            pass
        if why:
            self._note(f"✗ {' '.join(clean(str(why)).split())}")

    def _act(self, actions) -> None:
        """Carry out observe()'s actions with the watch dispatcher: a failed answer keeps the wait for a retry,
        and one the server no longer waits for (409) is sent as a nudge."""
        notes: list[str] = []
        for action, text in actions:
            try:
                cloud_watch._do(self.p, self.ref, action, text, self.state, say=self._say(notes, "✗ "))
            except cloud_client.CloudError as e:
                notes.append(self._err(e))
        for n in notes:
            self._note(n)

    def sync(self, run) -> None:
        """Take status and waiting_on from a polled or reloaded run row and settle the wait state to match."""
        if not isinstance(run, dict):
            return
        actions = []
        with self._order:  # a poll applies under the same order as the streams' events
            ended = self.run.get("status") in cloud_watch.TERMINAL
            self._take_wait(run)
            follow = ended and self.run.get("status") not in cloud_watch.TERMINAL
            if self.run.get("status") == "waiting":
                if run.get("waiting_on") in ("question", "plan"):
                    self.state.seed(run)
                    actions = self.state.observe({"kind": "status", "data": {"to": "waiting"}})
            elif self.state.confirmed:  # the server moved on from a wait it had confirmed
                actions = self.state.observe({"kind": "status", "data": {"to": self.run.get("status")}})
        if follow:
            self._follow()  # reopened while this pane missed the queued event (a reload or a poll)
        self._act(actions)

    def _note(self, text: str) -> None:
        with self._lock:
            self._events.append({"kind": "_note", "data": {"text": text}})
            self._rev += 1

    def ended(self) -> bool:
        return self.run.get("status") in cloud_watch.TERMINAL

    def events(self) -> list:
        """A copy of the run's events on the feed, oldest first."""
        with self._lock:
            return list(self._events)

    def feed(self, color: bool = False) -> tuple:
        """(dropped, items): one feed item per event (feed_layout) and how many were evicted before the first.
        The same list comes back until an event, color or verbose changes, so callers must not edit it."""
        with self._lock:
            key = (self._rev, color, self.verbose)
            was, value = self._feed_cache
            if was == key:
                return value
            evs, dropped = list(self._events), self.dropped
        value = dropped, feed_layout.layout(evs, color, key[2])
        self._feed_cache = (key, value)
        return value

    def agents(self) -> list:
        """The run's subagents and background tasks (agents_strip.agents); none still running once the run ended."""
        with self._lock:
            key = (self._rev, self.ended())
            was, value = self._agents_cache
            if was == key:
                return value
            evs = list(self._events)
        value = agents_strip.agents(evs, key[1])
        self._agents_cache = (key, value)
        return value

    def feed_lines(self, color: bool = False) -> list:
        return self.feed(color)[1]

    # -- input --------------------------------------------------------
    def _wait(self) -> str | None:
        on = self.state.get()
        if on is None and self.run.get("status") == "waiting":
            on = self.run.get("waiting_on")
        return on

    def mode(self) -> str:
        """nudge, answer, approve, reopen (done or failed) or ended (cancelled): what the input box is for."""
        if self.ended():
            return "reopen" if self.run.get("status") in REOPENABLE else "ended"
        return {"question": "answer", "plan": "approve"}.get(self._wait(), "nudge")

    def prompt(self) -> str:
        if self.ended():
            return "reopen› " if self.mode() == "reopen" else "run ended"
        on = self._wait()
        return {"question": "answer› ", "plan": "approve?› "}.get(on, "nudge› ")

    @staticmethod
    def _err(e) -> str:
        if getattr(e, "status", None) == 401:
            return LOGIN_EXPIRED
        return f"✗ {clean(e)}"

    @staticmethod
    def _say(out: list, prefix: str = ""):
        """A say() for cloud_watch that keeps a 401 as the login-expired line.

        cloud_watch reports a failed answer only as text, from inside its except block, so the error is read there."""
        def say(msg: str) -> None:
            e = sys.exc_info()[1]
            out.append(LOGIN_EXPIRED if getattr(e, "status", None) == 401 else prefix + msg)
        return say

    def _send(self, line: str):
        said: list[str] = []
        try:
            res = cloud_watch.handle_input(self.p, self.ref, line, self.state, say=self._say(said))
        except cloud_client.CloudError as e:
            return None, self._err(e)
        return res, " ".join(said)

    def _reopen(self, text: str) -> str:
        """Message a done or failed run: the server reopens it (202 "reopened") and the workspace stream carries its
        events on. An older cloud refuses an ended run with 409 "has ended"; any other refusal is shown as given. A plain
        2xx means the run was live again already, so the line went as a nudge."""
        self._label(("reopened", text))  # before the request: its queued status can arrive before the reply
        seen = self._applied
        try:
            st = self.p.nudge(self.ref, text)
        except cloud_client.CloudError as e:
            self._label(None)
            why = OLD_CLOUD if getattr(e, "status", None) == 409 and "has ended" in str(e) else self._err(e)
            self._note(why)  # the flash fades; the feed keeps why nothing happened
            return why
        self._queued_unless_moved(seen)
        self._follow()
        if st != "reopened":  # 2xx without "reopened": the run was already live again (reopened elsewhere)
            self._label(None)
            return "→ queued · delivers when the agent next reads input"
        return "→ reopened"

    def _queued_unless_moved(self, seen: int) -> None:
        """Show the run queued after a send, unless a newer status already arrived while the request was out."""
        with self._lock:
            if self._applied == seen:
                self.run["status"], self.run["waiting_on"] = "queued", None

    def _label(self, answer) -> None:
        """What the next fresh queued/running status shows on its turn rule; None takes back one not yet shown."""
        with self._lock:
            self._answer = answer

    def submit(self, line: str) -> str:
        text = line.strip()
        if self.ended():
            if self.mode() != "reopen" or text == "/cancel":
                return "run ended"
            return self._reopen(text) if text else ""
        if not text:
            return ""
        if text == "/cancel":
            self._confirming = True
            return (f"⊘ cancel {clean(self.run.get('name', self.ref))}? "
                    "this stops the run for everyone · y cancel · N keep")
        on = self.state.get()
        guess = ("approved", "") if text == "/approve" and on == "plan" else (
            "asked for a change" if on == "plan" else "answered", text)
        self._label(guess if on in cloud_watch.ANSWERED else None)  # set before the request, as in _reopen
        seen = self._applied
        res, said = self._send(text)
        if res not in ("respond", "approve"):
            self._label(None)
        if res is None:
            return said
        if res in ("respond", "approve"):
            self._queued_unless_moved(seen)
        if res == "approve":
            return "→ approved"
        if res == "respond":
            return "→ sent as a change" if on == "plan" else "→ answered"
        if res == "nudge":
            if said:
                return f"→ {said}"  # a 409 says why it went as a nudge
            st = getattr(self.state, "nudge_status", None)
            if st == "delivered":
                return "→ delivered"
            if st == "unsupported":
                return "✗ not delivered: this agent takes no nudges"
            # The server queues it; the worker hands it over when the agent next reads input (the feed then
            # shows it as a nudge event).
            return "→ queued · delivers when the agent next reads input"
        if res == "hold":
            return said or "· answer held until the run waits for it"
        if said == LOGIN_EXPIRED:
            return said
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
