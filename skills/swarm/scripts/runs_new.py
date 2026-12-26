"""Runs TUI "new run" form: repo, request, who approves the plan. Pure state; runs_app routes keys and paints it.

Keys: Tab / Shift-Tab switch field, Enter sends, Esc goes back, Ctrl-J (a newline key) breaks a line in the request,
and on the approver field ←/→/space/y/a pick "you" or "the AI".
"""
import inspect
import os
import queue
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402
import factory_api  # noqa: E402
import factory_registry  # noqa: E402
import line_editor  # noqa: E402
import runs_render  # noqa: E402
from terminal_text import clean  # noqa: E402

FIELDS = ("repo", "request", "approver")
EDIT_KEYS = {"left": b"\x1b[D", "right": b"\x1b[C", "backspace": b"\x7f", "home": b"\x1b[H", "end": b"\x1b[F"}
LABEL = "repo: "
HINTS = [("⏎", "send"), ("^J", "newline"), ("Tab", "next field"), ("esc", "back")]
SENDING = "sending…"
PENDING_S = 60.0  # how long a sent run waits for its canonical row
SEND_ERRORS = (*cloud_client.PROVIDER_ERRORS, factory_api.FactoryError, *factory_registry.PLUGIN_ERRORS)


class Form:
    def __init__(self, repo: str = "", approver: str = "ai"):
        self.repo = line_editor.LineEditor()
        self.repo.buf = repo or ""
        self.repo.cur = len(self.repo.buf)
        self.request = line_editor.LineEditor()
        self.approver = approver if approver in ("human", "ai") else "ai"
        self.focus = "request" if self.repo.buf else "repo"
        self.error = ""

    # -- values -------------------------------------------------------
    def values(self) -> tuple:
        return self.repo.buf.strip(), self.request.buf.strip(), self.approver

    def problem(self) -> str:
        """Why the form cannot be sent yet, or an empty string."""
        repo, request, _ = self.values()
        if not repo:
            return "repo is missing: type owner/name"
        if any(c.isspace() for c in repo):
            return "repo must be one word like owner/name"
        if not request:
            return "the request is empty: say what you want done"
        return ""

    # -- keys ---------------------------------------------------------
    def key(self, k: str):
        """Return "submit", "cancel" or None."""
        if k == "esc":
            return "cancel"
        if k == "enter":
            return "submit"
        self.error = ""
        if k in ("tab", "shift-tab"):
            i = FIELDS.index(self.focus) + (1 if k == "tab" else -1)
            self.focus = FIELDS[i % len(FIELDS)]
        elif self.focus == "approver":
            if k in ("left", "right", " ", "up", "down"):
                self.approver = "ai" if self.approver == "human" else "human"
            elif k in ("y", "Y", "h", "H"):
                self.approver = "human"
            elif k in ("a", "A"):
                self.approver = "ai"
        elif self.focus == "repo":
            self._edit(self.repo, k)
        else:
            self._edit_request(k)
        return None

    @staticmethod
    def _edit(ed, k):
        if k in EDIT_KEYS:
            ed.feed(EDIT_KEYS[k])
        elif len(k) == 1 and k.isprintable():
            ed.feed(k.encode())

    def _edit_request(self, k):
        ed = self.request
        if k == "newline":
            ed.buf, ed.cur = ed.buf[:ed.cur] + "\n" + ed.buf[ed.cur:], ed.cur + 1
        elif k in ("up", "down"):
            self._move_line(1 if k == "down" else -1)
        elif k in ("home", "end"):
            a = ed.buf.rfind("\n", 0, ed.cur) + 1
            b = ed.buf.find("\n", ed.cur)
            ed.cur = a if k == "home" else (len(ed.buf) if b < 0 else b)
        else:
            self._edit(ed, k)

    def _move_line(self, delta):
        ed = self.request
        starts = [0] + [i + 1 for i, c in enumerate(ed.buf) if c == "\n"]
        row = max(i for i, s in enumerate(starts) if s <= ed.cur)
        col = ed.cur - starts[row]
        to = row + delta
        if not 0 <= to < len(starts):
            return
        end = starts[to + 1] - 1 if to + 1 < len(starts) else len(ed.buf)
        ed.cur = min(starts[to] + col, end)

    # -- screen -------------------------------------------------------
    def screen(self, cols, rows, opts, target="", status=""):
        """(lines, cursor) with the cursor as 1-based (row, col) or None. `status`: a line for sending / an error."""
        opts = opts or {}
        clip = runs_render.clip
        w = max(cols - 4, 1)
        n = max(rows - 7, 1)
        rep_rows, _, rcc = runs_render.edit_rows(self.repo.buf, self.repo.cur, max(cols - len(LABEL) - 1, 1), 1)
        req, cursor_row, cursor_col = self._request_rows(w)
        start = max(cursor_row - n + 1, 0)
        shown = [(t, "") for t in req[start:start + n]]
        shown += [("", "")] * (n - len(shown))
        head = "← ＋ new run" + (f" · {target}" if target else "")
        box = runs_render.input_box(cols, opts, "what do you want done?", shown, "Ctrl-J new line",
                                    border="1;36" if self.focus == "request" else "2")
        who = ("[you]  AI " if self.approver == "human" else " you  [AI]")
        appr = f"plan approved by: {who}  (←/→ pick)"
        if self.focus != "approver":
            appr = runs_render._paint(appr, "2", opts)
        text = status or self.error
        if text:
            tail = runs_render._paint(text, "33" if text == SENDING else "31", opts)
        else:
            tail = runs_render.hints(HINTS, opts)
        lines = [head, "─" * cols, LABEL + rep_rows[0], *box, appr, tail]
        cur = None
        if self.focus == "repo":
            cur = (3, len(LABEL) + rcc + 1)
        elif self.focus == "request":
            cur = (4 + (cursor_row - start) + 1, cursor_col + 3)
        return [clip(x, cols) for x in lines], cur

    def _request_rows(self, w):
        """The request wrapped to w cells -> (rows, cursor row, cursor cell col)."""
        buf, cur = self.request.buf, self.request.cur
        out, crow, ccol, at = [], 0, 0, 0
        for line in buf.split("\n"):
            end = at + len(line)
            here = cur - at if at <= cur <= end else 0
            rws, cr, cc = runs_render.edit_rows(line, here, w, 10 ** 6)
            if at <= cur <= end:
                crow, ccol = len(out) + cr, cc
            out += rws
            at = end + 1
        return out, crow, ccol


