"""Pure list renderer for the runs TUI: status labels and list_screen lines."""
import functools
import re
import unicodedata

from terminal_text import clean

SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
DONE = ("done", "succeeded", "completed", "success")
FAILED = ("failed", "error")
CANCELLED = ("cancelled", "canceled")
# status key -> (symbol, ascii twin, word)
_LABELS = {
    "queued": ("◌", ".", "queued"), "running": (None, "*", "running"), "waiting": ("⏸", "|", "waiting"),
    "approve": ("▤", "P", "approve?"), "answer": ("?", "?", "answer?"), "done": ("✔", "+", "done"),
    "failed": ("✘", "x", "failed"), "cancelled": ("⊘", "-", "cancelled"),
}
_COLOR = {"running": "36", "done": "32", "waiting": "33", "approve": "1;33", "answer": "1;33",
          "failed": "31", "queued": "2", "cancelled": "2"}
_CONN_COLOR = {"live": "32", "polling": "33", "disconnected": "31", "expired": "31", "nologin": "31"}
_TWINS = {"▸": ">", "⏎": "Enter", "★": "N", "↻": "~", "⇄": "<>", "⤳": "->", "▰": "#", "▱": "-",
          "●": "+", "◐": "~", "○": "o", "◌": "o", "⚿": "!", "◷": "~", "✘": "x", "✔": "+", "⏸": "|", "…": "~",
          "·": "-", "—": "-", "⠋": "*", "→": "->", "←": "<-", "▤": "P", "↑": "^", "↓": "v", "☐": "[ ]", "☒": "[x]"}
LABEL_W = 11
RESET = "\x1b[0m"


_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def strip(s):
    """The text without ANSI escape sequences."""
    return _ANSI.sub("", s)


def _cw(ch):
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    # ambiguous counts as 2: never overflow on terminals that render it wide
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 1


def _tw(ch):
    """Terminal width as the draw path counts it: wide W/F cells 2, ambiguous 1."""
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def width(s):
    return sum(_cw(c) for c in strip(s))


def _walk(s, n, cw):
    """Keep escapes and as many visible chars as fit in n cells -> (kept text, visible width, cut?)."""
    out, w, pos, esc = [], 0, 0, False
    for m in _ANSI.finditer(s):
        for ch in s[pos:m.start()]:
            if w + cw(ch) > n:
                return "".join(out) + (RESET if esc else ""), w, True
            out.append(ch)
            w += cw(ch)
        out.append(m.group(0))
        esc = True
        pos = m.end()
    for ch in s[pos:]:
        if w + cw(ch) > n:
            return "".join(out) + (RESET if esc else ""), w, True
        out.append(ch)
        w += cw(ch)
    return "".join(out), w, False


@functools.lru_cache(maxsize=2048)
def clip(s, n):
    """Cut to n terminal cells, ignoring escapes and closing any open style. Cached: a redraw repeats most rows."""
    return _walk(s, max(n, 0), _tw)[0]


def _breaks(vis, n, first):
    """Row (start, end) ranges over the visible chars: break after the last space that fits, else mid-word.
    Spaces at a break are dropped."""
    out, i, L = [], 0, len(vis)
    while i < L:
        cap, j, w, sp = (first if not out else n), i, 0, None
        while j < L and w + _tw(vis[j]) <= cap:
            if vis[j] == " ":
                sp = j
            w += _tw(vis[j])
            j += 1
        if j >= L:
            out.append((i, L))
            break
        end = j if vis[j] == " " or sp is None or sp == i else sp
        if end == i:
            end = j if j > i else i + 1  # a char wider than the row still moves on
        k = end
        while k > i and vis[k - 1] == " ":
            k -= 1
        out.append((i, k if k > i else end))
        i = end
        while i < L and vis[i] == " ":
            i += 1
    return out or [(0, 0)]


def wrap(s, n, indent=""):
    """Wrap to rows of at most n terminal cells; continuation rows start with indent. Escapes are kept: a row
    that ends inside a style closes it and the next row reopens it."""
    n = max(n, 1)
    if sum(_tw(c) for c in strip(s)) <= n:
        return [s]
    iw = sum(_tw(c) for c in indent)
    if iw >= n:
        indent, iw = "", 0
    toks, pos = [], 0  # (text, is escape)
    for m in _ANSI.finditer(s):
        toks += [(c, False) for c in s[pos:m.start()]]
        toks.append((m.group(0), True))
        pos = m.end()
    toks += [(c, False) for c in s[pos:]]
    vis = [t for t, e in toks if not e]
    spans = _breaks(vis, n - iw, n)
    row_of = {}
    for r, (a, b) in enumerate(spans):
        for k in range(a, b):
            row_of[k] = r
    rows, cur, style, k, r = [], [], [], 0, 0
    for t, esc in toks:
        if esc:
            cur.append(t)
            style = [] if t in (RESET, "\x1b[m") else style + [t]
            continue
        want = row_of.get(k)
        k += 1
        if want is None:
            continue  # a space dropped at a break
        if want != r:
            rows.append("".join(cur) + (RESET if style else ""))
            cur, r = [indent, *style], want
        cur.append(t)
    rows.append("".join(cur))
    return rows


