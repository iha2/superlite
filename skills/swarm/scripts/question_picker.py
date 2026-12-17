"""Question picker for the runs pane: pick from a cloud run's structured questions instead of typing the answer.

Pure state. key(k) returns None, ("send", text) or ("cancel",); rows(w, opts) gives the box rows and the cursor.
A tab row on top names each question (ticked once answered) and a last Submit tab; i == len(qs) is Submit.
Stages: pick (choose an option), other (type a free-text answer), submit (check, add a note, send).
Keys: ←/→ and Tab/Shift-Tab move between tabs at any time, answers kept; ↑/↓ move; space ticks (multi); enter picks
(or moves on, multi) and goes to the next open question or Submit; enter on Other… opens the editor, where ←/→ edit
the text unless it is empty and ↑ goes back to the options; enter on Submit sends once every question has an answer;
esc cancels to the plain box from any stage. Backspace only edits text.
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
MOVES = {"left": -1, "shift-tab": -1, "right": 1, "tab": 1}


class Picker:
    def __init__(self, questions):
        self.qs = list(questions)
        self.picks = [set() for _ in self.qs]  # chosen option indices per question
        self.other = ["" for _ in self.qs]  # typed Other answers per question
        self.curs = [q["recommended"] or 0 for q in self.qs]  # the cursor row per question, kept across visits
        self.editor = line_editor.LineEditor()
        self.note = line_editor.LineEditor()
        self.focus = 0  # the row rows() last put the cursor or the highlight on
        self.hint = ""  # why Submit did not send
        self.i, self.stage = 0, "pick"

    # -- state ----------------------------------------------------------
    @property
    def q(self):
        return self.qs[self.i]

    @property
    def cur(self):
        return self.curs[self.i]

    @cur.setter
    def cur(self, v):
        self.curs[self.i] = v

    def answered(self, i):
        return bool(self.picks[i] or self.other[i])

    def _keep_other(self):
        """Leaving the Other editor keeps what was typed (an emptied editor clears the Other answer)."""
        if self.stage == "other":
            text = self.editor.buf.strip()
            self.other[self.i] = text
            if text:
                self.picks[self.i] = set()

    def _goto(self, i):
        self._keep_other()
        self.i = max(0, min(i, len(self.qs)))
        self.stage = "submit" if self.i == len(self.qs) else "pick"
        self.hint = ""

    def _next_open(self):
        n = len(self.qs)
        later = [j for j in [*range(self.i + 1, n), *range(self.i)] if not self.answered(j)]
        self._goto(later[0] if later else n)

    def answers(self):
        return [[o] if o else [q["options"][j]["label"] for j in sorted(p)]
                for q, p, o in zip(self.qs, self.picks, self.other)]

    def text(self):
        return cloud_watch.answer_text(self.qs, self.answers(), self.note.buf)

    # -- keys -----------------------------------------------------------
    def key(self, k):
        if k == "esc":
            return ("cancel",)
        if k in ("tab", "shift-tab"):
            self._goto(self.i + MOVES[k])
            return None
        return getattr(self, "_k_" + self.stage)(k)

    def _k_pick(self, k):
        n = len(self.q["options"])
        if k in ("left", "right"):
            self._goto(self.i + MOVES[k])
        elif k == "up":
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
            self._next_open()
        return None

    def _k_other(self, k):
        if k == "enter":
            if self.editor.buf.strip():
                self._keep_other()
                self._next_open()
        elif k == "up":
            self._keep_other()
            self.stage = "pick"
        elif k in ("left", "right") and not self.editor.buf:
            self._goto(self.i + MOVES[k])
        else:
            _edit(self.editor, k)
        return None

    def _k_submit(self, k):
        if k == "enter":
            missing = [q["header"] or str(j + 1) for j, q in enumerate(self.qs) if not self.answered(j)]
            if not missing:
                return ("send", self.text())
            self.hint = f"answer {', '.join(missing)} first"
        elif k in ("left", "right") and not self.note.buf:
            self._goto(self.i + MOVES[k])
        else:
            _edit(self.note, k)
        return None

    # -- screen ---------------------------------------------------------
    def title(self):
        return "answer · submit" if self.stage == "submit" else f"answer · {self.i + 1}/{len(self.qs)}"

    def hints(self):
        if self.stage == "submit":
            return [("⏎", "send"), ("←/tab", "change"), ("type", "note"), ("esc", "cancel"), ("PgUp/Dn", "scroll")]
        if self.stage == "other":
            return [("⏎", "done"), ("↑", "options"), ("tab", "question"), ("esc", "type instead"),
                    ("PgUp/Dn", "scroll")]
        multi = self.q["multi"]
        return [("←→/tab", "question"), ("↑↓", "move"), *([("space", "toggle")] if multi else []),
                ("⏎", "next" if multi else "pick"), ("esc", "type instead"), ("PgUp/Dn", "scroll")]

    def tab_row(self, w, opts):
        """One row: `← ☐ Scope  ☒ Charts  ✔ Submit →`, the current tab inverse (bracketed without colour); numbers
        stand in for the headers when the names do not fit."""
        opts = opts or {}
        a = runs_render._ascii if opts.get("ascii") else (lambda s: s)
        for short in (False, True):
            segs = []
            for j in range(len(self.qs) + 1):
                if j == len(self.qs):
                    label = "✔" if short else "✔ Submit"
                else:
                    name = str(j + 1) if short else (self.qs[j]["header"] or f"Q{j + 1}")
                    label = ("☒ " if self.answered(j) else "☐ ") + name
                label = a(label)
                if j != self.i:
                    segs.append(f" {label} ")
                elif opts.get("color"):
                    segs.append(runs_render._paint(f" {label} ", "1;7", opts))
                else:
                    segs.append(f"[{label}]")
            row = a("← ") + " ".join(segs) + a(" →")
            if runs_render.width(row) <= w:
                return row
        return runs_render.fit(row, w)

    def rows(self, w, opts):
        """Box rows (text, sgr code) at most w cells wide, and the cursor (row, col) or None. Sets focus."""
        w = max(w, 1)
        a = runs_render._ascii if (opts or {}).get("ascii") else (lambda s: s)
        out = [(self.tab_row(w, opts), "")]

        def add(text, code="", indent=""):
            out.extend((r, code) for r in runs_render.wrap(a(text), w, indent))

        if self.stage == "submit":
            add("send these answers?", "1")
            for j, (q, vals) in enumerate(zip(self.qs, self.answers()), 1):
                head = f"{q['header']}: " if q["header"] else ""
                add(f"{j}. {head}{', '.join(vals) or '(unanswered)'}", "" if vals else "33", "   ")
            if self.hint:
                add(self.hint, "1;33")
            return self._editor_rows(out, self.note, "type a note (optional) · ⏎ send", w, a)
        q = self.q
        if q["question"]:
            add(q["question"], "1")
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
