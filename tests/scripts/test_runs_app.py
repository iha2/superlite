"""T6: runs_app (views, keys, filters, plan, input box) against runs_fake."""
import io
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan_view  # noqa: E402
import runs_app  # noqa: E402
import runs_fake  # noqa: E402
import runs_model  # noqa: E402
import runs_render as rr  # noqa: E402
import runs_tui  # noqa: E402
from test_runs_tui import COLS, Harness, vt_screen  # noqa: E402,F401


T0 = 1_000_000.0


@pytest.fixture
def clock():
    t = [T0]
    return lambda: t[0], t


@pytest.fixture
def fake(clock):
    return runs_fake.FakeFactory(clock=clock[0])


def make(fake, tmp_path, clock, welcomed=True, which=lambda n: None):
    if welcomed and not (tmp_path / ".superlite" / "runs-tui" / "state.json").exists():
        d = tmp_path / ".superlite" / "runs-tui"
        d.mkdir(parents=True, exist_ok=True)
        (d / "state.json").write_text(json.dumps({"welcomed": True}))
    a = runs_app.App(fake, tmp_path, clock[0], lambda: (100, 30))
    a.which = which
    return a


def text(a):
    return "\n".join(a.screen())


def state(tmp_path):
    return json.loads((tmp_path / ".superlite" / "runs-tui" / "state.json").read_text())


def open_run(a, name):
    for _ in range(80):
        if name in a.model.selected()["ref"]:
            break
        a.key("down")
    assert a.key("enter") is None


def test_welcome_once(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock, welcomed=False)
    assert a.view == "welcome"
    assert a.key("x") is None
    assert a.view == "list"
    assert state(tmp_path)["welcomed"] is True
    assert make(fake, tmp_path, clock, welcomed=False).view == "list"


def test_acceptance_flow(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock, welcomed=False)
    assert a.view == "welcome"
    a.key("x")
    assert "swarm-lint" in text(a) and a.conn in ("live", "polling")
    ev = fake.tick(T0)
    a.event(ev)
    assert "★ new" in text(a) and "tick-run-1" in text(a)
    a.key("enter")
    assert a.view == "detail"
    assert "tick-run-1" in a.screen()[0] and "[1/" in a.screen()[0]
    a.key("i")
    for ch in "hello":
        a.key(ch)
    a.key("enter")
    assert ("nudge", "me/tick-run-1", "hello") in fake.calls
    assert "→ queued" in text(a)
    a.key("esc")
    assert a.view == "list"
    assert a.model.selected()["ref"] == "me/tick-run-1"
    a.key("enter")
    a.key("]")
    assert "[2/" in a.screen()[0] and "swarm-lint" in a.screen()[0]