def fit(s, n, ell="…"):
    if width(s) <= n:
        return s
    if n <= 0:
        return ""
    e = width(ell)
    out, w, _ = _walk(s, n - e, _cw)
    return out + ell if w + e <= n else out


def pad(s, n):
    s = fit(s, n)
    return s + " " * (n - width(s))


def _ascii(s):
    for k, v in _TWINS.items():
        s = s.replace(k, v)
    return s


def _key(run):
    st = run.get("status")
    if st == "waiting":
        return {"plan": "approve", "question": "answer"}.get(run.get("waiting_on"), "waiting")
    for key, names in (("done", DONE), ("failed", FAILED), ("cancelled", CANCELLED)):
        if st in names:
            return key
    return st if st in _LABELS else None


def status_label(run, opts):
    key = _key(run)
    if key is None:
        return "· " + str(run.get("status") or "?") if not opts.get("compact") else "·"
    sym, twin, word = _LABELS[key]
    if opts.get("ascii"):
        sym = twin
    elif sym is None:
        sym = SPIN[int(opts.get("spin", 0)) % len(SPIN)]
    return sym if opts.get("compact") else f"{sym} {word}"


def _age(run, now):
    s = max(0, int(now - run.get("updated", now)))
    for n, u in ((86400, "d"), (3600, "h"), (60, "m")):
        if s >= n:
            return f"{s // n}{u} ago"
    return f"{s}s ago"


def _step(run):
    st = run.get("step")
    try:
        if isinstance(st, str) and "/" in st:
            i, n = (int(x) for x in st.split("/", 1))
        elif isinstance(st, (list, tuple)) and len(st) == 2:
            i, n = int(st[0]), int(st[1])
        else:
            return ""
    except ValueError:
        return ""
    if n <= 0:
        return ""
    f = max(0, min(5, round(5 * i / n)))
    return "▰" * f + "▱" * (5 - f)


def _doing(run):
    on = run.get("waiting_on") if run.get("status") == "waiting" else None
    if on == "plan":
        return "plan ready — press p to read it"
    if on == "question":
        return f'asks: "{clean(run.get("doing") or run.get("title") or "")}"'
    return clean(run.get("doing") or run.get("title") or "")


def _paint(s, code, opts):
    return f"\x1b[{code}m{s}{RESET}" if opts.get("color") and code and s else s


def hints(pairs, opts):
    """Footer keys bold, descriptions dim: pairs of (key, description) joined by two spaces."""
    color = (opts or {}).get("color")
    out = []
    for k, d in pairs:
        if (opts or {}).get("ascii"):
            k, d = _ascii(k), _ascii(d)
        out.append(_paint(k, "1", {"color": color}) + (" " + _paint(d, "2", {"color": color}) if d else ""))
    return "  ".join(out)


def has_plan(run):
    return bool(run.get("has_plan")) or (run.get("status") == "waiting" and run.get("waiting_on") == "plan")


def _row(run, model, now, cols, opts, selected):
    compact = opts.get("compact") or cols < 40
    lopts = dict(opts, compact=compact)
    label = status_label(run, lopts)
    lab = pad(label, 2 if compact else LABEL_W)
    marks = []  # (text, colour code)
    ms = model.marks(run, now)
    if "new" in ms:
        marks.append(("★ new", "35"))
    if "changed" in ms:
        marks.append(("↻", "7"))
    if cols >= 60 and run.get("given"):
        marks.append(("⇄ given", "34"))
    if cols >= 60 and run.get("shared"):
        marks.append(("⤳ shared", "34"))
    if cols >= 40 and has_plan(run):
        marks.append(("▤ plan", "33"))
    if cols < 40:
        marks = []
    if opts.get("ascii"):
        marks = [(_ascii(t), c) for t, c in marks]
    right_parts = [_age(run, now)]
    if cols >= 70 and _step(run):
        right_parts.insert(0, _step(run))
    if opts.get("ascii"):
        right_parts = [_ascii(p) for p in right_parts]
    mk = "  ".join(t for t, _ in marks)
    right = "  ".join(([mk] if mk else []) + right_parts)
    mk_p = "  ".join(_paint(t, c, opts) for t, c in marks)
    right_p = "  ".join(([mk_p] if mk_p else []) + right_parts)
    left = ("▸ " if selected else "  ")
    left = _ascii(left) if opts.get("ascii") else left
    mid = cols - width(left) - width(lab) - 1 - width(right) - 1
    name = clean(run.get("name") or run.get("ref") or "")
    key = _key(run)
    if cols >= 50 and mid > 16:
        n_part, d_part = pad(name, 14) + " ", pad(_doing(run), mid - 15)
    else:
        n_part, d_part = pad(name, max(mid, 0)), ""
    if opts.get("ascii"):
        n_part, d_part = _ascii(n_part), _ascii(d_part)
    text = n_part + d_part
    code = _COLOR.get(key)
    labp = _paint(lab, code, opts)
    textp = n_part + _paint(d_part, "33" if key in ("approve", "answer") else None, opts)
    plain_w = width(left) + width(lab) + 1 + width(text) + 1 + width(right)
    if plain_w > cols:  # safety net: shrink the text, never the structure
        text = fit(text, max(width(text) - (plain_w - cols), 0))
        textp = text
    line = f"{left}{labp} {textp} {right_p}"
    if width(left) + width(lab) + 1 + width(text) + 1 + width(right) > cols:
        line = fit(f"{left}{lab} {text} {right}", cols)
    if selected and opts.get("color"):
        return f"\x1b[7m{line.replace(RESET, RESET + chr(27) + '[7m')}{RESET}"
    return line


