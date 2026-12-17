"""Feed geometry for the runs pane detail view: wrap feed lines to screen rows and keep a scroll anchor.

Pure functions. A feed is (rows, starts, dropped): screen rows, the first row of each feed line, and how many
lines were evicted before the first. Anchors are (absolute feed line, wrapped row in it), so evictions and
resizes keep the view's place.
"""
import bisect
import functools
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import feed_layout  # noqa: E402


@functools.lru_cache(maxsize=8192)
def wrap_line(ln: str, cols: int) -> tuple:
    """One feed line wrapped to cols, cached: a redraw re-wraps only lines it has not seen at this width."""
    if hasattr(ln, "rows"):
        return tuple(ln.rows(cols))  # a markdown message or a laid-out event (feed_layout.Item): rows at this width
    return feed_layout.wrap_plain(ln, cols)


def build(dropped: int, lines: list, cols: int) -> tuple:
    """(rows, starts, dropped) for lines at cols; ⏺ blocks keep their two-space indent."""
    rows: list = []
    starts = []
    for ln in lines:
        starts.append(len(rows))
        rows += wrap_line(ln, cols)
    return rows, starts, dropped


def view(anchor, feed, n) -> tuple:
    """(top row, anchor). Following (anchor None) shows the newest n; an anchor is clamped to what is left.
    Reaching the bottom returns anchor None: follow again."""
    rows, starts, dropped = feed
    bottom = max(len(rows) - n, 0)
    top = None
    if anchor is not None:
        line, sub = anchor
        i = line - dropped
        if i < 0:
            top = 0  # the anchored line was evicted: stay at the oldest one left
        elif i < len(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(rows)
            top = starts[i] + min(sub, max(end - starts[i] - 1, 0))
    if top is None or top >= bottom:
        return bottom, None
    return top, anchor


def anchor_at(top, feed):
    """The anchor for screen row top, or None for an empty feed."""
    rows, starts, dropped = feed
    i = max(bisect.bisect_right(starts, top) - 1, 0)
    return (dropped + i, top - starts[i]) if starts else None


def new_rows(feed, base) -> int:
    """Rows of the lines from absolute line base on, at the feed's width."""
    rows, starts, dropped = feed
    i = max(base - dropped, 0)
    return len(rows) - starts[i] if i < len(starts) else 0


def settle(anchor, feed):
    """The anchor moved back off lines that draw no rows (a tool folded into its run's summary), so a view
    change keeps the anchored line on screen; the row is clamped by view()."""
    if anchor is None:
        return None
    rows, starts, dropped = feed
    i = min(anchor[0] - dropped, len(starts) - 1)
    if i < 0:
        return anchor

    def empty(k):
        return (starts[k + 1] if k + 1 < len(starts) else len(rows)) == starts[k]
    moved = i
    while moved > 0 and empty(moved):
        moved -= 1
    return anchor if moved == i else (dropped + moved, 1 << 30)  # its last row: the summary, past the blank