def test_filters_keys(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.key("w")
    assert a.model.filters["needs_you"] and len(a.model.visible()) == 2
    a.key("w")
    a.key("l")
    assert a.model.filters["live"]
    a.key("t")
    assert a.model.filters["window"] == "30d"
    a.key("j")
    a.key("j")
    assert a.model.selected()["name"] == a.model.visible()[2]["name"]
    a.key("k")
    assert a.model.selected()["name"] == a.model.visible()[1]["name"]
    assert state(tmp_path)["filters"]["live"] is True


def test_compact_remembered(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    assert "⠋ running" in text(a)
    a.key("c")
    assert state(tmp_path)["compact"] is True
    assert "⠋ running" not in text(a).split("\n", 1)[1]
    assert make(fake, tmp_path, clock).compact is True


def test_help_question_mark_rules(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.key("?")
    assert a.view == "help"
    a.key("?")
    assert a.view == "list"
    a.key("f1")
    assert a.view == "help"
    a.key("esc")
    open_run(a, "swarm-lint")
    a.key("?")
    assert a.view == "help"
    a.key("esc")
    assert a.view == "detail"
    a.key("i")
    a.key("h")
    a.key("?")
    assert a.view == "detail" and a.editor.buf == "h?"
    a.key("f1")
    assert a.view == "help"


def test_cancel_confirm(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    open_run(a, "swarm-lint")
    a.key("i")
    for ch in "/cancel":
        a.key(ch)
    a.key("enter")
    assert "cancel swarm-lint?" in text(a)
    assert not any(c[0] == "cancel" for c in fake.calls)
    a.key("x")  # any other key keeps it, and is not typed
    assert "kept running" in text(a) and a.editor.buf == ""
    assert not any(c[0] == "cancel" for c in fake.calls)
    a.key("i")
    for ch in "/cancel":
        a.key(ch)
    a.key("enter")
    a.key("y")
    assert ("cancel", "me/swarm-lint") in fake.calls
    assert "cancel sent" in text(a)


def test_plan_toast(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    open_run(a, "cost-report-rework")
    a.key("esc")
    a.key("p")
    assert a.view == "plan_pick"
    a.key("d")
    assert "✔ saved 2 files → .superlite/runs-tui/plans/cost-report-rework/" in text(a)
    assert (tmp_path / ".superlite/runs-tui/plans/cost-report-rework/cost-report-rework.review.md").exists()
    clock[1][0] += 5
    assert "saved 2 files" not in text(a)


def test_plan_innomd_and_fallback(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock, which=lambda n: "/bin/innomd")
    open_run(a, "cost-report-rework")
    a.key("esc")
    a.key("p")
    r = a.key("enter")
    assert r.startswith("innomd:") and r.endswith("cost-report-rework.review.md")
    assert a.view == "plan_pick"
    # missing: ask once
    b = make(fake, tmp_path, clock)
    open_run(b, "cost-report-rework")
    b.key("esc")
    b.key("p")
    assert b.key("enter") is None and b.view == "install"
    assert "install it now" in text(b)
    assert b.key("N") is None and b.view == "plan_read"
    assert "Review" in text(b)
    b.key("esc")
    assert b.view == "plan_pick"
    assert b.key("enter") is None and b.view == "plan_read"  # not asked again
    c = make(fake, tmp_path, clock)
    open_run(c, "cost-report-rework")
    c.key("esc")
    c.key("p")
    c.key("enter")
    assert c.key("y") == "install"
    assert c.view == "plan_pick"
    # plan unavailable -> toast, stay
    d = make(fake, tmp_path, clock)
    d.key("down")
    d.key("p")
    assert d.view == "list"


def test_quit(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    assert a.key("q") == "quit"
    b = make(fake, tmp_path, clock)
    b.key("enter")
    assert b.key("ctrl-c") == "quit"
    c = make(fake, tmp_path, clock, welcomed=False)
    assert c.key("ctrl-c") == "quit"


def test_expired(fake, tmp_path, clock):
    fake.expire()
    a = make(fake, tmp_path, clock)
    assert a.conn == "expired" and "login expired" in text(a)


def test_plan_footers_use_key_map_and_fit(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    open_run(a, "cost-report-rework")
    assert "p/→ plan" in a.screen()[-1] and "/approve" not in a.screen()[-1]  # the box footer lists it
    assert "/approve" in "\n".join(box(a.screen())[0])
    a.key("esc")
    a.key("p")
    assert "o browser" in a.screen()[-1]
    a.key("enter")
    a.key("N")
    last = a.screen()[-1]
    for k in ("↑↓ scroll", "PgUp/PgDn", "g/G", "d download", "o browser", "esc/← back"):
        assert k in last
    assert "space" not in last
    assert all(len(l) <= 100 for l in a.screen() if "\x1b" not in l)
    a.run = a.key("o")
    assert a.run is None or a.run.startswith("browser:") or "browser" in text(a)


# -- colour, navigation, status filter, plan discoverability --

ESC = "\x1b"
SGR = re.compile(r"\x1b\[[0-9;]*m")


def vis(s):
    return SGR.sub("", s)


def colored_harness(tmp_path):
    h = Harness(tmp_path, welcomed=True)
    h.app.color = True
    h.start()
    h.advance(1)
    return h


# -- colour on the integrated screen ----------------------------------------------------------------------

def test_live_screen_has_status_colours_and_fits(tmp_path):
    h = colored_harness(tmp_path)
    scr = "\n".join(h.screen())
    for code in ("36m", "33m", "1;33m"):  # running cyan, waiting yellow, needs-you bold yellow
        assert f"{ESC}[{code}" in scr, code
    h.key(b"t")
    h.key(b"t")  # widen the window so done / failed rows show
    scr = "\n".join(h.screen())
    assert f"{ESC}[32m" in scr and f"{ESC}[31m" in scr, scr  # done green, failed red
    for ln in h.screen():
        assert rr.width(ln) <= COLS and len(vis(ln)) <= COLS, (len(vis(ln)), ln)
    assert "\x1b[7m" in scr  # selected row reverse video
    h.quit()


def test_no_color_has_no_escape_bytes(tmp_path):
    h = Harness(tmp_path, welcomed=True).start()
    h.advance(1)
    assert ESC not in "\n".join(h.screen())
    h.quit()


@pytest.mark.parametrize("view_keys", [[], ["enter"], ["enter", "p"], ["?"]])
def test_every_view_fits_with_color(tmp_path, view_keys):
    fake = runs_fake.FakeFactory(clock=lambda: T0)
    for cols in (30, 52, 100):
        a = runs_app.App(fake, tmp_path, lambda: T0, lambda c=cols: (c, 30))
        a.view, a.color = "list", True
        for k in view_keys:
            if k == "p" and a.view == "detail":
                a.model.select(0)
            a.key(k)
        for ln in a.screen():
            assert len(vis(ln)) <= cols, (cols, view_keys, ln)


def test_width_ignores_ansi_and_fit_keeps_escapes():
    s = f"{ESC}[31mhello world{ESC}[0m"
    assert rr.width(s) == 11
    cut = rr.fit(s, 6)
    assert rr.width(cut) <= 6 and cut.endswith("…") and ESC + "[0m" in cut
    assert vis(rr.clip(s, 4)) == "hell" and rr.clip(s, 4).endswith(rr.RESET)


def test_main_turns_color_on_for_a_tty_only(tmp_path, monkeypatch):
    import term_io
    seen = {}

    class RT:
        def __init__(self, app, *a, **k):
            seen["app"] = app

        def run(self):
            return 0

    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(term_io, "supported", lambda *a: True)
    monkeypatch.setattr(runs_tui, "Runtime", RT)
    monkeypatch.setattr(runs_tui, "_provider", lambda: runs_fake.FakeFactory())
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(sys, "stdout", Tty())
    assert runs_tui.main(["--root", str(tmp_path)]) == 0
    assert seen["app"].color is True
    monkeypatch.setenv("NO_COLOR", "1")
    runs_tui.main(["--root", str(tmp_path)])
    assert seen["app"].color is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    runs_tui.main(["--root", str(tmp_path)])
    assert seen["app"].color is False


def test_colour_map_per_spec():
    assert rr._COLOR["running"] == "36" and rr._COLOR["done"] == "32" and rr._COLOR["failed"] == "31"
    assert rr._COLOR["waiting"] == "33" and rr._COLOR["approve"] == "1;33" and rr._COLOR["queued"] == "2"
    docs = [{"path": "a.md", "kind": "review", "markdown": "x"}]
    assert ESC + "[" in plan_view.picker_lines(docs, 0, 60, {"color": True})[0]
    assert ESC not in plan_view.picker_lines(docs, 0, 60, {})[0]
    assert plan_view.picker_lines(docs, 0, 60, {"color": True})[0].count(ESC) == 2
    assert vis(plan_view.picker_lines(docs, 0, 60, {"color": True})[0]) == plan_view.picker_lines(docs, 0, 60, {})[0]


def test_detail_header_and_footers_coloured(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    a.color = True
    open_run(a, "swarm-lint")
    scr = a.screen()
    assert f"{ESC}[36m" in scr[0] and f"{ESC}[1m" in scr[-1] and f"{ESC}[2m" in scr[-1]
    a.color = False
    assert all(ESC not in l for l in a.screen())


# -- <- / -> ----------------------------------------------------------------------------------------------

def test_arrows_navigate(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    a.key("left")
    assert a.view == "list"
    open_run(a, "cost-report-rework")  # via enter
    assert a.view == "detail"
    a.key("left")
    assert a.view == "list"
    a.key("right")  # list: open the selected run
    assert a.view == "detail"
    a.key("right")  # detail, empty input: plan picker
    assert a.view == "plan_pick"
    a.key("left")
    assert a.view == "detail"
    a.key("right")
    a.key("right")  # picker: read (no innomd -> asks to install, then built-in reader)
    assert a.view == "install"
    a.key("n")
    assert a.view == "plan_read"
    a.key("left")
    assert a.view == "plan_pick"
    a.key("left")
    a.key("?")
    assert a.view == "help"
    a.key("left")
    assert a.view == "detail"


def test_arrows_move_cursor_when_text_typed(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    open_run(a, "swarm-lint")
    a.key("i")
    a.key("h")
    a.key("i")
    a.key("left")
    assert a.view == "detail" and a.editor.buf == "hi"
    a.key("right")
    assert a.view == "detail"


def test_footers_show_arrows(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    assert "→ open" in a.screen()[-1]
    open_run(a, "cost-report-rework")
    assert "←" in a.screen()[-1] and "→" in a.screen()[-1]


# -- status filter ----------------------------------------------------------------------------------------

def test_status_key_cycles_and_combines(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    seen = []
    for _ in range(7):
        a.key("s")
        seen.append(a.model.filters["status"])
    assert seen == ["running", "waiting", "queued", "done", "failed", "cancelled", "all"]
    a.key("s")
    assert {r["status"] for r in a.model.visible()} == {"running"}
    assert "2 of 61" in a.screen()[0], a.screen()[0]
    assert "status: running (s)" in a.screen()[1] and "time: 7d (t)" in a.screen()[1]
    a.key("t")
    a.key("w")  # needs-you with status running: nothing
    assert a.model.visible() == []
    a.key("w")
    assert {r["status"] for r in a.model.visible()} == {"running"}
    assert runs_model.RunsModel(0).filters["status"] == "all"


def test_status_filter_is_remembered_and_validated(tmp_path, clock):
    import json
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    a.key("s")
    assert make(fake, tmp_path, clock).model.filters["status"] == "running"
    p = tmp_path / ".superlite" / "runs-tui" / "state.json"
    p.write_text(json.dumps({"welcomed": True, "filters": {"status": "bogus"}}))
    assert make(fake, tmp_path, clock).model.filters["status"] == "all"


def test_filter_bar_fits_and_highlights():
    m = runs_model.RunsModel(1000.0)
    m.filters["status"] = "failed"
    for cols in (30, 52, 100):
        bar = rr.list_screen(m, 1000.0, cols, 10, {"color": True})[1]
        assert rr.width(bar) <= cols, bar
    bar = rr.list_screen(m, 1000.0, 100, 10, {"color": True})[1]
    assert f"{ESC}[1;33mfailed" in bar
    assert vis(bar) == "filter  time: 7d (t)   status: failed (s)   needs-you: off (w)"


# -- plan discoverability ---------------------------------------------------------------------------------

def test_rows_tag_runs_with_a_plan(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    planned = {r["name"] for r in fake.visible_runs() if r["has_plan"]}
    assert {"cost-report-rework", "migrate-db-index", "swarm-lint"} <= planned and len(planned) >= 3
    rows = {r["name"]: l for r in a.model.visible() for l in a.screen() if f" {r['name'][:12]}" in l}
    for name in ("cost-report-rework", "migrate-db-index", "swarm-lint"):
        assert "▤ plan" in rows[name], rows[name]
    assert "▤ plan" not in rows["fix-login-redirect"]


def test_detail_header_shows_p_plan_only_with_a_plan(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    open_run(a, "swarm-lint")
    assert "p plan" in a.screen()[0]
    a.key("esc")
    open_run(a, "fix-login-redirect")
    assert "p plan" not in a.screen()[0]


def test_p_and_right_on_a_run_without_a_plan_toast(tmp_path, clock):
    fake = runs_fake.FakeFactory(clock=clock[0])
    a = make(fake, tmp_path, clock)
    open_run(a, "fix-login-redirect")
    a.key("p")
    assert a.view == "detail" and "no plan for this run yet" in text(a)
    a._status = ""
    a.key("right")
    assert "no plan for this run yet" in text(a)
    a.key("esc")
    a.key("p")  # list: same toast on the selected run
    assert "no plan for this run yet" in text(a)


def test_help_and_welcome_list_p_and_s():
    for lines in (plan_view.help_lines(100, {}), plan_view.welcome_lines(100, {})):
        t = "\n".join(lines)
        assert "p  read the run's plan" in t and "s  filter by status" in t


# -- input box --



def tw(ln):
    return sum(rr._tw(c) for c in ln)


def box(scr):
    top = next(i for i, ln in enumerate(scr) if ln[:1] in ("╭", "+"))
    bot = next(i for i in range(top + 1, len(scr)) if scr[i][:1] in ("╰", "+"))
    return scr[top:bot + 1], top


def opened(fake, tmp_path, clock, name, cols=100, rows=30):
    a = make(fake, tmp_path, clock)
    a.size = lambda: (cols, rows)
    open_run(a, name)
    return a


def integrated(tmp_path, cols):
    h = Harness(tmp_path, welcomed=True)
    h.app.size = lambda: (cols, 40)
    h.start()
    h.advance(1)
    for _ in range(8):
        if "swarm-lint" in h.app.model.selected()["ref"]:
            break
        h.key(b"\x1b[B")
    h.key(b"\r")
    return h


@pytest.mark.parametrize("cols", [52, 100])
def test_integrated_screen_shows_box_placeholder_and_cursor(tmp_path, cols):
    h = integrated(tmp_path, cols)
    scr = h.screen()
    rows, top = box(scr)
    assert len(rows) == 3 and rows[0].startswith("╭─ nudge ─") and rows[0].endswith("╮"), scr
    assert rows[1].startswith("│ press i to type a nudge") and rows[1].endswith(" │")
    assert rows[2].startswith("╰─ i type · ← back ─") and rows[2].endswith("╯")
    assert "nudge› " not in "\n".join(scr)
    assert all(tw(ln) <= cols for ln in scr), scr
    assert scr[-1].startswith("esc/← back")  # hints keep the last row
    assert h.app.cursor() is None
    # focused: the real cursor sits at the start of the content row; typing replaces the placeholder
    h.key(b"i")
    rows, top = box(h.screen())
    assert rows[1].startswith("│ type a nudge and press ⏎")
    assert rows[2].startswith("╰─ ⏎ send · /approve · /cancel · esc leave ─") and rows[2].endswith("╯")
    assert h.app.cursor() == (top + 2, 3)
    h.key(b"hi")
    rows, top = box(h.screen())
    assert rows[1].startswith("│ hi ") and "type a nudge" not in rows[1]
    assert h.app.cursor() == (top + 2, 5)
    painted = h.out.getvalue()
    assert painted.rstrip().endswith(f"\x1b[{top + 2};5H\x1b[?25h"), painted[-60:]
    g = vt_screen(painted, cols, 40)
    assert g[top + 1].startswith("│ hi"), g
    h.key(b"\x1b")  # out of the box: the cursor goes away
    assert h.app.cursor() is None
    assert h.out.getvalue().rstrip().endswith("\x1b[?25l")
    h.key(b"\x1b")  # back to the list
    h.quit()


@pytest.mark.parametrize("name,title,hold", [
    ("swarm-lint", "nudge", "type a nudge and press ⏎"),
    ("migrate-db-index", "answer", "type your answer and press ⏎"),
    ("cost-report-rework", "approve?", "/approve or type a change"),
])
def test_title_and_placeholder_per_mode(fake, tmp_path, clock, name, title, hold):
    a = opened(fake, tmp_path, clock, name)
    a.key("i")
    rows, _ = box(a.screen())
    assert rows[0].startswith(f"╭─ {title} · typing ─") and hold in rows[1]
    a.color = True
    scr = "\n".join(a.screen())
    assert f"\x1b[1;36m" in scr and f"\x1b[2m{hold}" in scr
    if title != "nudge":
        assert f"\x1b[1;33m{title}" in scr


def test_cancelled_run_box_is_dim_and_has_no_cursor(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.detail.run["status"] = "cancelled"
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ run ended ─") and "type a" not in rows[1]
    assert "cancelled runs are final · start a new run" in rows[1]
    assert a.cursor() is None
    a.color = True
    assert "\x1b[1;36m" not in "\n".join(a.screen()) and "\x1b[2m╭" in "\n".join(a.screen())


@pytest.mark.parametrize("cols", [52, 100])
def test_long_text_wraps_three_rows_then_scrolls(fake, tmp_path, clock, cols):
    a = opened(fake, tmp_path, clock, "swarm-lint", cols)
    w = cols - 4
    a.key("i")
    for ch in "x" * (w + 5):
        a.key(ch)
    rows, top = box(a.screen())
    assert len(rows) == 4 and rows[1] == f"│ {'x' * w} │" and rows[2].startswith("│ xxxxx ")
    assert a.cursor() == (top + 3, 8)
    for i in range(3 * w):
        a.key("a" if i % 2 else "b")
    scr = a.screen()
    rows, top = box(scr)
    assert len(rows) == 5, rows  # three content rows at most
    assert rows[3].rstrip(" │").endswith(("a", "b")) and a.cursor()[0] == top + 4
    assert all(tw(ln) <= cols for ln in scr)
    assert len(scr) <= 30 and scr[-1].startswith("⏎ send")


def test_feed_shrinks_by_the_box(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 100, 30)
    assert len(a.screen()) == 30
    a.key("i")
    for _ in range(100):
        a.key("x")
    assert len(a.screen()) == 30  # taller box, shorter feed, same frame


def test_confirm_renders_in_the_box_and_flash_reports(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 52)
    a.key("i")
    for ch in "/cancel":
        a.key(ch)
    a.key("enter")
    rows, top = box(a.screen())
    inside = " ".join(r[2:-2].strip() for r in rows[1:-1])
    assert "cancel swarm-lint?" in inside and "y cancel" in inside and "N keep" in inside
    assert a.cursor() is None
    a.key("y")
    rows, _ = box(a.screen())
    assert "⊘ cancel sent" in rows[-1]
    clock[1][0] += 3.5  # the flash lasts 3 s
    rows, _ = box(a.screen())
    assert "cancel sent" not in rows[-1] and "i type" in rows[-1]


def test_send_flashes_green_and_errors_red_for_three_seconds(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.color = True
    a.key("i")
    for ch in "go":
        a.key(ch)
    a.key("enter")
    assert "\x1b[32m→ queued" in "\n".join(a.screen())
    a.detail._send = lambda line: (None, "✗ server down")
    a.key("i")
    a.key("x")
    a.key("enter")
    assert "\x1b[31m✗ server down" in "\n".join(a.screen())
    clock[1][0] += 3.1
    assert "server down" not in "\n".join(a.screen())


def test_answer_box_flashes_answered(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    a.key("i")
    for ch in "btree":
        a.key(ch)
    a.key("enter")
    rows, _ = box(a.screen())
    assert "→ answered" in rows[-1]


def test_ascii_and_no_color_boxes(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 52)
    a.ascii = True
    a.key("i")
    scr = a.screen()
    rows, _ = box(scr)
    assert rows[0].startswith("+- nudge - typing -") and rows[0].endswith("+")
    assert rows[1].startswith("| type a nudge and press Enter") and rows[1].endswith(" |")
    assert rows[2].startswith("+- Enter send - /approve - /cancel - esc leave -") and rows[2].endswith("+")
    assert all(ord(c) < 128 for ln in rows for c in ln)
    assert "\x1b" not in "\n".join(scr)  # NO_COLOR: color stays off
    a2 = opened(fake, tmp_path, clock, "swarm-lint", 52)
    assert "\x1b" not in "\n".join(a2.screen())


def test_box_never_wider_than_cols_with_wide_text(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 20)
    a.key("i")
    for ch in "界" * 30:
        a.key(ch)
    scr = a.screen()
    assert all(tw(ln) <= 20 for ln in scr), scr
    assert box(scr)[0][0].endswith("╮")


def test_edit_rows_cursor_inside_rows():
    for n in (0, 1, 7, 8, 9, 30):
        r, cr, cc = rr.edit_rows("y" * n, n, 8)
        assert len(r) <= 3 and 0 <= cr < len(r) and 0 <= cc < 8, (n, r, cr, cc)
    r, cr, cc = rr.edit_rows("abcdefghij", 2, 4)  # cursor moved back into the first row
    assert r[cr][cc] == "c"


def test_status_frame_keeps_payload_fields(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    ref = "me/swarm-lint"
    a.event({"id": 900, "kind": "status", "data": {"ref": ref, "from": "running", "to": "waiting",
                                                   "waiting_on": "plan", "title": "retitled"}})
    run = a.model._runs[ref]
    assert run["status"] == "waiting" and run["waiting_on"] == "plan" and run["title"] == "retitled"
    assert "to" not in run and "from" not in run
    a.event({"id": 901, "kind": "status", "data": {"ref": ref, "to": "running", "updated": T0 + 5}})
    assert a.model._runs[ref]["waiting_on"] is None and a.model._runs[ref]["updated"] == T0 + 5


def test_resize_refits_the_plan_reader(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a.size = lambda: (100, 30)
    a._plan_run = {"name": "swarm-lint"}
    a.docs, a._sel = [{"path": "p/x.md", "markdown": "\n".join(f"line {i}" for i in range(80))}], 0
    a._start_reader(a.docs[0])
    assert len(a.screen()) == 30
    a.key("G")
    a.size = lambda: (100, 12)  # SIGWINCH: the next frame must fit the new terminal
    scr = a.screen()
    assert len(scr) == 12 and a.reader.rows == 8 and scr[0].startswith("← x.md")
    a.key("pgup")
    assert a.reader.off == 54 - 7  # paging uses the new height
    a.size = lambda: (100, 30)
    assert len(a.screen()) == 30 and a.reader.off <= a.reader._max()


def test_poll_waiting_reaches_the_open_detail(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    open_run(a, "swarm-lint")
    assert a.detail.mode() == "nudge"
    row = dict(a.model._runs["me/swarm-lint"], status="waiting", waiting_on="question")
    a.apply_runs([row])
    assert a.detail.run["waiting_on"] == "question" and a.detail.state.get() == "question"
    assert a.detail.mode() == "answer"
    a.apply_runs([dict(row, status="running", waiting_on=None)])
    assert a.detail.mode() == "nudge"
    b = make(fake, tmp_path, clock)
    open_run(b, "swarm-lint")
    b.load_runs([dict(row)])  # a reconnect snapshot
    assert b.detail.mode() == "answer"


def test_run_first_seen_in_a_reload_keeps_its_fields(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    new = dict(fake.visible_runs()[0], ref="me/fresh", name="fresh", title="fetched title", owner_handle="zed",
               url="https://example.invalid/fresh", status="running")
    a.load_runs([new])  # replaces the model without going through refresh()
    a.event({"id": 901, "kind": "status", "data": {"ref": "me/fresh", "to": "done"}})
    run = a.model._runs["me/fresh"]
    assert run["title"] == "fetched title" and run["owner_handle"] == "zed" and run["url"].endswith("/fresh")


def test_plan_reader_headers_clean_the_names(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a._plan_run = {"name": "evil\x1b[2Jrun"}
    a.docs, a._sel = [{"path": "p/a\x1b]0;x\x07.md", "markdown": "hi"}], 0
    a.view = "plan_pick"
    assert "\x1b" not in "\n".join(a.screen())
    a._start_reader(a.docs[0])
    scr = a.screen()
    assert "\x1b" not in "\n".join(scr) and "\x07" not in "\n".join(scr)


def test_plan_fetch_error_toast_is_cleaned(fake, tmp_path, clock, monkeypatch):
    """Regression (Copilot 4923320675): server error text in a toast cannot carry terminal controls."""
    import cloud_client
    e = cloud_client.CloudError("boom\x1b[2J\x1b]0;pwn\x07 down")
    e.status = 500

    def bad(ref):
        raise e
    monkeypatch.setattr(fake, "plan", bad, raising=False)
    a = make(fake, tmp_path, clock)
    a.key("p")
    scr = "\n".join(a.screen())
    assert "plan unavailable: boom" in scr
    assert "\x1b" not in scr and "\x07" not in scr
    open_run(a, a.model.selected()["ref"])
    a.key("p")
    assert "\x1b]0" not in "\n".join(a.screen()) and "\x1b[2J" not in "\n".join(a.screen())


@pytest.mark.parametrize("docs,sel", [(["plans"], 0), ([{"path": "p/x.md", "markdown": "# X"}], 5)])
def test_read_reports_a_bad_plan_entry(fake, tmp_path, clock, docs, sel):
    a = make(fake, tmp_path, clock)
    a._plan_run = {"name": "swarm-lint"}
    a.docs, a._sel, a.view = docs, sel, "plan_pick"
    assert a._read() is None
    assert "can't be opened" in a._toast[0] and a.view == "plan_pick"


def test_install_declined_on_a_bad_entry_does_not_raise(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a._plan_run = {"name": "swarm-lint"}
    a.docs, a._sel, a.view = ["x"], 0, "install"
    a.key("n")
    assert a.view == "plan_pick" and "can't be opened" in a._toast[0]


def test_download_with_nothing_saved_says_so(fake, tmp_path, clock):
    a = make(fake, tmp_path, clock)
    a._plan_run = {"name": "swarm-lint"}
    a.docs = ["x"]
    a._download()
    assert a._toast[0] == "nothing to save" and "//" not in a._toast[0]


# -- detail feed scrolling ----------------------------------------------------------------------------

def scrolled(fake, tmp_path, clock, count=100):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    feed = [f"line {i}" for i in range(count)]
    a.detail.feed = lambda color=False: (0, list(feed))
    return a, feed


def body(a):
    scr = a.screen()
    _, top = box(scr)
    return [ln for ln in scr[2:top] if ln]


def test_feed_follows_the_newest_lines_by_default(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    n = a._feed_rows()
    assert body(a) == feed[-n:] and a.screen()[1] == "─" * 100
    feed.append("line 100")
    assert body(a)[-1] == "line 100"  # following: new lines show at once


def test_feed_scrolls_by_line_and_page_and_clamps(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    n = a._feed_rows()
    a.key("up")
    assert body(a) == feed[-n - 1:-1]
    a.key("down")
    assert body(a) == feed[-n:] and a._feed_top is None
    a.key("down")  # already at the bottom: stays
    assert body(a) == feed[-n:]
    a.key("pgup")
    assert body(a)[0] == feed[len(feed) - n - (n - 1)]
    a.key("pgdn")
    assert body(a) == feed[-n:] and a._feed_top is None
    for _ in range(20):
        a.key("pgup")
    assert body(a) == feed[:n]  # clamped at the top
    a.key("up")
    assert body(a) == feed[:n]
    a.key("end")
    assert body(a) == feed[-n:] and a._feed_top is None
    a.key("home")
    assert body(a) == feed[:n]


def test_short_feed_does_not_scroll(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock, count=3)
    for k in ("up", "pgup", "home"):
        a.key(k)
        assert body(a) == feed and a._feed_top is None


def test_scrolled_view_stays_put_and_counts_new_lines(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    a.key("pgup")
    before = body(a)
    assert "↑ scrolled · End to follow" in a.screen()[1]
    for i in range(12):
        feed.append(f"new {i}")
    assert body(a) == before  # same lines on screen while the feed grows
    assert "↓ 12 new · End to follow" in a.screen()[1]
    feed.append("new 12")
    assert "↓ 13 new" in a.screen()[1] and tw(a.screen()[1]) == 100
    a.key("end")
    assert body(a)[-1] == "new 12" and a.screen()[1] == "─" * 100


def test_scrolling_back_to_the_bottom_resumes_following(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    a.key("up")
    feed.extend(["a", "b"])
    for _ in range(3):
        a.key("down")
    assert a._feed_top is None and body(a)[-1] == "b"
    feed.append("c")
    assert body(a)[-1] == "c" and "End to follow" not in a.screen()[1]


def test_feed_scroll_resets_on_run_switch_and_reopen(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    a.key("pgup")
    assert a._feed_top is not None
    a.key("]")
    assert a._feed_top is None and "End to follow" not in a.screen()[1]
    a.detail.feed = lambda color=False: (0, list(feed))
    a.key("pgup")
    a.key("esc")
    a.key("enter")
    assert a._feed_top is None


def test_scroll_keys_leave_the_input_box_alone(fake, tmp_path, clock):
    a, feed = scrolled(fake, tmp_path, clock)
    a.key("i")
    for ch in "hi Gg":
        a.key(ch)
    assert a.editor.buf == "hi Gg" and a._feed_top is None  # g/G are text here, not top/end
    a.key("up")
    a.key("pgup")
    assert a.editor.buf == "hi Gg" and a._feed_top is not None
    a.key("!")
    assert a.editor.buf == "hi Gg!"


def test_detail_hints_and_help_mention_scrolling(fake, tmp_path, clock):
    a, _ = scrolled(fake, tmp_path, clock)
    assert "↑↓ PgUp/Dn scroll" in a.screen()[-1] and tw(a.screen()[-1]) <= 100
    a.size = lambda: (52, 30)
    assert all(tw(ln) <= 52 for ln in a.screen())
    assert "End  follow" in "\n".join(plan_view.help_lines(100, {}))


def test_long_feed_lines_wrap_to_the_pane(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 40, 30)
    long = "⏺ " + " ".join(f"word{i}" for i in range(30))
    a.detail.feed = lambda color=False: (0, ["first", long, "last"])
    rows = body(a)
    assert rows[0] == "first" and rows[-1] == "last"
    mid = rows[1:-1]
    assert len(mid) > 1 and mid[0].startswith("⏺ word0") and all(r.startswith("  ") for r in mid[1:])
    assert " ".join(r.strip() for r in mid).replace("⏺ ", "") == long[2:]  # nothing cut
    assert all(tw(ln) <= 40 for ln in a.screen())


def test_scroll_and_new_count_use_wrapped_rows(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 40, 30)
    feed = [f"line {i}" for i in range(60)]
    a.detail.feed = lambda color=False: (0, list(feed))
    a.key("up")
    before = body(a)
    feed.append("x" * 100)  # one feed line, three rows at 40 columns
    assert body(a) == before and "↓ 3 new" in a.screen()[1]
    a.key("end")
    assert body(a)[-3:] == ["x" * 40, "x" * 40, "x" * 20]


# -- question picker ----------------------------------------------------------------------------------

PICK_QS = [
    {"header": "Scope", "question": "Which repos should the dashboard cover?", "multi": False, "recommended": 0,
     "options": [{"label": "All repos", "description": "every repo the team touched"}, {"label": "CEDT only"}]},
    {"header": "Charts", "question": "Which charts?", "multi": True,
     "options": [{"label": "Trend"}, {"label": "Severity"}]},
]
MIGRATE = "me/migrate-db-index"


def asking(fake, tmp_path, clock, cols=100, rows=30):
    fake._runs[MIGRATE]["questions"] = PICK_QS
    return opened(fake, tmp_path, clock, "migrate-db-index", cols, rows)


def responds(fake):
    return [c for c in fake.calls if c[0] in ("respond", "nudge")]


def test_picker_replaces_the_box_when_the_run_has_questions(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ answer · 1/2 ─")
    t = "\n".join(rows)
    assert "Scope" in t and "Which repos should the dashboard cover?" in t and "All repos (recommended)" in t
    assert "Other…" in t
    assert "move" in a.screen()[-1] and "type instead" in a.screen()[-1]
    assert a.cursor() is None


def test_picker_sends_the_exact_answer(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    for k in ("enter", " ", "down", " ", "enter"):
        a.key(k)
    assert "1. Scope: All repos" in "\n".join(box(a.screen())[0])
    a.key("enter")
    assert responds(fake) == [("respond", MIGRATE, "1. Scope: All repos\n2. Charts: Trend, Severity")]
    rows, _ = box(a.screen())
    assert "→ answered" in rows[-1] and "1/2" not in rows[0]  # picker gone


def test_picker_other_answer(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    for k in ("down", "down", "enter", *"web", "enter", "enter", "enter"):
        a.key(k)
    assert responds(fake) == [("respond", MIGRATE, "1. Scope: web\n2. Charts: Trend")]


def test_esc_drops_to_the_plain_box_for_this_wait(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    a.key("down")
    a.key("esc")
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ answer · typing ─") and "type your answer" in rows[1]
    for ch in "my own words":
        a.key(ch)
    assert a.editor.buf == "my own words"
    a.key("enter")
    assert responds(fake) == [("respond", MIGRATE, "my own words")]
    assert a.view == "detail"


def test_esc_leaves_the_picker_the_box_and_the_detail(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    a.key("esc")
    a.key("esc")
    a.key("esc")
    assert a.view == "list" and responds(fake) == []


def test_wait_ending_mid_picker_closes_it_and_sends_nothing(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    a.key("enter")  # one question answered in the picker
    a.event({"kind": "status", "data": {"ref": MIGRATE, "to": "running"}})
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ nudge ─")
    a.key("enter")
    assert responds(fake) == []


def test_picker_from_a_live_question_event(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    ref = a.detail.ref
    a.event({"id": 900, "kind": "question", "data": {"ref": ref, "text": "two things", "questions": PICK_QS}})
    a.event({"id": 901, "kind": "status", "data": {"ref": ref, "to": "waiting"}})
    assert box(a.screen())[0][0].startswith("╭─ answer · 1/2 ─")
    assert any("1a  All repos" in ln for ln in a.screen())  # the feed lists the options too


def test_picker_tabs_flip_between_questions(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    rows, _ = box(a.screen())
    assert "Scope" in rows[1] and "Charts" in rows[1] and "Submit" in rows[1]
    a.key("tab")
    assert "Which charts?" in "\n".join(box(a.screen())[0])
    a.key("right")
    t = "\n".join(box(a.screen())[0])
    assert "(unanswered)" in t and a.picker.stage == "submit"
    a.key("enter")  # blocked: nothing answered
    assert responds(fake) == [] and "answer Scope, Charts first" in "\n".join(box(a.screen())[0])
    for k in ("shift-tab", " ", "left", "enter"):
        a.key(k)
    assert a.picker.stage == "submit"
    a.key("enter")
    assert responds(fake) == [("respond", MIGRATE, "1. Scope: All repos\n2. Charts: Trend")]


def test_open_picker_feed_hides_the_raw_questions_block(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    ref = a.detail.ref
    block = "```superlite-questions\n" + json.dumps(PICK_QS) + "\n```"
    a.event({"id": 899, "kind": "text", "data": {"ref": ref, "text": "Two things first.\n" + block}})
    a.event({"id": 900, "kind": "question", "data": {"ref": ref, "text": "Two things first.", "questions": PICK_QS}})
    a.event({"id": 901, "kind": "status", "data": {"ref": ref, "to": "waiting"}})
    scr = "\n".join(a.screen())
    assert "superlite-questions" not in scr and '"header"' not in scr
    assert "(2 questions — answer below)" in scr


def test_no_questions_keeps_the_plain_answer_box(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    rows, _ = box(a.screen())
    assert rows[0].startswith("╭─ answer ─")
    a.key("i")
    for ch in "btree":
        a.key(ch)
    a.key("enter")
    assert responds(fake) == [("respond", MIGRATE, "btree")]


def test_picker_keeps_page_keys_for_the_feed(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    feed = [f"line {i}" for i in range(100)]
    a.detail.feed = lambda color=False: (0, list(feed))
    a.key("down")
    assert a._feed_top is None and a.picker.cur == 1  # ↑↓ belong to the picker
    a.key("pgup")
    assert a._feed_top is not None
    a.key("end")
    assert a._feed_top is None


@pytest.mark.parametrize("cols", [30, 52])
def test_picker_fits_narrow_panes(fake, tmp_path, clock, cols):
    a = asking(fake, tmp_path, clock, cols, 30)
    for stage in ((), ("down", "down", "enter", *"a long free text answer that wraps"), ("esc",)):
        for k in stage:
            a.key(k)
        scr = a.screen()
        assert len(scr) <= 30 and all(tw(ln) <= cols for ln in scr)


def test_picker_shows_on_a_short_terminal(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock, 40, 12)
    scr = a.screen()
    assert len(scr) <= 12 and any("▸" in ln for ln in scr)


def test_help_mentions_the_picker():
    t = "\n".join(plan_view.help_lines(100, {}))
    assert "space" in t and "Other" in t and "Tab" in t and "Submit" in t


def test_evicted_lines_keep_the_scrolled_view_and_the_new_count(fake, tmp_path, clock):
    # at the event cap each arrival evicts the oldest line: the view must not slide and N must still grow
    a = opened(fake, tmp_path, clock, "swarm-lint")
    st = {"dropped": 0, "feed": [f"line {i}" for i in range(100)]}
    a.detail.feed = lambda color=False: (st["dropped"], list(st["feed"]))
    a.key("pgup")
    before = body(a)
    for i in range(100, 105):
        st["feed"] = st["feed"][1:] + [f"line {i}"]
        st["dropped"] += 1
    assert body(a) == before and "↓ 5 new" in a.screen()[1]


def test_evicted_anchor_line_stays_at_the_oldest_line(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    st = {"dropped": 0, "feed": [f"line {i}" for i in range(100)]}
    a.detail.feed = lambda color=False: (st["dropped"], list(st["feed"]))
    a.key("home")
    st["feed"], st["dropped"] = st["feed"][10:] + [f"x{i}" for i in range(10)], 10
    assert body(a)[0] == "line 10" and "↓ 10 new" in a.screen()[1]


def test_resize_keeps_the_scrolled_line_and_invents_no_new_rows(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint", 100, 30)
    feed = [f"{i:02d} " + "y" * 87 for i in range(60)]
    a.detail.feed = lambda color=False: (0, list(feed))
    a.key("pgup")
    first = body(a)[0]
    a.size = lambda: (45, 30)
    scr = a.screen()
    assert "new" not in scr[1] and "End to follow" in scr[1]
    assert body(a)[0][:2] == first[:2]  # the same source line is on top
    a.size = lambda: (100, 30)
    feed.append("z" * 10)
    assert "↓ 1 new" in a.screen()[1]


def test_redraw_does_not_rewrap_seen_lines(fake, tmp_path, clock, monkeypatch):
    a, feed = scrolled(fake, tmp_path, clock)
    a.screen()
    calls = []
    real = runs_app.runs_render.wrap
    monkeypatch.setattr(runs_app.runs_render, "wrap", lambda *x, **k: calls.append(x) or real(*x, **k))
    a.screen()
    assert calls == []
    feed.append("fresh")
    a.screen()
    assert [c[0] for c in calls] == ["fresh"]


# -- feed tool view (v) -------------------------------------------------------------------------------

def tooled(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    d = a.detail
    with d._lock:
        d._events.clear()
    for i in range(60):
        d.on_event({"id": 1000 + 3 * i, "kind": "text", "data": {"text": f"msg {i}"}})
        d.on_event({"id": 1001 + 3 * i, "kind": "tool", "data": {"tool": "Bash", "target": f"a{i}"}})
        d.on_event({"id": 1002 + 3 * i, "kind": "tool", "data": {"tool": "Read", "target": f"b{i}"}})
    return a


def test_v_toggles_one_line_per_tool_and_keeps_the_view(fake, tmp_path, clock):
    a = tooled(fake, tmp_path, clock)
    assert "  ⎿ 2 tool calls (Bash ×1, Read ×1)" in body(a)
    for _ in range(40):
        a.key("up")
    top = body(a)[0]
    a.key("v")
    assert a.editor.buf == "" and a.detail.verbose and a.verbose
    assert "  ⎿ Bash  a59" not in body(a)  # still scrolled: the view did not jump to the bottom
    assert body(a)[0] == top or body(a)[0].startswith("  ⎿") or body(a)[0].startswith("⏺")
    a.key("end")
    assert body(a)[-2:] == ["  ⎿ Bash  a59", "  ⎿ Read  b59"]
    feed = a._feed(100)
    a._feed_top = runs_app.feed_scroll.anchor_at(feed[0].index("  ⎿ Read  b30"), feed)
    a.key("v")  # anchored on a tool line that collapses: the view lands on its summary, not past it
    assert not a.detail.verbose and body(a)[:2] == ["  ⎿ 2 tool calls (Bash ×1, Read ×1)", "⏺ msg 31"]


def test_v_is_text_while_typing_and_listed_in_hints_and_help(fake, tmp_path, clock):
    a = tooled(fake, tmp_path, clock)
    assert "v tools" in a.screen()[-1]
    a.key("i")
    a.key("v")
    assert a.editor.buf == "v" and not a.detail.verbose
    assert "v  tool calls" in "\n".join(plan_view.help_lines(100, {}))


def test_tool_view_carries_to_the_next_run(fake, tmp_path, clock):
    a = tooled(fake, tmp_path, clock)
    a.key("v")
    a.key("esc")
    a.key("enter")
    assert a.detail.verbose


# -- background agents strip ------------------------------------------------------------------------

def _agent_ev(eid, i, state, task):
    import datetime
    when = datetime.datetime.fromtimestamp(T0, datetime.timezone.utc).isoformat()
    return {"id": eid, "kind": "agent", "at": when,
            "data": {"id": i, "state": state, "task": task, "type": "implementer", "tokens": 0}}


def test_agents_strip_sits_under_the_box(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "migrate-db-index")
    before = a._feed_rows()
    for n in range(2):
        a.detail.on_event(_agent_ev(9000 + n, f"a{n}", "start", f"T{n} build"))
    clock[1][0] = T0 + 75
    scr = a.screen()
    rows, top = box(scr)
    under = scr[top + len(rows):top + len(rows) + 2]
    assert "T0 build · implementer · 1m15s" in under[0] and "T1 build" in under[1]
    assert len(scr) == 30 and a._feed_rows() == before - 2
    assert scr[-1] == a.screen()[-1] and "T1 build" not in scr[-1]


def test_agents_strip_yields_to_the_picker(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock, rows=12)
    a.detail.on_event(_agent_ev(9000, "a0", "start", "T0 build"))
    scr = a.screen()
    assert len(scr) == 12 and "T0 build" not in "\n".join(scr)
    assert box(scr)[0][0].startswith("╭─ answer")


def test_failed_run_box_offers_reopen_with_a_cursor(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "cache-warmup")
    assert a.detail.mode() == "reopen"
    a.key("i")
    rows, top = box(a.screen())
    assert rows[0].startswith("╭─ reopen · typing ─") and "type an instruction to reopen this run ⏎" in rows[1]
    assert a.cursor() is not None
    a.color = True
    assert "\x1b[1;36m" in "\n".join(a.screen())


def test_typing_into_a_done_run_reopens_it(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "docs-tools-table")
    a.key("i")
    for ch in "add a row":
        a.key(ch)
    a.key("enter")
    assert ("nudge", a.detail.ref, "add a row") in fake.calls
    assert a._flash[0] == "→ reopened"
    assert a.detail.mode() == "nudge" and a.detail.run["status"] == "queued"
    assert a.model._runs[a.detail.ref]["status"] == "queued"  # the list shows it queued at once


def test_reopen_on_an_older_cloud_flashes_why(fake, tmp_path, clock):
    fake.reopens = False
    a = opened(fake, tmp_path, clock, "cache-warmup")
    a.key("i")
    for ch in "again":
        a.key(ch)
    a.key("enter")
    assert a._flash[0] == "✗ this cloud can't reopen runs yet"
    assert a.detail.mode() == "reopen"



@pytest.mark.parametrize("name,status,foot", [
    ("cache-warmup", None, "⏎ send · esc leave"),
    ("swarm-lint", "cancelled", "← back"),
])
def test_ended_box_footer_drops_approve_and_cancel(fake, tmp_path, clock, name, status, foot):
    a = opened(fake, tmp_path, clock, name)
    if status:
        a.detail.run["status"] = status
    a.key("i")
    rows, _ = box(a.screen())
    assert foot in rows[-1] and "/approve" not in rows[-1] and "/cancel" not in rows[-1]


def test_a_later_wait_with_the_same_questions_gets_the_picker_again(fake, tmp_path, clock):
    a = asking(fake, tmp_path, clock)
    a.key("esc")  # this wait: the plain box
    a.key("esc")
    assert box(a.screen())[0][0].startswith("╭─ answer ─")
    ref = a.detail.ref
    a.event({"id": 950, "kind": "status", "data": {"ref": ref, "to": "running"}})
    a.event({"id": 951, "kind": "question", "data": {"ref": ref, "text": "again", "questions": PICK_QS}})
    a.event({"id": 952, "kind": "status", "data": {"ref": ref, "to": "waiting"}})
    assert box(a.screen())[0][0].startswith("╭─ answer · 1/2 ─")


# -- cost of a scroll key --------------------------------------------------------------------------------

def test_scroll_keys_lay_out_nothing_and_build_one_frame_per_draw(fake, tmp_path, clock, monkeypatch):
    a = tooled(fake, tmp_path, clock)
    rt = runs_tui.Runtime(a, fake, out=io.StringIO(), raw_factory=lambda: None, root=tmp_path)
    rt.draw()
    calls = {"layout": 0, "agents": 0, "build": 0, "frame": 0}

    def count(obj, name, key):
        real = getattr(obj, name)

        def wrapped(*x, **k):
            calls[key] += 1
            return real(*x, **k)
        monkeypatch.setattr(obj, name, wrapped)
    count(runs_app.run_detail.feed_layout, "layout", "layout")
    count(runs_app.agents_strip, "agents", "agents")
    count(runs_app.feed_scroll, "build", "build")
    count(a, "_detail_screen", "frame")
    for _ in range(10):
        rt._handle_key("\x1b[A", 0.0)
        rt.draw()
    assert calls == {"layout": 0, "agents": 0, "build": 0, "frame": 10}
    a.detail.on_event({"id": 5000, "kind": "text", "data": {"text": "fresh"}})
    rt._handle_key("\x1b[F", 0.0)
    rt.draw()
    assert calls["layout"] == 1 and calls["build"] == 1 and "fresh" in text(a)


def test_a_one_row_scroll_measures_only_the_new_rows(fake, tmp_path, clock):
    a = tooled(fake, tmp_path, clock)
    a.key("up")
    a.screen()
    was = rr.clip.cache_info().misses
    a.key("up")
    a.screen()
    assert rr.clip.cache_info().misses - was <= 2  # of about 25 rows on screen


def test_wrapped_feed_cache_follows_a_resize(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.detail.on_event({"id": 5000, "kind": "text", "data": {"text": "word " * 60}})
    wide = len(a._feed(100)[0])
    assert len(a._feed(40)[0]) > wide and len(a._feed(100)[0]) == wide


def test_frame_matches_screen_and_cursor(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    for k in ("h", "i"):
        a.key(k)
    assert a.frame() == (a.screen(), a.cursor()) and a.cursor() is not None
    a.detail.run["status"] = "cancelled"
    assert a.frame() == (a.screen(), None) and a.cursor() is None
    a.view = "list"
    assert a.frame() == (a.screen(), None)


def test_agent_strip_time_keeps_ticking_on_a_cached_feed(fake, tmp_path, clock):
    a = opened(fake, tmp_path, clock, "swarm-lint")
    a.detail.run["status"] = "running"
    a.detail.on_event({"id": 5000, "kind": "agent", "at": T0, "data": {"id": "a", "state": "start", "task": "Tick"}})
    clock[1][0] = T0 + 5
    first = next(ln for ln in a.screen() if "Tick" in ln)
    clock[1][0] = T0 + 9
    assert "5s" in first and "9s" in next(ln for ln in a.screen() if "Tick" in ln)