def _header(model, now, cols, opts):
    c = model.counts()
    vals = list(getattr(model, "_runs", {}).values())
    n = lambda names: sum(1 for r in vals if r.get("status") in names)
    segs = [(f"⠋ {c['running']} running" if not opts.get("ascii") else f"* {c['running']} running", c["running"] or 1),
            (f"⏸ {c['waiting']} waiting", c["waiting"] or 1),
            (f"◌ {c['queued']} queued", c["queued"]),
            (f"✔ {n(DONE)} done", 1), (f"✘ {n(FAILED)} failed", 1)]
    conn = {"live": "● live", "polling": "◐ polling", "disconnected": "○ disconnected",
            "expired": "⚿ login expired", "nologin": "⚿ no login"}.get(opts.get("conn"), "")
    left = f"superlite runs · {model.filters['window']} · {c['shown']} of {c['total']}"
    short = f"runs · {model.filters['window']} · {c['shown']}/{c['total']}"
    counts = " ".join(s for s, show in segs if show)
    live = " ".join(s for s, show in segs[:3] if show)
    least = " ".join(s for s, _ in segs[:2])
    cands = [([left, counts, conn], "   "), ([left, live, conn], "   "), ([short, live, conn], "  "),
             ([short, least, conn], "  "), ([left, conn], "   "), ([short, conn], "  ")]
    color = opts.get("color")
    conn_p = conn
    if color and conn:  # keep the header bold around the coloured connection state
        conn_p = f"{RESET}\x1b[1;{_CONN_COLOR.get(opts.get('conn'), '31')}m{conn}{RESET}\x1b[1m"
    for parts, sep in cands:
        h = sep.join(p for p in parts if p)
        if opts.get("ascii"):
            h = _ascii(h)
        if width(h) <= cols:
            if color and conn and conn in parts:
                parts = [conn_p if p == conn else p for p in parts]
                h = sep.join(p for p in parts if p)
                h = _ascii(h) if opts.get("ascii") else h
            return _paint(h, "1", opts)
    tag = _ascii(conn) if opts.get("ascii") else conn  # too narrow: cut the title, never the connection state
    room = cols - width(tag) - 1 if tag else cols
    if tag and room < 1:
        return _paint(fit(tag, cols), "1", opts)
    head = fit(_ascii(short) if opts.get("ascii") else short, room)
    if not tag:
        return _paint(head, "1", opts)
    return _paint(f"{head} {_ascii(conn_p) if opts.get('ascii') else conn_p}", "1", opts)


def _filter_bar(model, cols, opts):
    f = model.filters
    vals = [("time", f["window"], "t", False), ("status", f["status"], "s", f["status"] != "all"),
            ("needs-you", "on" if f["needs_you"] else "off", "w", f["needs_you"])]
    if f["live"]:
        vals.append(("live", "on", "l", True))

    def build(prefix, sep, paint):
        parts = []
        for name, val, key, active in vals:
            v = _paint(val, "1;33" if active else "1", opts) if paint else val
            parts.append(f"{name}: {v} ({key})")
        return prefix + sep.join(parts)
    for prefix, sep in (("filter  ", "   "), ("", "   "), ("", "  ")):
        if width(build(prefix, sep, False)) <= cols:
            line = build(prefix, sep, True)
            return _paint(prefix.rstrip(), "2", opts) + prefix[len(prefix.rstrip()):] + line[len(prefix):] \
                if prefix else line
    return fit(build("", "  ", False), cols)


