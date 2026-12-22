"""A small markdown lexer producing marked-style tokens (dicts with a "type"), stdlib only.

Block tokens: heading (depth, tokens), paragraph (tokens), list (ordered, start, items: list_item with task,
checked, tokens), code (lang, text), blockquote (tokens), table (header, align, rows: cells are inline tokens),
hr. Inline tokens: text, strong, em, del (tokens), codespan (text), link (href, tokens), br.

Agent messages keep their line breaks, so a single newline inside a paragraph is a br (marked's breaks option).
"""
import re

_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})\s*([^`\s]*)[^`]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_HR = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_QUOTE = re.compile(r"^ {0,3}> ?")
_LIST = re.compile(r"^( *)([-*+]|\d{1,9}[.)])(?:([ \t]+)(.*)|$)")
_DELIM = re.compile(r"^ *\|? *:?-+:? *(?:\| *:?-+:? *)*\|? *$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_TASK = re.compile(r"^\[([ xX])\](?:[ \t]+|$)")
_PUNCT = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_URL = re.compile(r"https?://[^\s<>]*[^\s<>.,:;\"')\]*_~]")


def lex(md: str) -> list:
    """Block tokens for md."""
    lines = str(md or "").replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n")
    return _blocks(lines)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank(line: str) -> bool:
    return not line.strip()


def _cells(line: str) -> list:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    out, cur, i = [], [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if s[i] == "|":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(s[i])
        i += 1
    out.append("".join(cur).strip())
    return out


def _table_at(lines: list, i: int) -> bool:
    return (i + 1 < len(lines) and "|" in lines[i] and bool(_DELIM.match(lines[i + 1]))
            and "-" in lines[i + 1] and len(_cells(lines[i])) == len(_cells(lines[i + 1])))


def _starts_block(lines: list, i: int) -> bool:
    """A line that ends a paragraph: heading, fence, rule, quote, list item or table."""
    ln = lines[i]
    return bool(_HEADING.match(ln) or _FENCE.match(ln) or _HR.match(ln) or _QUOTE.match(ln)
                or (_LIST.match(ln) and _indent(ln) < 4 and (_LIST.match(ln).group(4) or "").strip())
                or _table_at(lines, i))


def _blocks(lines: list) -> list:
    out, i, n = [], 0, len(lines)
    while i < n:
        ln = lines[i]
        if _blank(ln):
            i += 1
            continue
        m = _FENCE.match(ln)
        if m:
            i = _fence(lines, i, m, out)
            continue
        if _indent(ln) >= 4:
            i = _indented(lines, i, out)
            continue
        m = _HEADING.match(ln)
        if m:
            out.append({"type": "heading", "depth": len(m.group(1)), "tokens": inline(m.group(2) or "")})
            i += 1
            continue
        if _HR.match(ln):
            out.append({"type": "hr"})
            i += 1
            continue
        if _QUOTE.match(ln):
            i = _quote(lines, i, out)
            continue
        m = _LIST.match(ln)
        if m and _indent(ln) < 4:
            i = _list(lines, i, out)
            continue
        if _table_at(lines, i):
            i = _table(lines, i, out)
            continue
        i = _paragraph(lines, i, out)
    return out


def _indented(lines, i, out) -> int:
    body = []
    while i < len(lines) and (_blank(lines[i]) or _indent(lines[i]) >= 4):
        body.append(lines[i][4:])
        i += 1
    while body and _blank(body[-1]):
        body.pop()
    out.append({"type": "code", "lang": "", "text": "\n".join(body)})
    return i


def _quote(lines, i, out) -> int:
    """A blockquote: > lines, plus lazy lines that continue its paragraph."""
    body = []
    while i < len(lines) and not _blank(lines[i]):
        q = _QUOTE.match(lines[i])
        if not q and _starts_block(lines, i):
            break
        body.append(lines[i][q.end():] if q else lines[i])
        i += 1
    out.append({"type": "blockquote", "tokens": _blocks(body)})
    return i


def _fence(lines, i, m, out) -> int:
    pad, mark, lang = len(m.group(1)), m.group(2), m.group(3)
    body, i = [], i + 1
    while i < len(lines):
        s = lines[i].strip()
        if s and set(s) == {mark[0]} and len(s) >= len(mark) and _indent(lines[i]) < 4:
            i += 1
            break
        ln = lines[i]
        body.append(ln[min(pad, _indent(ln)):])
        i += 1
    out.append({"type": "code", "lang": lang, "text": "\n".join(body)})
    return i


def _paragraph(lines, i, out) -> int:
    body = [lines[i].strip()]
    i += 1
    while i < len(lines) and not _blank(lines[i]):
        st = _SETEXT.match(lines[i])
        if st:
            out.append({"type": "heading", "depth": 1 if st.group(1)[0] == "=" else 2,
                        "tokens": inline("\n".join(body))})
            return i + 1
        if _starts_block(lines, i):
            break
        body.append(lines[i].rstrip())  # agents align with spaces: keep a continuation line's indent
        i += 1
    out.append({"type": "paragraph", "tokens": inline("\n".join(body))})
    return i


def _marker_kind(mk: str) -> tuple:
    return (True, mk[-1]) if mk[0].isdigit() else (False, mk)


def _list(lines, i, out) -> int:
    m = _LIST.match(lines[i])
    base, kind = len(m.group(1)), _marker_kind(m.group(2))
    tok = {"type": "list", "ordered": kind[0], "start": int(m.group(2)[:-1]) if kind[0] else 1, "items": []}
    n = len(lines)
    while i < n:
        m = _LIST.match(lines[i])
        if not m or _indent(lines[i]) > base + 3 or _marker_kind(m.group(2)) != kind:
            break
        item, i = _item(lines, i, m, base)
        tok["items"].append(item)
        j = i
        while j < n and _blank(lines[j]):
            j += 1
        if j < n and j > i and _LIST.match(lines[j]) and _indent(lines[j]) <= base + 3:
            i = j  # a loose list: the next item follows a blank line
    out.append(tok)
    return i


def _item_line(lines, i, base, content, body) -> int:
    """Take line i into the item body when it belongs there; return the next index, or -1 when the item ends.
    Blank lines belong when the next text is indented past the marker."""
    ln, n = lines[i], len(lines)
    if _blank(ln):
        j = i
        while j < n and _blank(lines[j]):
            j += 1
        if j < n and _indent(lines[j]) > base:
            body += [""] * (j - i)
            return j
        return -1
    ind = _indent(ln)
    if ind > base:
        body.append(ln[min(ind, content):])
    elif _LIST.match(ln) or _starts_block(lines, i) or _blank(body[-1]):
        return -1
    else:
        body.append(ln.strip())  # a lazy continuation of the item's paragraph
    return i + 1


def _item(lines, i, m, base) -> tuple:
    """(list_item token, next index) for the item whose marker matched m at line i."""
    mk, gap = m.group(2), len(m.group(3) or " ")
    content = len(m.group(1)) + len(mk) + (gap if gap <= 4 else 1)
    body = [(m.group(4) or "") if gap <= 4 else " " * (gap - 1) + (m.group(4) or "")]
    i += 1
    while i < len(lines):
        nxt = _item_line(lines, i, base, content, body)
        if nxt < 0:
            break
        i = nxt
    while body and _blank(body[-1]):
        body.pop()
    item = {"type": "list_item", "task": False, "checked": False}
    t = _TASK.match(body[0]) if body else None
    if t:
        item.update(task=True, checked=t.group(1) != " ")
        body[0] = body[0][t.end():]
    item["tokens"] = _blocks(body)
    return item, i


def _table(lines, i, out) -> int:
    head = _cells(lines[i])
    align = []
    for c in _cells(lines[i + 1]):
        left, right = c.startswith(":"), c.endswith(":")
        align.append("center" if left and right else "right" if right else "left" if left else None)
    rows, i = [], i + 2
    while i < len(lines) and not _blank(lines[i]) and "|" in lines[i] and not _starts_block(lines, i):
        cells = _cells(lines[i])[:len(head)]
        rows.append([inline(c) for c in cells + [""] * (len(head) - len(cells))])
        i += 1
    out.append({"type": "table", "header": [inline(c) for c in head], "align": align, "rows": rows})
    return i


# -- inline ---------------------------------------------------------------

def _push(out: list, text: str) -> None:
    if not text:
        return
    if out and out[-1]["type"] == "text":
        out[-1]["text"] += text
    else:
        out.append({"type": "text", "text": text})


def _close(s: str, delim: str, start: int) -> int:
    """Index of the closing delim for an opener ending at start, or -1. The content must not start or end with
    a space; a lone * or _ skips doubled runs; _ must not close inside a word."""
    if start >= len(s) or s[start].isspace():
        return -1
    j = start
    while True:
        j = s.find(delim, j + 1 if j > start else start + 1)
        if j < 0:
            return -1
        if s[j - 1].isspace() or s[j - 1] == "\\":
            continue
        if len(delim) == 1 and delim in "*_" and (s[j + 1:j + 2] == delim or s[j - 1] == delim):
            if s[j + 1:j + 2] == delim:
                j += 1
            continue
        if delim[0] == "_" and j + len(delim) < len(s) and s[j + len(delim)].isalnum():
            continue
        return j


def _bracket(s: str, i: int) -> int:
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "\\":
            continue
        if s[j] == "[" and (j == 0 or s[j - 1] != "\\"):
            depth += 1
        elif s[j] == "]" and s[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _link(s: str, i: int):
    """(token, end) for [text](href "title") at i, or None."""
    j = _bracket(s, i)
    if j < 0 or s[j + 1:j + 2] != "(":
        return None
    depth, k = 0, j + 1
    while k < len(s):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            depth -= 1
            if depth == 0:
                break
        k += 1
    if k >= len(s):
        return None
    dest = s[j + 2:k].strip()
    href = dest.split()[0] if dest else ""
    if href.startswith("<") and href.endswith(">"):
        href = href[1:-1]
    return {"type": "link", "href": href, "tokens": inline(s[i + 1:j])}, k + 1


def inline(s: str) -> list:
    """Inline tokens for s."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n and s[i + 1] in _PUNCT:
            _push(out, s[i + 1])
            i += 2
            continue
        if c == "\\" and i + 1 < n and s[i + 1] == "\n":
            out.append({"type": "br"})
            i += 2
            continue
        if c == "\n":
            out.append({"type": "br"})
            i += 1
            continue
        if c == "`":
            tok, i = _codespan(s, i)
            if tok["type"] == "text":
                _push(out, tok["text"])
            else:
                out.append(tok)
            continue
        if c in "*_~":
            hit = _emphasis(s, i)
            if hit:
                out.append(hit[0])
                i = hit[1]
                continue
        if c == "!" and s[i + 1:i + 2] == "[":
            hit = _link(s, i + 1)
            if hit:
                out.append(hit[0])
                i = hit[1]
                continue
        if c == "[":
            hit = _link(s, i)
            if hit:
                out.append(hit[0])
                i = hit[1]
                continue
        if c == "<":
            m = re.match(r"<((?:https?|mailto):[^\s<>]+)>", s[i:])
            if m:
                out.append({"type": "link", "href": m.group(1), "tokens": [{"type": "text", "text": m.group(1)}]})
                i += m.end()
                continue
        if c == "h" and (i == 0 or not s[i - 1].isalnum()):
            m = _URL.match(s, i)
            if m:
                out.append({"type": "link", "href": m.group(0), "tokens": [{"type": "text", "text": m.group(0)}]})
                i = m.end()
                continue
        _push(out, c)
        i += 1
    return out


def _codespan(s: str, i: int) -> tuple:
    """(token, end) for a backtick run at i: a codespan when a run as long closes it, else the ticks as text."""
    run = len(s[i:]) - len(s[i:].lstrip("`"))
    tick = "`" * run
    j = s.find(tick, i + run)
    while j >= 0 and s[j + run:j + run + 1] == "`":
        j = s.find(tick, j + run + 1)
    if j < 0:
        return {"type": "text", "text": tick}, i + run
    body = s[i + run:j].replace("\n", " ")
    if len(body) > 2 and body[0] == body[-1] == " " and body.strip():
        body = body[1:-1]
    return {"type": "codespan", "text": body}, j + run


def _emphasis(s: str, i: int):
    """(token, end) for strong, em or del opening at i, or None."""
    c = s[i]
    if c == "_" and i > 0 and s[i - 1].isalnum():
        return None  # snake_case
    if c == "~":
        if s[i:i + 2] != "~~":
            return None
        j = _close(s, "~~", i + 2)
        return ({"type": "del", "tokens": inline(s[i + 2:j])}, j + 2) if j > i + 2 else None
    if s[i:i + 3] == c * 3:
        j = _close(s, c * 3, i + 3)
        if j > i + 3:
            return {"type": "strong", "tokens": [{"type": "em", "tokens": inline(s[i + 3:j])}]}, j + 3
    if s[i:i + 2] == c * 2:
        j = _close(s, c * 2, i + 2)
        if j > i + 2:
            return {"type": "strong", "tokens": inline(s[i + 2:j])}, j + 2
        return None
    j = _close(s, c, i + 1)
    if j > i + 1:
        return {"type": "em", "tokens": inline(s[i + 1:j])}, j + 1
    return None
