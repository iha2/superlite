"""Runs TUI detail-frame pieces split out of runs_app: the scroll rule and the question picker box."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import runs_render  # noqa: E402

PICKER_FOOT = "esc  type instead"


class BoxMixin:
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
