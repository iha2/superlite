"""Plan view for the runs TUI: fetch, download, reader, picker, help and welcome screens."""
import os
import re
import shutil
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import state  # noqa: E402
from terminal_text import clean  # noqa: E402
from cloud_client import PROVIDER_ERRORS, CloudError  # noqa: E402

NEWER = "plan view needs a newer superlite-cloud"
EXPIRED = "⚿ login expired · run /superlite:factory login"
INNOMD_PIN = "innomd==0.5.1"

BOLD, DIM, OFF = "\x1b[1m", "\x1b[2m", "\x1b[0m"
KIND_SYM = {"review": "▤", "feature": "◇", "machine": "⚙"}
ASCII = {"▸": ">", "▤": "R", "◇": "F", "⚙": "M", "⠋": "*", "◌": "o", "●": "+", "◐": "~", "○": "o", "★": "*",
         "⚿": "!", "✔": "+", "·": "-", "…": "~", "⏎": "Enter", "→": "->", "←": "<-", "↑": "^", "↓": "v"}
KIND_COLOR = {"review": "33", "feature": "36", "machine": "35"}


def _a(s, opts):
    if (opts or {}).get("ascii"):
        for k, v in ASCII.items():
            s = s.replace(k, v)
    return s


def _fit(s, cols):
    return s if len(s) <= cols else s[: max(cols - 1, 0)] + "…" if cols > 0 else ""


def _out(lines, cols, opts):
    return [_a(_fit(l, cols), opts) for l in lines]


def fetch(provider, ref):
    """-> (docs, None) or (None, message)."""
    fn = getattr(provider, "plan", None)
    if fn is None:
        return None, NEWER
    try:
        docs = fn(ref)
    except CloudError as e:
        st = getattr(e, "status", None)
        if st == 401:
            return None, EXPIRED
        if st == 404:
            return None, NEWER
        return None, f"plan unavailable: {e}"
    except PROVIDER_ERRORS as e:
        return None, f"plan unavailable: {e}"
    if isinstance(docs, dict):
        docs = docs.get("plans")
    if not isinstance(docs, (list, tuple)):
        docs = []
    return [d for d in docs if isinstance(d, dict)], None


def _safe(name, fallback):
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or ""))
    s = s.strip(".-")
    return s or fallback


def download(root, run_name, docs):
    """Write docs under <root>/.superlite/runs-tui/plans/<safe-run>/; return the paths."""
    base = state.runs_tui_dir(root) / "plans" / _safe(run_name, "run")
    base.mkdir(parents=True, exist_ok=True)
    used, paths = set(), []
    for i, d in enumerate(docs, 1):
        if not isinstance(d, dict):
            continue
        leaf = re.split(r"[\\/]", str(d.get("path") or ""))[-1]
        name = _safe(leaf, f"doc-{i}.md")
        if name in used:
            stem, dot, ext = name.rpartition(".")
            n = 2
            while (cand := (f"{stem}-{n}.{ext}" if dot and stem else f"{name}-{n}")) in used:
                n += 1
            name = cand
        used.add(name)
        p = base / name
        p.write_text(d.get("markdown") or "", encoding="utf-8")
        paths.append(str(p))
    return paths


def innomd_path(which=shutil.which):
    return which("innomd")


def install_cmd():
    return ["uv", "tool", "install", INNOMD_PIN]


def innomd_cmd(path):
    return ["innomd", path]


