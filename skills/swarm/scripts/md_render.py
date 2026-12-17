"""Render markdown to terminal lines, the way Claude Code does: lex to marked-style tokens (md_lex), then draw each
token kind with ANSI. Width-aware (double-width characters count two cells); color=False keeps the same layout
as plain text. Code blocks are syntax-coloured with pygments only when it is importable.
"""
import functools
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import md_lex  # noqa: E402
import runs_render  # noqa: E402

RESET = "\x1b[0m"
BOLD, ITALIC, UNDER, DIM, STRIKE = "1", "3", "4", "2", "9"
CODE = "94"  # inline code: bright blue
LINK = "34"
RULE = "─"


def cells(s: str) -> int:
    """Display width as the terminal draws it (wide characters two cells), escapes ignored."""
    return sum(runs_render._tw(c) for c in runs_render.strip(s))


class _Ink:
    """Styled text with a style stack: closing a style resets and reopens the outer ones."""

    def __init__(self, color: bool):
        self.color = color

    def wrap(self, text: str, codes: tuple, stack: tuple) -> str:
        if not self.color or not codes or not text:
            return text
        inner = "".join(f"\x1b[{c}m" for c in stack + codes)
        outer = RESET + "".join(f"\x1b[{c}m" for c in stack) if stack else RESET
        return inner + text + outer

    def inline(self, toks: list, stack: tuple = ()) -> str:
        out = []
        for t in toks:
            k = t["type"]
            if k == "text":
                out.append(t["text"])
            elif k == "br":
                out.append("\n")
            elif k == "codespan":
                out.append(self.wrap(t["text"], (CODE,), stack))
            elif k in ("strong", "em", "del"):
                code = {"strong": BOLD, "em": ITALIC, "del": STRIKE}[k]
                out.append(self.wrap(self.inline(t["tokens"], stack + (code,)), (code,), stack))
            elif k == "link":
                text = self.inline(t["tokens"], stack)
                href = t.get("href") or ""
                plain = runs_render.strip(text)
                if not href or plain == href or "mailto:" + plain == href:
                    out.append(self.wrap(href or text, (LINK,), stack) if href else text)
                else:
                    out.append(f"{text} ({self.wrap(href, (LINK,), stack)})")
        return "".join(out)


def _wrap_text(s: str, width: int) -> list:
    rows = []
    for part in s.split("\n"):
        rows += runs_render.wrap(part, width) if part else [""]
    return rows


def _hang(first: str, rows: list) -> list:
    """Prefix the first row with first and the rest with spaces of its width."""
    pad = " " * cells(first)
    return [first + r if i == 0 else (pad + r if r else "") for i, r in enumerate(rows)]


class _Renderer:
    def __init__(self, width: int, color: bool):
        self.width = max(int(width), 1)
        self.color = color
        self.ink = _Ink(color)

    def sty(self, text: str, *codes: str) -> str:
        return self.ink.wrap(text, codes, ())

    def blocks(self, toks: list, width: int, tight: bool = False) -> list:
        out = []
        for t in toks:
            lines = self.block(t, width)
            if out and not tight:
                out.append("")
            out += lines
        return out

    def block(self, t: dict, width: int) -> list:
        k = t["type"]
        if k == "paragraph":
            return _wrap_text(self.ink.inline(t["tokens"]), width)
        if k == "heading":
            codes = (BOLD, UNDER) if t["depth"] == 1 else (BOLD,)
            return [self.sty(r, *codes) for r in _wrap_text(self.ink.inline(t["tokens"], codes), width)]
        if k == "hr":
            return [self.sty(RULE * width, DIM)]
        if k == "code":
            return self.code(t, width)
        if k == "blockquote":
            inner = self.blocks(t["tokens"], max(width - 2, 1))
            bar = self.sty("│ ", DIM) if self.color else "│ "
            return [bar + ln if ln else bar.rstrip() for ln in inner]
        if k == "list":
            return self.list(t, width)
        if k == "table":
            return self.table(t, width)
        return []

    def code(self, t: dict, width: int) -> list:
        text = t["text"]
        lit = _highlight(text, t.get("lang") or "") if self.color else None
        src = lit.split("\n") if lit is not None else text.split("\n")
        out = []
        for ln in src:
            for r in (runs_render.wrap(ln, max(width - 2, 1)) if ln else [""]):
                styled = r if lit is not None or not self.color else self.sty(r, DIM)
                out.append(("  " + styled) if r else "")
        return out

    def list(self, t: dict, width: int) -> list:
        items = t["items"]
        nums = [t["start"] + i for i in range(len(items))]
        mw = max(len(f"{n}.") for n in nums) if t["ordered"] else 1
        out = []
        for n, it in zip(nums, items):
            mark = f"{n}.".rjust(mw) if t["ordered"] else "-"
            if it["task"]:
                mark += " [x]" if it["checked"] else " [ ]"
            first = mark + " "
            body = self.blocks(it["tokens"], max(width - cells(first), 1), tight=True) or [""]
            out += _hang(first, body)
        return out

    def table(self, t: dict, width: int) -> list:
        head = [self.ink.inline(c) for c in t["header"]]
        rows = [[self.ink.inline(c) for c in r] for r in t["rows"]]
        n = len(head)
        if n == 0:
            return []
        flat = lambda s: s.replace("\n", " ")  # noqa: E731
        head, rows = [flat(h) for h in head], [[flat(c) for c in r] for r in rows]
        natural = [max([cells(head[i])] + [cells(r[i]) for r in rows]) or 1 for i in range(n)]
        room = width - (3 * n + 1)
        widths = _fit_columns(natural, [head] + rows, room)
        if widths is None:
            return self.stacked(head, rows, width)
        align = t["align"]
        line = lambda l, m, r: self.sty(l + m.join(RULE * (w + 2) for w in widths) + r, DIM)  # noqa: E731
        bar = self.sty("│", DIM)
        out = [line("┌", "┬", "┐")]
        for ri, row in enumerate([head] + rows):
            out += self.table_row(row, widths, align, ri == 0, bar)
            if ri == 0:
                out.append(line("├", "┼", "┤"))
        out.append(line("└", "┴", "┘"))
        return out

    def table_row(self, row: list, widths: list, align: list, head: bool, bar: str) -> list:
        """One table row: each cell wrapped to its column, the row as tall as its tallest cell."""
        wrapped = [runs_render.wrap(c, widths[i]) if c else [""] for i, c in enumerate(row)]
        out = []
        for k in range(max(len(w) for w in wrapped)):
            parts = []
            for i, w in enumerate(wrapped):
                c = w[k] if k < len(w) else ""
                c = self.sty(c, BOLD) if head and c else c
                parts.append(" " + _align(c, widths[i], align[i] if i < len(align) else None) + " ")
            out.append(bar + bar.join(parts) + bar)
        return out

    def stacked(self, head: list, rows: list, width: int) -> list:
        """Too narrow for columns: each row as "header: value" lines, rows apart by a blank line."""
        out = []
        for row in rows:
            if out:
                out.append("")
            for h, c in zip(head, row):
                key = runs_render.strip(h)
                body = runs_render.wrap(f"{key}: {c}", width, "  ")
                if self.color and body[0].startswith(key + ":"):
                    body[0] = self.sty(key, BOLD) + body[0][len(key):]
                out += body
        return out


