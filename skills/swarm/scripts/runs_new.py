"""Runs TUI "new run" form: repo, request, who approves the plan. Pure state; runs_app routes keys and paints it.

Keys: Tab / Shift-Tab switch field, Enter sends, Esc goes back, Ctrl-J (a newline key) breaks a line in the request,
and on the approver field ←/→/space/y/a pick "you" or "the AI".
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import line_editor  # noqa: E402
import runs_render  # noqa: E402

FIELDS = ("repo", "request", "approver")
EDIT_KEYS = {"left": b"\x1b[D", "right": b"\x1b[C", "backspace": b"\x7f", "home": b"\x1b[H", "end": b"\x1b[F"}
LABEL = "repo: "
HINTS = [("⏎", "send"), ("^J", "newline"), ("Tab", "next field"), ("esc", "back")]
SENDING = "sending…"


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