class Reader:
    def __init__(self, markdown, rows):
        self.src = clean(markdown or "", keep_newlines=True).split("\n") if markdown else []
        self.rows = max(int(rows), 0)
        self.off = 0

    def _max(self):
        return max(len(self.src) - self.rows, 0)

    def _set(self, v):
        self.off = min(max(v, 0), self._max())

    def scroll(self, d):
        self._set(self.off + d)

    def page(self, d):
        self._set(self.off + d * max(self.rows - 1, 1))

    def top(self):
        self.off = 0

    def end(self):
        self.off = self._max()

    def percent(self):
        m = self._max()
        return 100 if m == 0 else round(self.off * 100 / m)

    def lines(self, cols, color):
        fence = False
        for l in self.src[: self.off]:
            if l.lstrip().startswith("```"):
                fence = not fence
        out = []
        for l in self.src[self.off: self.off + self.rows]:
            is_fence = l.lstrip().startswith("```")
            dim = is_fence or fence
            if is_fence:
                fence = not fence
            t = _fit(l, cols)
            if color and dim:
                t = DIM + t + OFF
            elif color and not fence and l.startswith("#"):
                t = BOLD + t + OFF
            out.append(t)
        return out


def _size(n):
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB"


def picker_lines(docs, sel, cols, opts):
    out = []
    color = (opts or {}).get("color")
    for i, d in enumerate(docs):
        if not isinstance(d, dict):
            continue  # keep i: sel indexes the same list
        kind = clean(d.get("kind") or "")
        size = _size(len((d.get("markdown") or "").encode("utf-8")))
        sym = KIND_SYM.get(kind, "·")
        head = f"{'▸' if i == sel else ' '} {sym} {kind:<8} "
        tail = f"  {size}"
        room = max(cols - len(_a(head, opts)) - len(tail), 1)
        path = clean(d.get("path") or "")
        if len(path) > room:
            path = "…" + path[-(room - 1):] if room > 1 else "…"
        line = _a(head + path.ljust(room) + tail, opts)[:cols]
        code = KIND_COLOR.get(kind)
        if color and code:  # colour the kind symbol, after the cut so the width stays right
            at = line.find(_a(sym, opts), len(_a(head[:2], opts)))
            if at >= 0:
                n = len(_a(sym, opts))
                line = f"{line[:at]}\x1b[{code}m{line[at:at + n]}{OFF}{line[at + n:]}"
        out.append(line)
    return out


def help_lines(cols, opts):
    rows = [
        "LIST",
        "  ↑↓/j k  move     ⏎ →  open    p  plan     t  time window",
        "  s  filter by status           l  live     w  needs-you",
        "  p  read the run's plan        c  compact  r  refresh",
        "  ? / F1  help     q  quit",
        "RUN",
        "  type + ⏎  send   [ ]  prev/next   esc ←  back   → plan",
        "  /approve  /cancel   p  plan (empty input)",
        "  ↑↓ PgUp PgDn  scroll feed   Home  top   End  follow",
        "  questions: ←→ Tab  switch question/Submit   ↑↓ move",
        "  space tick  ⏎ pick, next  Other… type  esc type instead",
        "  Submit tab: ⏎ send (every question answered)  type a note",
        "PLAN",
        "  ↑↓ PgUp PgDn  scroll   g/G  top/end   ⏎ →  read",
        "  d  download      o  browser      esc ←  back",
        "STATUS",
        "  ⠋ running   ◌ queued   ▤ approve?   ? answer?   ✔ done",
        "MARKS",
        "  ★ new since you looked   ⚿ login needed",
        "CONNECTION",
        "  ● live   ◐ polling   ○ disconnected   ⚿ login expired",
        "CLOSES WHEN",
        "  q · runs_tui close · session ends · idle 20m · auto off",
    ]
    out = _out(rows, cols, opts)
    if (opts or {}).get("color"):  # section headings bold
        out = [f"{BOLD}{l}{OFF}" if l and not l.startswith(" ") else l for l in out]
    return out


def welcome_lines(cols, opts):
    rows = [
        "superlite runs",
        "",
        "Your factory runs, live. Words sit beside every symbol.",
        "  ⏎ →  open a run     p  read the run's plan     s  filter by status",
        "  ? / F1  help        q  quit",
        "This pane closes itself when your session ends or after 20m idle.",
        "Press any key to start.",
    ]
    out = _out(rows, cols, opts)
    if (opts or {}).get("color"):
        out[0] = f"{BOLD}{out[0]}{OFF}"
    return out