class NewRunMixin:
    """The App's new-run state and keys: the form, the send thread and its result queue."""

    def _new_init(self):
        self.origin = lambda root: ""  # the repo to prefill (the runtime sets origin_repo)
        self.orch_default = lambda: "ai"  # who approves by default
        self.superlite_ok = lambda: True  # False: superlite is not enabled for the factory
        self.wake = lambda: None  # called from the send thread so the runtime repaints at once
        self.spawn = lambda fn: threading.Thread(target=fn, daemon=True).start()
        self.form, self._sending, self._sent, self._pending = None, False, queue.Queue(), []

    def _new_screen(self, cols, rows, o):
        return self.form.screen(cols, rows, o, getattr(self.p, "name", ""), SENDING if self._sending else "")[0]

    def _new_cursor(self):
        if self._sending:
            return None
        cols, rows = self.size()
        return self.form.screen(cols, rows, self._opts(self.clock()))[1]

    def _open_new(self):
        if "send" not in getattr(self.p, "caps", ()):
            self._set_toast(f"{getattr(self.p, 'name', 'this factory')} cannot start runs from here")
            return
        if self.form is None:  # a form left by Esc while sending, or after a failure, is kept
            self.form = Form(self.origin(self.root) or "", self.orch_default())
        self.view = "new"

    def _k_new(self, k, now):
        f = self.form
        if self._sending:  # one send at a time: Enter again does nothing, the form stays as it is
            if k == "esc":
                self.view = "list"
                self._set_toast("still sending in the background")
            return
        res = f.key(k)
        if res == "cancel":
            self.form, self.view = None, "list"
        elif res == "submit":
            self._submit_new()

    def _submit_new(self):
        f = self.form
        why = f.problem()
        if why:
            f.error = "✗ " + why
            return
        name = getattr(self.p, "name", "")
        if not self.superlite_ok():
            f.error = f"✗ superlite is off for {name}: run /superlite:factory use {name} --superlite"
            return
        repo, request, orch = f.values()
        self._sending = True
        try:
            self.spawn(lambda: self._send_job(repo, request, orch))
        except RuntimeError as e:  # no thread to send on: the form stays usable
            self._sending = False
            f.error = f"✗ could not start the send ({e.__class__.__name__})"

    def _send_job(self, repo, request, orch):
        """The send thread: never touches the app, only posts its result to the queue."""
        notes, res = [], ("err", "the send failed unexpectedly")  # an exception outside SEND_ERRORS still posts this
        try:
            p = self.p
            text = factory_api.superlite_prompt(request, orch)
            extra = {"orchestrator": orch} if getattr(p, "name", "") == "superlite-cloud" and orch == "human" else {}
            try:
                takes_notice = "notice" in inspect.signature(p.send).parameters
            except (TypeError, ValueError):
                takes_notice = False
            if takes_notice:
                extra["notice"] = notes.append  # stderr would tear the screen
            run = p.send(text, repo=repo, superlite=True, **extra)
            try:
                runs = list(p.visible_runs())
            except SEND_ERRORS:  # the run was sent; the list catches up on its own
                runs = []
            res = ("ok", run if isinstance(run, dict) else {}, runs, notes)
        except SEND_ERRORS as e:  # a failure is shown and the form is kept
            # only our own errors carry scrubbed text: a plugin's message may hold a token
            known = type(e) is cloud_client.CloudError  # FactoryError is the plugins' type: its text may hold a token
            res = ("err", (str(e) if known else "") or f"send failed ({e.__class__.__name__})")
        finally:  # the form must never stay on "sending…"
            self._sent.put(res)
            self.wake()

    def poll_send(self):
        """Apply a finished send (called from the runtime tick and every key, under its lock)."""
        try:
            res = self._sent.get_nowait()
        except queue.Empty:
            return
        self._sending = False
        f = self.form
        if res[0] == "err":
            if f is not None:
                f.error = "✗ " + clean(res[1])
            if self.view != "new":  # the form is not on screen: say so where the user is
                self._set_toast("✗ send failed: " + res[1] + " · n reopens the form")
            return
        _, run, runs, notes = res
        self.form = None
        name = run.get("name") or run.get("id") or ""
        # only rows the list lacks: the stream keeps the others current, an older snapshot must not overwrite them
        self.apply_runs([r for r in runs if r.get("ref") and r["ref"] not in self.model._runs])
        if name:  # selected as soon as its canonical row is in the list (maybe already), within PENDING_S
            self._pending = [*self._pending, (run, self.clock() + PENDING_S, self.model._sel)][-5:]  # _sel: the pin
        self._select_pending(first=True)
        if self.view == "new":
            self.view = "list"
        self._set_toast("✔ sent " + (name or "run") + (" · " + clean(notes[0]) if notes else ""))

    @staticmethod
    def _find_sent(run, name, runs):
        """The snapshot ref of the run just sent: by id or owner/name; a bare name only when it is unique."""
        want = {run.get("id"), f"{run['owner']}/{name}" if run.get("owner") else None} - {None}
        hit = [r["ref"] for r in runs if r.get("ref") in want or r.get("id") in want]
        if not hit and not run.get("owner"):
            hit = [r["ref"] for r in runs if r.get("ref") and r["ref"].split("/")[-1] == name]
        return hit[0] if len(hit) == 1 else None

    def _select_pending(self, first=False):
        """Select each sent run whose canonical row has reached the list; the others wait for it, for PENDING_S.

        A late match selects only when the user has not moved since the send; otherwise it just says so."""
        m, keep, now, picked = self.model, [], self.clock(), False
        for run, until, sel_at in reversed(self._pending):  # the newest send wins
            ref = self._find_sent(run, run.get("name") or run.get("id") or "", list(m._runs.values()))
            if ref is None:
                if now < until and not picked:  # a newer send already took the selection: older claims end
                    keep.append((run, until, sel_at))
                continue
            if picked:
                continue
            if first or m._sel == sel_at:  # the user has not moved since the send
                picked = True
                m.filters.update(live=False, needs_you=False, status="all")  # the new run must show
                m._sel = ref
            else:
                self._set_toast("✔ " + clean(run.get("name") or "the sent run") + " is in the list")
        # an automatic selection is not the user moving: the runs still waiting follow the new pin
        self._pending = [(r, u, m._sel if picked else sel) for r, u, sel in keep[::-1]]
