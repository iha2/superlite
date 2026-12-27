"""Runs TUI app: views and keys. Pure state; the runtime feeds keys and events and paints screen().

Key names passed to key(k): "up" "down" "left" "right" "enter" "esc" "f1" "backspace" "pgup" "pgdn" "home" "end"
"ctrl-c", "[" "]" and printable characters as themselves (" " is space).
key() returns "quit", "innomd:<path>" (runtime suspends the pane and runs innomd), "install"
(runtime runs plan_view.install_cmd()), or None.
Views: welcome, list, new, detail, help, plan_pick, plan_read, install.
List: up/down/j/k move, enter open, n new run (runs_new form), p plan, o preview, t window, l live, w needs-you, c compact, r refresh,
? or f1 help, q quit. Detail: i, tab, enter or a paste puts the focus in the input box (typing); there every printable
key is text, enter submits and leaves, esc leaves and keeps the draft. Outside it: esc back, [ ] prev/next run, p plan,
? help, v tool view, o preview. Either way f1 is help, up/down/pgup/pgdn scroll the feed, home top,
end back to following the newest lines. A question wait with structured questions shows a picker in the box (question_picker): it takes
the keys except pgup/pgdn/home/end/f1 (and [ ] ? p while choosing); esc drops to the plain box, focused, for that wait.
It never opens over someone typing. Plan: enter read, d download all, esc back.
"""
import json
import os
import shutil
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import agents_strip  # noqa: E402
import cloud_client  # noqa: E402
import feed_scroll  # noqa: E402
import line_editor  # noqa: E402
import plan_view  # noqa: E402
import question_picker  # noqa: E402
import run_previews  # noqa: E402
import run_detail  # noqa: E402
from runs_box import BoxMixin  # noqa: E402
from runs_new import NewRunMixin  # noqa: E402
import runs_model  # noqa: E402
import runs_render  # noqa: E402
import state  # noqa: E402
from terminal_text import clean  # noqa: E402

TOAST_S = 4.0
FLASH_S = 3.0
BOX_ROWS = 3
BOX_FOOT = "i type · ← back"
TYPING_FOOT = "⏎ send · /approve · /cancel · esc leave"
FOCUS_KEYS = ("i", "tab", "enter")
DETAIL_HINTS = [("esc/←", "back"), ("[ ]", "prev/next"), ("i", "type"),
                ("p/→", "plan"), ("o", "preview"), ("v", "tools"), ("?", "help"), ("↑↓ PgUp/Dn", "scroll")]
TYPING_HINTS = [("⏎", "send"), ("esc", "leave box"), ("F1", "help"), ("↑↓ PgUp/Dn", "scroll")]
PICK_HINTS = [("↑↓/j k", "move"), ("⏎/→", "read"), ("d", "download"), ("o", "browser"), ("esc/←", "back")]
READ_HINTS = [("↑↓", "scroll"), ("PgUp/PgDn", "page"), ("g/G", "top/end"), ("d", "download"), ("o", "browser"),
              ("esc/←", "back")]
EDIT_KEYS = {"left": b"\x1b[D", "right": b"\x1b[C", "backspace": b"\x7f"}
SCROLL_KEYS = ("pgup", "pgdn", "home", "end")


