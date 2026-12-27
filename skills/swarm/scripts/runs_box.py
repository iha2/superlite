"""Runs TUI detail-frame pieces split out of runs_app: the scroll rule, the input box with its keys, and
the question picker box."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import line_editor  # noqa: E402
import run_detail  # noqa: E402
import runs_render  # noqa: E402

PICKER_FOOT = "esc  type instead"
BOX_FOOT = "i type · ← back"
TYPING_FOOT = "⏎ send · /approve · /cancel · esc leave"
EDIT_KEYS = {"left": b"\x1b[D", "right": b"\x1b[C", "backspace": b"\x7f"}


class BoxMixin:
    def _type(self, k):
        """A key for the focused input box."""
        if k == "esc":
            self.typing = False
        elif k == "enter":
            line, self.editor, self.typing = self.editor.buf, line_editor.LineEditor(), False
            if not line.strip():
                return
            qs = self._open_questions()
            said = self._submit(line)
            if qs and not self._confirm and not said.startswith(("✗", "⚿")):
                self._dismissed = qs  # answered by hand: no picker for what is left of this wait
        elif k in EDIT_KEYS:
            self.editor.feed(EDIT_KEYS[k])
        elif len(k) == 1 and k.isprintable():
            self.editor.feed(k.encode())

    def paste(self):
        """A paste starts: in the run view its text belongs in the box, never to the shortcuts."""
        if self.view == "detail" and not self._confirm:
            self._sync_picker()
            pk = self.picker
            self.typing = self.typing or pk is None
            if pk is not None and pk.stage == "pick":  # choosing an option: the text is this question's Other answer
                pk.cur = len(pk.q["options"])
                pk.key("enter")

    def _feed_rule(self, cols, feed, o):
        """The rule under the header; while scrolled up it says how many lines arrived and how to follow again."""
        if self._feed_top is None:
            return "─" * cols
        new = self._new_rows(feed)
        tag = f"↓ {new} new · End to follow" if new else "↑ scrolled · End to follow"
        if o.get("ascii"):
            tag = runs_render._ascii(tag)
        tag = runs_render._paint(tag, "1;33", o)
        return runs_render.clip("─ " + tag + " " + "─" * cols, cols)

    def _picker_box(self, cols, w, now, o):
        """The picker in the box, its rows windowed around the focus so the frame keeps a feed row."""
        pk = self.picker
        rows, cur = pk.rows(w, o)
        cap = max(self.size()[1] - 6, 1)
        start = 0
        if len(rows) > cap:
            start = min(max(pk.focus - cap // 2, 0), len(rows) - cap)
            rows = rows[start:start + cap]
        if cur is not None:
            cur = (cur[0] - start, cur[1]) if 0 <= cur[0] - start < len(rows) else None
        text, until = self._flash
        if text and now < until:
            foot, code = text, ("31" if text[0] in "✗⚿" else "32")
        else:
            foot, code = PICKER_FOOT, "2"
        return runs_render.input_box(cols, o, pk.title(), rows, foot, tone="1;33", foot_code=code), cur

    def _input_box(self, d, cols, now, o):
        """The bordered input box rows and the cursor (row in box, cell col), None when there is none."""
        mode = d.mode()
        title, hold, idle = run_detail.MODES[mode]
        w, cur = max(cols - 4, 1), None
        if self.picker is not None and not self._confirm:
            return self._picker_box(cols, w, now, o)
        live = mode != "ended" and (self.typing or self._confirm)  # lit and with a cursor only while it takes keys
        border, tone = "1;36" if live else "2", "1;33" if mode in ("answer", "approve") else ""
        if self.typing:
            title += " · typing"
        if self._confirm:
            rows = [(t, "33") for t in runs_render.edit_rows(self._ask, 0, w)[0]]
        elif self.editor.buf and mode != "ended":  # ended (cancelled) shows its hint, no cursor
            r, cr, cc = runs_render.edit_rows(self.editor.buf, self.editor.cur, w)
            rows, cur = [(t, "") for t in r], ((cr, cc) if self.typing else None)
        else:
            rows, cur = [(hold if self.typing else idle, "2")], ((0, 0) if live else None)
        text, until = self._flash
        if not (text and now < until):
            text, until = self._toast
            tint = "32"
        else:
            tint = "31" if text[0] in "✗⚿" else "32"
        if text and now < until:
            code = tint
        else:
            feet = ({"reopen": "⏎ send · esc leave", "ended": "esc leave"}.get(mode, TYPING_FOOT) if self.typing
                    else {"ended": "← back"}.get(mode, BOX_FOOT))
            text, code = feet, "2"
        return runs_render.input_box(cols, o, title, rows, text, border=border, tone=tone, foot_code=code), cur
