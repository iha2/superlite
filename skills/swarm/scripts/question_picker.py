"""Question picker for the runs pane: pick from a cloud run's structured questions instead of typing the answer.

Pure state. key(k) returns None, ("send", text) or ("cancel",); rows(w, opts) gives the box rows and the cursor.
Stages: pick (choose an option), other (type a free-text answer), summary (check, add a note, send).
Keys: up/down move, space ticks (multi), enter picks or confirms and moves on, enter on Other… opens the editor,
left/backspace goes back a question, esc cancels to the plain box from any stage.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_watch  # noqa: E402
import line_editor  # noqa: E402
import runs_render  # noqa: E402

EDIT_KEYS = {"left": b"\x1b[D", "right": b"\x1b[C", "backspace": b"\x7f"}
OTHER = "Other…"


class Picker:
    def __init__(self, questions):
        self.qs = list(questions)
        self.picks = [set() for _ in self.qs]  # chosen option indices per question
        self.other = ["" for _ in self.qs]  # typed Other answers per question
        self.editor = line_editor.LineEditor()
        self.note = line_editor.LineEditor()
        self.focus = 0  # the row rows() last put the cursor or the highlight on
        self._goto(0)

    # -- state ----------------------------------------------------------
    @property
    def q(self):
        return self.qs[self.i]

    def _goto(self, i):
        """Show question i, the cursor on its earlier answer, else on the recommended option."""
        self.i, self.stage = i, "pick"
        q = self.q
        if self.other[i]:
            self.cur = len(q["options"])
        elif self.picks[i]:
            self.cur = min(self.picks[i])
        else:
            self.cur = q["recommended"] or 0

    def _next(self):
        if self.i + 1 < len(self.qs):
            self._goto(self.i + 1)
        else:
            self.stage = "summary"

    def answers(self):
        return [[o] if o else [q["options"][j]["label"] for j in sorted(p)]
                for q, p, o in zip(self.qs, self.picks, self.other)]

    def text(self):
        return cloud_watch.answer_text(self.qs, self.answers(), self.note.buf)

    # -- keys -----------------------------------------------------------
    def key(self, k):
        if k == "esc":
            return ("cancel",)
        return getattr(self, "_k_" + self.stage)(k)

    def _k_pick(self, k):
        n = len(self.q["options"])
        if k == "up":
            self.cur = max(self.cur - 1, 0)
        elif k == "down":
            self.cur = min(self.cur + 1, n)
        elif k == " " and self.q["multi"] and self.cur < n:
            self.picks[self.i] ^= {self.cur}
            self.other[self.i] = ""
        elif k == "enter":
            if self.cur == n:
                self.stage, self.editor = "other", line_editor.LineEditor()
                self.editor.feed(self.other[self.i].encode())
                return None
            if not (self.q["multi"] and self.picks[self.i]):
                self.picks[self.i] = {self.cur}
            self.other[self.i] = ""
            self._next()
        elif k in ("left", "backspace") and self.i > 0:
            self._goto(self.i - 1)
        return None

    def _k_other(self, k):
        if k == "enter":
            text = self.editor.buf.strip()
            if text:
                self.other[self.i], self.picks[self.i] = text, set()
                self._next()
        elif k in ("left", "backspace") and not self.editor.buf:
            self.stage = "pick"
        else:
            _edit(self.editor, k)
        return None

    def _k_summary(self, k):
        if k == "enter":
            return ("send", self.text())
        if k in ("left", "backspace") and not self.note.buf:
            self._goto(len(self.qs) - 1)
        else:
            _edit(self.note, k)
        return None

    # -- screen ---------------------------------------------------------
    def title(self):
        return "answer · send?" if self.stage == "summary" else f"answer · {self.i + 1}/{len(self.qs)}"

    def hints(self):
        if self.stage == "summary":
            return [("⏎", "send"), ("←", "change"), ("type", "note"), ("esc", "cancel"), ("PgUp/Dn", "scroll")]
        if self.stage == "other":
            return [("⏎", "done"), ("←", "options"), ("esc", "type instead"), ("PgUp/Dn", "scroll")]
        multi = self.q["multi"]
        return [("↑↓", "move"), *([("space", "toggle")] if multi else []), ("⏎", "confirm" if multi else "pick"),
                ("←", "back"), ("esc", "type instead"), ("PgUp/Dn", "scroll")]

    def rows(self, w, opts):
        """Box rows (text, sgr code) at most w cells wide, and the cursor (row, col) or None. Sets focus."""
        w = max(w, 1)
        a = runs_render._ascii if (opts or {}).get("ascii") else (lambda s: s)
        out = []

        def add(text, code="", indent=""):
            out.extend((r, code) for r in runs_render.wrap(a(text), w, indent))

        if self.stage == "summary":
            add("send this answer?", "1")
            for ln in self.text().split("\n\n")[0].split("\n"):
                add(ln, "", "   ")
            return self._editor_rows(out, self.note, "type a note (optional) · ⏎ send", w, a)
        q = self.q
        add(f"{self.i + 1}/{len(self.qs)} · {q['header']}" if q["header"] else f"{self.i + 1}/{len(self.qs)}", "1")
        if q["question"]:
            add(q["question"])
        if self.stage == "other":
            return self._editor_rows(out, self.editor, "type your answer · ⏎ done", w, a)
        for j, o in enumerate(q["options"] + [None]):
            here = j == self.cur
            mark = "▸ " if here else "  "
            if o is None:
                label = f"Other: {self.other[self.i]}" if self.other[self.i] else OTHER
                box = ""
            else:
                label = o["label"] + (" (recommended)" if j == q["recommended"] else "")
                box = ("[x] " if j in self.picks[self.i] else "[ ] ") if q["multi"] else ""
            if here:
                self.focus = len(out)
            add(mark + box + label, "1;36" if here else "", " " * (len(mark) + len(box)))
            if o is not None and o["description"]:
                add(" " * (len(mark) + len(box) + 2) + o["description"], "2", " " * (len(mark) + len(box) + 2))
        return out, None

    def _editor_rows(self, out, ed, hold, w, a):
        top = len(out)
        if ed.buf:
            rows, cr, cc = runs_render.edit_rows(ed.buf, ed.cur, w)
            out.extend((r, "") for r in rows)
        else:
            out.extend((r, "2") for r in runs_render.wrap(a(hold), w))
            cr, cc = 0, 0
        self.focus = top + cr
        return out, (top + cr, cc)


def _edit(ed, k):
    if k in EDIT_KEYS:
        ed.feed(EDIT_KEYS[k])
    elif len(k) == 1 and k.isprintable():
        ed.feed(k.encode())