class App(NewRunMixin, BoxMixin):
    def __init__(self, provider, root, clock, size):
        self.p, self.root, self.clock, self.size = provider, Path(root), clock, size
        self.color, self.ascii = False, bool(os.environ.get("SUPERLITE_ASCII"))
        self._new_init()
        self.which, self.conn, self.model = shutil.which, "live", runs_model.RunsModel(clock())
        self.verbose = False  # the run feed's tool view, kept across runs
        self._asked_innomd = self._confirm = False
        self._toast = self._flash = ("", 0.0)
        self._plan_from = self._back = "list"
        self.detail, self.reader, self.editor = None, None, line_editor.LineEditor()
        self.typing = False  # the detail's input box has the focus: printable keys are text, not shortcuts
        self._drafts = {}  # run ref -> the editor left with unsent text
        self._feed_top = None  # (absolute feed line, wrapped row in it) at the top while scrolled up; None follows
        self.picker = self._dismissed = None  # the open question picker; the questions esc set aside for this wait
        self._built = (None, 0, 0, None)  # the last (feed items, dropped, cols, wrapped feed): see _feed
        self._feed_base = 0  # absolute feed line count when following stopped: lines from it on are new
        self._ask = self._doc_name = ""
        self.docs, self._sel, self._plan_run = [], 0, {}
        st = self._load_state()
        self.compact = bool(st.get("compact"))
        f = st.get("filters")
        if isinstance(f, dict):
            for k in self.model.filters:
                ok = {"window": runs_model.WINDOWS, "status": runs_model.STATUSES}.get(k)
                if k in f and (ok is None or f[k] in ok):
                    self.model.filters[k] = f[k]
        self.view = "list" if st.get("welcomed") else "welcome"
        self.refresh()

    # -- state file ---------------------------------------------------
    @property
    def _path(self) -> Path:
        return state.runs_tui_dir(self.root) / "state.json"

    def _load_state(self) -> dict:
        try:
            d = json.loads(self._path.read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **extra) -> None:
        st = self._load_state()
        st.update(compact=self.compact, filters=dict(self.model.filters), **extra)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(st))
        except OSError:
            pass

    # -- data ---------------------------------------------------------
    def refresh(self) -> None:
        now = self.clock()
        try:
            runs = list(self.p.visible_runs())
        except cloud_client.CloudError as e:
            self.conn = "expired" if getattr(e, "status", None) == 401 else "disconnected"
            return
        except cloud_client.PROVIDER_ERRORS:
            self.conn = "disconnected"
            return
        if self.conn in ("expired", "disconnected"):
            self.conn = "live"
        self.model.load(runs, now)
        self._select_pending()
        self._sync_detail()

    def load_runs(self, runs: list) -> None:
        """Replace the list with a fresh snapshot (a reconnect) and sync the open detail."""
        self.model.load(runs, self.clock())
        self._select_pending()
        self._sync_detail()

    def apply_runs(self, runs: list) -> None:
        """Merge polled run rows into the list and push status/waiting_on into the open detail."""
        now = self.clock()
        for r in runs:
            self.model.apply(r, now)
        self._select_pending()
        self._sync_detail()

    def _sync_detail(self) -> None:
        d = self.detail
        if d is None:
            return
        cur = self.model._runs.get(d.ref)
        if cur is not None:
            d.sync(cur)

    def event(self, ev: dict) -> None:
        if not isinstance(ev, dict):
            return
        now = self.clock()
        d = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        ref = d.get("ref") or ev.get("ref")
        kind = ev.get("kind")
        upd = None
        if ref and kind == "status" and d.get("to"):
            upd = {k: v for k, v in d.items() if k not in ("to", "from")}
            upd.update(ref=ref, status=d["to"])
            if runs_model.epoch(d.get("updated")) is None:
                upd["updated"] = now
            if d["to"] != "waiting":
                upd["waiting_on"] = None
        elif ref and kind in ("question", "plan"):
            upd = {"ref": ref, "status": "waiting", "waiting_on": kind, "updated": now}
        old = self.model._runs.get(ref) if upd else None
        if old is not None and all(old.get(k) == upd[k] for k in ("status", "waiting_on") if k in upd):
            upd = None  # a replay of what the snapshot already shows: keep its time
        if upd:
            if old is None:  # not in the model (checked there, not in a side set that a reload can miss)
                upd = {"name": d.get("run") or ref.split("/")[-1], "title": "", "doing": "", "step": None,
                       "access": "", "owner_handle": "", "started_by": "", "url": "", "waiting_on": None,
                       "given": False, "shared": False, **upd}
            self.model.apply(upd, now)
            self._select_pending()
        if self.detail is not None and ref == self.detail.ref:
            self.detail.on_event(ev)
            if kind == "status" and d.get("to") != "waiting":
                self._dismissed = None  # that wait ended: the same questions in a later wait get the picker again
            cur = next((r for r in self.model.visible() if r["ref"] == ref), None)
            if cur is not None:
                self.detail.run.update(status=cur["status"], waiting_on=cur.get("waiting_on"))

    # -- keys ---------------------------------------------------------
    def key(self, k: str):
        now = self.clock()
        self.model.touch(now)
        if k == "ctrl-c":
            return "quit"
        self.poll_send()
        if k == "newline" and self.view != "new":
            k = "enter"  # a pasted or Ctrl-J newline is Enter everywhere but in the request
        return getattr(self, "_k_" + self.view)(k, now)

    def _k_welcome(self, k, now):
        self.view = "list"
        self._save(welcomed=True)

    def _k_list(self, k, now):
        m = self.model
        if k in ("down", "j"):
            m.select(1)
        elif k in ("up", "k"):
            m.select(-1)
        elif k in ("enter", "right"):
            self._open_detail()
        elif k == "n":
            self._open_new()
        elif k == "p":
            self._open_plan("list")
        elif k == "o":
            return self._preview_list()
        elif k == "t":
            m.cycle_window()
            self._save()
        elif k == "s":
            m.cycle_status()
            self._save()
        elif k == "l":
            m.toggle_live()
            self._save()
        elif k == "w":
            m.toggle_needs_you()
            self._save()
        elif k == "c":
            self.compact = not self.compact
            self._save()
        elif k == "r":
            self.refresh()
        elif k in ("?", "f1"):
            self._back, self.view = "list", "help"
        elif k == "q":
            return "quit"

    def _preview_list(self):
        run = self.model.selected()
        url = run_previews.fetch_url(self.p, run["ref"]) if run else ""
        if url:
            return f"browser:{url}"
        self._set_toast(run_previews.NONE)

    def _open_detail(self):
        run = self.model.selected()
        if run is None:
            return
        self.model.select(0)  # pin the selection
        if self.detail is not None:
            self.detail.close()
            if self.editor.buf:
                self._drafts[self.detail.ref] = self.editor
        self.detail = run_detail.Detail(self.p, run)
        self.detail.verbose = self.verbose
        self.detail.start()
        self.editor, self.typing = self._drafts.pop(run["ref"], None) or line_editor.LineEditor(), False
        self._feed_top = None
        self.picker, self._dismissed = None, None
        self._confirm, self._flash, self._ask = False, ("", 0.0), ""
        self.view = "detail"

    def _k_detail(self, k, now):
        d = self.detail
        if self._confirm:
            self._confirm = False
            self._ask = ""
            self._set_flash(d.confirm(k))
            return
        self._sync_picker()
        pk = self.picker
        if pk is not None and k not in SCROLL_KEYS and k != "f1" and not (
                pk.stage == "pick" and k in ("[", "]", "?", "p")):
            res = pk.key(k)
            if res == ("cancel",):
                self._dismissed, self.picker, self.typing = pk.qs, None, True
            elif res and res[0] == "send":
                said = self._submit(res[1])
                if not said.startswith(("✗", "⚿")):  # failed: keep the picker for a retry
                    self._dismissed, self.picker = pk.qs, None
            return
        if k == "f1":
            self._back, self.view = "detail", "help"
        elif k in ("up", "down"):
            self._scroll_feed(1 if k == "down" else -1)
        elif k in ("pgup", "pgdn"):
            self._scroll_feed((1 if k == "pgdn" else -1) * max(self._feed_rows() - 1, 1))
        elif k == "home":
            self._scroll_feed(-(1 << 30))
        elif k == "end":
            self._feed_top = None
        elif self.typing:
            self._type(k)
        elif k in ("esc", "left"):
            d.close()
            self.view = "list"
        elif k in FOCUS_KEYS:
            self.typing = d.mode() != "ended"  # a cancelled run takes no text
        elif k in ("right", "p"):
            self._open_plan("detail")
        elif k == "?":
            self._back, self.view = "detail", "help"
        elif k in ("[", "]"):
            self._step(1 if k == "]" else -1)
        elif k == "v":  # one line per tool call, or one summary per run of them
            self.verbose = d.verbose = not d.verbose
            self._feed_top = feed_scroll.settle(self._feed_top, self._feed(self.size()[0]))
        elif k == "o":
            url = run_previews.latest_url(d.events() + run_previews.fetch_events(self.p, d.ref))  # feed may be partial
            if url:
                return f"browser:{url}"
            self._set_flash(run_previews.NONE)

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
            self.typing = self.typing or self.picker is None

    def _submit(self, line):
        d = self.detail
        was, res = d.mode(), d.submit(line)
        if was == "reopen" and not d.ended():  # reopened: the list shows it queued at once
            self.model.apply({"ref": d.ref, "status": d.run["status"], "waiting_on": None}, self.clock())
        self._confirm = d._confirming
        if self._confirm:
            self._ask = res
        else:
            self._set_flash(res)
        return res or ""

    def _open_questions(self):
        d = self.detail
        return d.state.open_questions() if d is not None and d.mode() == "answer" else []

    def _sync_picker(self):
        """Open the picker for a question wait with structured questions; close it when that wait ends."""
        qs = self._open_questions() if not self._confirm and not self.typing else []
        if not qs or qs == self._dismissed:
            self.picker = None
        elif self.picker is None or self.picker.qs != qs:
            self.picker = question_picker.Picker(qs)

    def _feed_rows(self, cols=None, rows=None, box=None):
        """How many feed lines fit above the input box."""
        if cols is None:
            cols, rows = self.size()
        if box is None:
            box = self._input_box(self.detail, cols, self.clock(), self._opts(self.clock()))[0]
        return max(rows - 3 - len(box) - len(self._strip(rows, box)), 1)

    def _strip(self, rows, box):
        """The background agents under the box (agents_strip); the box, picker included, gets the height first."""
        return agents_strip.lines(self.detail.agents(), self.clock(), self._opts(self.clock()), rows - 4 - len(box))

    def _feed_view(self, feed, n):
        """First feed row on screen (feed_scroll.view); reaching the bottom resumes following."""
        top, self._feed_top = feed_scroll.view(self._feed_top, feed, n)
        return top

    def _feed(self, cols):
        """(rows, starts, dropped) for the detail feed at cols (feed_scroll.build), kept while the items are the same
        list (Detail.feed returns a new one after any change) at the same width."""
        dropped, items = self.detail.feed(self.color)
        was, was_dropped, was_cols, built = self._built
        if was is not items or (was_dropped, was_cols) != (dropped, cols):
            built = feed_scroll.build(dropped, items, cols)
            self._built = (items, dropped, cols, built)
        return built

    def _scroll_feed(self, delta):
        feed = self._feed(self.size()[0])
        n = self._feed_rows()
        was = self._feed_top
        self._feed_top = feed_scroll.anchor_at(max(self._feed_view(feed, n) + delta, 0), feed)
        self._feed_view(feed, n)  # at or past the bottom: follow again
        if was is None and self._feed_top is not None:
            self._feed_base = feed[2] + len(feed[1])

    def _new_rows(self, feed):
        """Rows of the lines that arrived since scrolling started, at the current width."""
        return feed_scroll.new_rows(feed, self._feed_base)

    def _step(self, delta):
        vis = self.model.visible()
        refs = [r["ref"] for r in vis]
        if self.detail.ref not in refs:
            return
        i = refs.index(self.detail.ref) + delta
        if 0 <= i < len(vis):
            self.model._sel = refs[i]
            self._open_detail()

    def _k_help(self, k, now):
        if k in ("?", "f1", "esc", "q", "left"):
            self.view = self._back

    # -- plan ---------------------------------------------------------
    def _open_plan(self, origin):
        self._plan_from = origin
        run = self.detail.run if origin == "detail" else self.model.selected()
        if run is None:
            return
        self._plan_run = run
        docs, err = plan_view.fetch(self.p, run["ref"])
        if err:
            self._set_toast(err)
            return
        if not docs:
            self._set_toast("no plan for this run yet")
            return
        self.docs, self._sel = docs, 0
        self.view = "plan_pick"

    def _set_toast(self, text):
        self._toast = (clean(text), self.clock() + TOAST_S)  # error text can come from the server
        self._flash = ("", 0.0)

    def _set_flash(self, text):
        self._flash = (text, self.clock() + FLASH_S)

    def _k_plan_pick(self, k, now):
        if k in ("down", "j"):
            self._sel = min(self._sel + 1, len(self.docs) - 1)
        elif k in ("up", "k"):
            self._sel = max(self._sel - 1, 0)
        elif k in ("esc", "left"):
            self.view = self._plan_from
        elif k == "d":
            self._download()
        elif k == "o":
            return self._browser()
        elif k in ("enter", "right"):
            return self._read()

    def _browser(self):
        url = (self._plan_run or {}).get("url") or ""
        if not url:
            self._set_toast("no browser link for this run")
            return None
        return f"browser:{url}"

    def _download(self):
        paths = plan_view.download(self.root, self._plan_run.get("name", ""), self.docs)
        if not paths:
            self._set_toast("nothing to save")
            return
        folder = Path(paths[0]).parent.name if paths else ""
        n = len(paths)
        self._set_toast(f"✔ saved {n} file{'s' if n != 1 else ''} → {state.DIR_NAME}/runs-tui/plans/{folder}/")

    def _read(self):
        doc = self.docs[self._sel] if 0 <= self._sel < len(self.docs) else None
        paths = plan_view.download(self.root, self._plan_run.get("name", ""), [doc])
        if not paths:
            self._set_toast("this plan entry can't be opened")
            return None
        path = paths[0]
        if plan_view.innomd_path(self.which):
            return f"innomd:{path}"
        if not self._asked_innomd:
            self._asked_innomd, self.view = True, "install"
            return None
        self._start_reader(doc)

    def _start_reader(self, doc):
        self._doc_name = clean(Path(doc.get("path") or "").name)
        self.reader = plan_view.Reader(doc.get("markdown") or "", 1)
        self._fit_reader()
        self.view = "plan_read"

    def _fit_reader(self) -> None:
        """Size the reader to the current terminal (header, two rules and a footer take 4 rows) and clamp its offset."""
        r = self.reader
        r.rows = max(self.size()[1] - 4, 1)
        r.scroll(0)

    def _k_install(self, k, now):
        if k in ("y", "Y"):
            self.view = "plan_pick"
            return "install"
        doc = self.docs[self._sel] if 0 <= self._sel < len(self.docs) else None
        if not isinstance(doc, dict):
            self.view = "plan_pick"
            self._set_toast("this plan entry can't be opened")
            return
        self._start_reader(doc)

    def _k_plan_read(self, k, now):
        self._fit_reader()
        r = self.reader
        if k in ("down", "j"):
            r.scroll(1)
        elif k in ("up", "k"):
            r.scroll(-1)
        elif k in ("pgdn", " "):
            r.page(1)
        elif k == "pgup":
            r.page(-1)
        elif k == "g":
            r.top()
        elif k == "G":
            r.end()
        elif k == "d":
            self._download()
        elif k == "o":
            return self._browser()
        elif k in ("esc", "left"):
            self.view = "plan_pick"

    # -- screen -------------------------------------------------------
    def _opts(self, now):
        o = {"compact": self.compact, "ascii": self.ascii, "color": self.color, "conn": self.conn,
             "spin": int(now * 8)}
        left = self.model.idle_left(now)
        if left is not None and left <= 60:
            o["countdown"] = left
        text, until = self._toast
        if text and now < until:
            o["toast"] = text
        return o

    def frame(self) -> tuple:
        """(screen(), cursor()) from one layout: what the runtime paints."""
        if self.view != "detail":
            return self.screen(), self.cursor()
        cols, rows = self.size()
        return self._detail_screen(cols, rows, self._opts(self.clock()))

    def screen(self) -> list:
        now = self.clock()
        cols, rows = self.size()
        o = self._opts(now)
        v = self.view
        if v == "welcome":
            return plan_view.welcome_lines(cols, o)
        if v == "help":
            return plan_view.help_lines(cols, o)
        if v == "list":
            return runs_render.list_screen(self.model, now, cols, rows, o)
        if v == "new":
            return self._new_screen(cols, rows, o)
        toast = o.get("toast", "")
        rule = "─" * cols
        if v == "detail":
            return self._detail_screen(cols, rows, o)[0]
        name = clean(self._plan_run.get("name", ""))
        if v == "plan_pick":
            out = [f"← ▤ {name} · plan", rule, *plan_view.picker_lines(self.docs, self._sel, cols, o)]
            out += [rule, self._toast_line(toast, PICK_HINTS, o)]
        elif v == "plan_read":
            self._fit_reader()
            r = self.reader
            out = [f"← {self._doc_name} · {name}   {r.percent()}%", rule, *r.lines(cols, self.color), rule,
                   self._toast_line(toast, READ_HINTS, o)]
        else:  # install
            out = ["innomd makes plans easier to read · install it now? "
                   f"({' '.join(plan_view.install_cmd())}) y/N"]
        return [runs_render.clip(x, cols) for x in out]

    def _detail_screen(self, cols, rows, o):
        """The run detail frame and the box cursor as a 1-based (row, col), or None."""
        now = self.clock()
        d = self.detail
        vis = [r["ref"] for r in self.model.visible()]
        pos = vis.index(d.ref) + 1 if d.ref in vis else 0
        self._sync_picker()
        box, cur = self._input_box(d, cols, now, o)
        feed = self._feed(cols)
        n = self._feed_rows(cols, rows, box)
        top = self._feed_view(feed, n)
        body = feed[0][top:top + n]
        clip = runs_render.clip
        out = [clip(d.header(pos, len(vis), o), cols), clip(self._feed_rule(cols, feed, o), cols),
               *[clip(s, cols) for s in body], *[""] * (n - len(body))]  # clip still guards a cell wider than cols
        top = len(out)
        hints = TYPING_HINTS if self.typing else DETAIL_HINTS
        if self.picker is not None:
            hints = self.picker.hints()
        elif d.mode() == "ended" and not self.typing:
            hints = [h for h in DETAIL_HINTS if h[0] != "i"]
        out += [clip(s, cols) for s in (*box, *self._strip(rows, box), runs_render.hints(hints, o))]
        return out, (top + 2 + cur[0], cur[1] + 3) if cur else None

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

    def cursor(self):
        """Where the real cursor sits (1-based row, col), or None to hide it."""
        if self.view == "new":
            return self._new_cursor()
        return self.frame()[1] if self.view == "detail" and self.detail is not None else None

    @staticmethod
    def _toast_line(toast, pairs, o):
        return runs_render._paint(toast, "32", o) if toast else runs_render.hints(pairs, o)