def _align(s: str, w: int, how) -> str:
    gap = max(w - cells(s), 0)
    if how == "right":
        return " " * gap + s
    if how == "center":
        return " " * (gap // 2) + s + " " * (gap - gap // 2)
    return s + " " * gap


def _fit_columns(natural: list, table: list, room: int):
    """Column widths that fit room: natural when they fit, else the widest columns shrink, never below their
    longest word (capped at 12). None when even that does not fit."""
    if sum(natural) <= room:
        return natural
    floor = []
    for i, nat in enumerate(natural):
        words = [cells(w) for row in table for w in runs_render.strip(row[i]).split()] or [1]
        floor.append(min(max(max(words), 3), nat, 12))
    if sum(floor) > room:
        return None
    widths = list(natural)
    while sum(widths) > room:
        i = max(range(len(widths)), key=lambda j: widths[j] - floor[j])
        if widths[i] <= floor[i]:
            return None
        widths[i] -= 1
    return widths


def _highlight(text: str, lang: str):
    """The code with ANSI syntax colour from pygments, or None when pygments or the lexer is missing."""
    if not lang:
        return None
    try:
        from pygments import highlight
        from pygments.formatters import TerminalFormatter
        from pygments.lexers import get_lexer_by_name
        from pygments.util import ClassNotFound
    except ImportError:
        return None
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        return None
    return highlight(text, lexer, TerminalFormatter()).rstrip("\n")


@functools.lru_cache(maxsize=4096)
def render(md: str, width: int, color: bool = True) -> tuple:
    """Display rows for md at width: each row at most width cells."""
    r = _Renderer(width, color)
    return tuple(r.blocks(md_lex.lex(md), r.width))


class Doc(str):
    """A feed line holding a whole markdown message; the feed wraps it by rendering at the row width.

    Its text is the raw message under the prefix, so a search of the feed still finds the words. Equal only to a
    Doc with the same text and colour, so caches never mix it with a plain line."""

    def __new__(cls, src: str, color: bool, prefix: str = "", indent: str = ""):
        lines = str(src).split("\n")
        self = super().__new__(cls, "\n".join([prefix + lines[0]] + [indent + ln for ln in lines[1:]]))
        self.src, self.color, self.prefix, self.indent = str(src), bool(color), prefix, indent
        return self

    def __eq__(self, other):
        return isinstance(other, Doc) and str.__eq__(self, other) and self.color == other.color

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash(("md", str.__str__(self), self.color))

    def rows(self, width: int) -> tuple:
        inner = max(width - cells(self.indent), 1)
        body = render(self.src, inner, self.color) or ("",)
        return tuple((self.prefix if i == 0 else (self.indent if r else "")) + r for i, r in enumerate(body))