def _footer(cols, opts):
    items = ["↑↓/j k move", "⏎/→ open", "n new", "p plan", "o preview", "t time", "s status", "l live", "w needs-you", "c compact",
             "r refresh", "? help", "q quit"]
    drop = ["o preview", "r refresh", "c compact", "w needs-you", "l live", "s status", "t time", "p plan", "⏎/→ open", "↑↓/j k move",
            "n new", "q quit"]
    while True:
        f = _ascii("  ".join(items)) if opts.get("ascii") else "  ".join(items)
        if width(f) <= cols or not drop:
            if width(f) <= cols and opts.get("color"):
                return hints([tuple(i.rsplit(" ", 1)) for i in items], opts)
            return fit(f, cols)
        items.remove(drop.pop(0))


def list_screen(model, now, cols, rows, opts):
    opts = opts or {}
    status = ""
    if opts.get("countdown") is not None:
        status = f"◷ closing in {int(opts['countdown'])}s · any key keeps it open"
    elif opts.get("conn") == "expired":
        status = "⚿ login expired · run /superlite:factory login"
    elif opts.get("toast"):
        status = str(opts["toast"])
    if opts.get("ascii"):
        status = _ascii(status)
    status_code = ("33" if opts.get("countdown") is not None else "31" if opts.get("conn") == "expired"
                   else "32" if status else None)
    bar = rows >= 5
    body_n = max(rows - 2 - bar - (1 if status else 0), 0)
    vis = model.visible(now)
    sel = model.selected()
    body = []
    if not vis:
        w = model.filters["window"]
        span = "day" if w == "1d" else w
        msg = f"◌ no live runs in the last {span} · t widen time · l show ended"
        body = [fit(_ascii(msg) if opts.get("ascii") else msg, cols)]
    else:
        idx = next((i for i, r in enumerate(vis) if sel and r["ref"] == sel["ref"]), 0)
        top = max(0, idx - body_n + 1) if body_n else 0
        for r in vis[top: top + body_n]:
            body.append(_row(r, model, now, cols, opts, sel is not None and r["ref"] == sel["ref"]))
    body = body[:body_n]
    body += [""] * (body_n - len(body))
    out = [_header(model, now, cols, opts)] + ([_filter_bar(model, cols, opts)] if bar else []) + body
    if status:
        out.append(_paint(fit(status, cols), status_code, opts))
    out.append(_footer(cols, opts))
    return out[:rows] if rows >= 1 else []


# -- input box (run detail) ---------------------------------------------------------------------------------

def edit_rows(buf, cur, w, maxrows=3):
    """Wrap an edit buffer into rows of at most w cells -> (rows shown, cursor row, cursor col).

    More than maxrows rows scroll: the window follows the cursor and rests on the tail."""
    w = max(w, 1)
    rows, line, lw, pos = [], [], 0, []
    for ch in buf:
        c = _cw(ch)
        if line and lw + c > w:
            rows.append("".join(line))
            line, lw = [], 0
        pos.append((len(rows), lw))
        line.append(ch)
        lw += c
    if lw >= w:  # the cursor needs a free cell after a full row
        rows.append("".join(line))
        line, lw = [], 0
    pos.append((len(rows), lw))
    rows.append("".join(line))
    cr, cc = pos[min(max(cur, 0), len(buf))]
    start = max(len(rows) - maxrows, 0)
    if cr < start:
        start = cr
    return rows[start:start + maxrows], cr - start, cc


def input_box(cols, opts, title, rows, foot, *, border="1;36", tone="", foot_code="2"):
    """A bordered box cols wide: title in the top edge, rows (text, sgr code) inside, foot in the bottom edge."""
    opts = opts or {}
    a = bool(opts.get("ascii"))
    tl, tr, bl, br, h, v = ("+", "+", "+", "+", "-", "|") if a else ("╭", "╮", "╰", "╯", "─", "│")
    tw = _ascii if a else (lambda s: s)
    cols = max(cols, 8)

    def edge(l, r, text, code):
        text = fit(tw(text), cols - 6) if text else ""
        if not text:
            return _paint(l + h * (cols - 2) + r, border, opts)
        fill = h * (cols - 5 - width(text))
        return (_paint(l + h + " ", border, opts) + _paint(text, code or border, opts) +
                _paint(" " + fill + r, border, opts))

    out = [edge(tl, tr, title, tone)]
    for text, code in rows:
        text = pad(tw(text) if code else text, cols - 4)
        out.append(_paint(v, border, opts) + " " + (_paint(text, code, opts) if code else text) + " " +
                   _paint(v, border, opts))
    out.append(edge(bl, br, foot, foot_code))
    return out
