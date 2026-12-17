import re
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import runs_model  # noqa: E402
import runs_render as rr  # noqa: E402

NOW = 1000.0
ESC = "\x1b"


def W(s):
    return rr.width(s)


def run(ref, status="running", **kw):
    d = {"name": f"run-{ref}", "ref": ref, "status": status, "waiting_on": None, "title": "T " + ref,
         "doing": "editing files", "step": "2/5", "updated": NOW - 12, "access": "write",
         "owner_handle": "me", "started_by": "me", "url": "", "given": False, "shared": False}
    d.update(kw)
    return d


def model(runs, now=NOW):
    m = runs_model.RunsModel(now)
    m.load(runs, now)
    return m


MIX = [
    run("a", "running"),
    run("b", "waiting", waiting_on="plan", updated=NOW - 100),
    run("c", "waiting", waiting_on="question", doing="Which db?", updated=NOW - 200),
    run("d", "succeeded", updated=NOW - 300),
    run("e", "failed", updated=NOW - 4000),
    run("f", "cancelled", updated=NOW - 90000 + 80000),
    run("g", "queued", given=True, shared=True, updated=NOW - 5),
]


def test_status_labels():
    L = lambda s, **kw: rr.status_label(run("x", s, **kw), {})
    assert L("running") == "⠋ running"
    assert L("waiting", waiting_on="plan") == "▤ approve?"
    assert L("waiting", waiting_on="question") == "? answer?"
    assert L("succeeded") == "✔ done" and L("done") == "✔ done"
    assert L("failed") == "✘ failed"
    assert L("cancelled") == "⊘ cancelled"
    assert L("queued") == "◌ queued"
    assert L("waiting") == "⏸ waiting"
    assert rr.status_label(run("x"), {"spin": 1}) != rr.status_label(run("x"), {"spin": 0})


def test_compact():
    assert rr.status_label(run("x", "waiting", waiting_on="plan"), {"compact": True}) == "▤"
    assert rr.status_label(run("x"), {"compact": True}) == "⠋"


def test_ascii():
    L = lambda s, **kw: rr.status_label(run("x", s, **kw), {"ascii": True})
    assert L("waiting", waiting_on="plan") == "P approve?"
    assert L("waiting", waiting_on="question") == "? answer?"
    assert L("running") == "* running"
    assert L("queued") == ". queued" and L("done") == "+ done" and L("failed") == "x failed"
    assert L("cancelled") == "- cancelled" and L("waiting") == "| waiting"
    out = "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {"ascii": True, "conn": "live"}))
    assert all(ord(c) < 128 for c in out)


def test_needs_you_text():
    out = "\n".join(rr.list_screen(model(MIX), NOW, 120, 20, {}))
    assert "plan ready — press p to read it" in out
    assert 'asks: "Which db?"' in out
    assert "★ new" not in out


def test_header():
    m = model(MIX)
    h = rr.list_screen(m, NOW, 120, 20, {"conn": "live"})[0]
    assert h.startswith("superlite runs · 7d · 7 of 7")
    assert "⠋ 1 running" in h and "⏸ 2 waiting" in h and "✔ 1 done" in h and "✘ 1 failed" in h
    assert h.endswith("● live")
    for conn, word in (("polling", "polling"), ("disconnected", "disconnected"),
                       ("expired", "login expired"), ("nologin", "login")):
        assert word in rr.list_screen(m, NOW, 120, 20, {"conn": conn})[0]


def test_footer_help():
    for cols in (30, 60, 100):
        f = rr.list_screen(model(MIX), NOW, cols, 20, {})[-1]
        assert "? help" in f
    assert "q quit" in rr.list_screen(model(MIX), NOW, 100, 20, {})[-1]


def test_narrow_order():
    m = model([run("g", "running", given=True, shared=True)])
    row = lambda cols: rr.list_screen(m, NOW, cols, 10, {})[2]
    wide = row(100)
    assert "▰▰▱▱▱" in wide and "⇄ given" in wide and "editing files" in wide
    r69 = row(69)
    assert "▰" not in r69 and "⇄ given" in r69 and "editing" in r69
    r59 = row(59)
    assert "⇄" not in r59 and "editing" in r59
    r49 = row(49)
    assert "editing" not in r49 and "running" in r49 and "run-g" in r49
    r39 = row(39)
    assert "run-g" in r39 and "12s ago" in r39 and "running" not in r39 and "⠋" in r39
    assert "12s ago" in wide


def test_marks_and_age():
    m = model([run("a")])
    m.apply({"ref": "n", "name": "fresh", "status": "running", "updated": NOW}, NOW)
    out = "\n".join(rr.list_screen(m, NOW, 100, 10, {}))
    assert "★ new" in out
    assert "12s ago" in out
    m2 = model([run("a", updated=NOW - 150), run("b", updated=NOW - 7300), run("c", updated=NOW - 3 * 86400)])
    out2 = "\n".join(rr.list_screen(m2, NOW, 100, 10, {}))
    assert "2m ago" in out2 and "2h ago" in out2 and "3d ago" in out2


@pytest.mark.parametrize("cols", [30, 39, 60, 69, 100])
@pytest.mark.parametrize("opts", [{}, {"compact": True}, {"ascii": True}, {"color": True},
                                   {"conn": "expired", "toast": "✔ saved 3 files → .superlite/runs-tui/plans/x/"},
                                   {"countdown": 42, "conn": "polling"}])
def test_no_line_exceeds_cols(cols, opts):
    runs = MIX + [run("w", "running", name="日本語のとても長い名前" * 3, doing="★★★ ambiguous ★★★ " * 5)]
    m = model(runs)
    m.apply({"ref": "z", "name": "newbie", "status": "running", "updated": NOW}, NOW)
    for rows in (6, 20):
        lines = rr.list_screen(m, NOW, cols, rows, opts)
        assert len(lines) <= rows
        for l in lines:
            assert W(re.sub(r"\x1b\[[0-9;]*m", "", l)) <= cols, (cols, l)


def test_no_color_no_escapes():
    for opts in ({}, {"compact": True}, {"conn": "live", "toast": "hi"}, {"countdown": 3}):
        assert ESC not in "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, opts))
    assert ESC in "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {"color": True}))


def test_every_status_has_word():
    out = "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {}))
    for w in ("running", "approve?", "answer?", "done", "failed", "cancelled", "queued"):
        assert w in out
    c = "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {"compact": True}))
    assert "approve?" not in c and "▤" in c


def test_empty():
    m = model([])
    out = rr.list_screen(m, NOW, 100, 10, {})
    assert "◌ no live runs in the last 7d · t widen time · l show ended" in "\n".join(out)
    m.filters["window"] = "1d"
    assert "◌ no live runs in the last day · t widen time · l show ended" in "\n".join(
        rr.list_screen(m, NOW, 100, 10, {}))
    assert len(rr.list_screen(m, NOW, 100, 10, {})) == 10


def test_expired_line():
    out = "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {"conn": "expired"}))
    assert "⚿ login expired · run /superlite:factory login" in out


def test_countdown():
    out = rr.list_screen(model(MIX), NOW, 100, 20, {"countdown": 42})
    assert "◷ closing in 42s · any key keeps it open" in "\n".join(out)
    assert "◷" not in "\n".join(rr.list_screen(model(MIX), NOW, 100, 20, {}))


def test_selection_and_scroll():
    runs = [run(str(i), updated=NOW - i) for i in range(30)]
    m = model(runs)
    for _ in range(20):
        m.select(1)
    lines = rr.list_screen(m, NOW, 100, 10, {})
    assert len(lines) == 10
    sel = [l for l in lines if l.startswith("▸")]
    assert len(sel) == 1 and "run-20" in sel[0]
    assert sum(1 for l in rr.list_screen(m, NOW, 100, 10, {"color": True}) if l.startswith(ESC + "[7m")) == 1


def test_width_helper():
    assert W("abc") == 3 and W("日本") == 4 and W("★") == 2 and W("é") == 1


def test_footer_names_the_one_key_map():
    import re
    f = rr.list_screen(model(MIX), NOW, 140, 20, {})[-1]
    for k in ("↑↓/j k move", "⏎/→ open", "p plan", "t time", "l live", "w needs-you", "c compact",
              "r refresh", "? help", "q quit"):
        assert k in f
    assert not re.search(r"\b[fna] (filter|needs|nudge|answer)", f)
    for cols in (30, 60, 100):
        for l in rr.list_screen(model(MIX), NOW, cols, 20, {}):
            assert rr.width(l) <= cols
    assert all(ord(c) < 128 for c in rr.list_screen(model(MIX), NOW, 140, 20, {"ascii": True})[-1])


def test_selected_marker_without_color_and_words():
    ls = rr.list_screen(model(MIX), NOW, 100, 20, {"color": False})
    assert sum(l.startswith("▸ ") for l in ls[1:-1]) == 1
    for r in MIX:
        assert rr.status_label(r, {}).split()[-1].isalpha() or "?" in rr.status_label(r, {})


# -- ported from the proto-4 / proto-5 render tests ---------------------------------------------------------

SGR = re.compile(r"\[[0-9;]*m")


def vis(s):
    return SGR.sub("", s)


def test_width_ignores_ansi_and_fit_keeps_escapes():
    s = f"{ESC}[31mhello world{ESC}[0m"
    assert rr.width(s) == 11
    cut = rr.fit(s, 6)
    assert rr.width(cut) <= 6 and cut.endswith("…") and ESC + "[0m" in cut
    assert vis(rr.clip(s, 4)) == "hell" and rr.clip(s, 4).endswith(rr.RESET)


def test_colour_map_per_spec():
    assert rr._COLOR["running"] == "36" and rr._COLOR["done"] == "32" and rr._COLOR["failed"] == "31"
    assert rr._COLOR["waiting"] == "33" and rr._COLOR["approve"] == "1;33" and rr._COLOR["queued"] == "2"


def test_filter_bar_fits_and_highlights():
    m = runs_model.RunsModel(1000.0)
    m.filters["status"] = "failed"
    for cols in (30, 52, 100):
        bar = rr.list_screen(m, 1000.0, cols, 10, {"color": True})[1]
        assert rr.width(bar) <= cols, bar
    bar = rr.list_screen(m, 1000.0, 100, 10, {"color": True})[1]
    assert f"{ESC}[1;33mfailed" in bar
    assert vis(bar) == "filter  time: 7d (t)   status: failed (s)   needs-you: off (w)"


def test_edit_rows_cursor_inside_rows():
    for n in (0, 1, 7, 8, 9, 30):
        r, cr, cc = rr.edit_rows("y" * n, n, 8)
        assert len(r) <= 3 and 0 <= cr < len(r) and 0 <= cc < 8, (n, r, cr, cc)
    r, cr, cc = rr.edit_rows("abcdefghij", 2, 4)
    assert r[cr][cc] == "c"


def test_header_keeps_the_connection_state_when_narrow():
    """F-FR-6: the connection label survives every width; the title is cut instead."""
    m = model(MIX)
    assert "◐ polling" in rr.list_screen(m, NOW, 120, 20, {"conn": "polling"})[0]
    assert "○ disconnected" in rr.list_screen(m, NOW, 120, 20, {"conn": "disconnected"})[0]
    for conn, tag in (("live", "● live"), ("polling", "◐ polling"), ("disconnected", "○ disconnected"),
                      ("expired", "⚿ login expired")):
        for cols in (16, 24, 30, 40, 52, 70):
            h = rr.list_screen(m, NOW, cols, 20, {"conn": conn})[0]
            assert rr.width(h) <= cols and (tag in h or cols < rr.width(tag) + 2), (cols, h)
        h = rr.list_screen(m, NOW, 30, 20, {"conn": conn, "color": True, "ascii": True})[0]
        assert rr.width(rr.strip(h)) <= 30


def test_row_strips_control_chars_from_name_and_doing():
    r = run("a", name=f"n{ESC}[2Jx", doing=f"d{ESC}]0;t\x07y")
    out = "\n".join(rr.list_screen(model([r]), NOW, 100, 20, {"conn": "live"}))
    assert ESC not in out and "\x07" not in out


# -- wrap ---------------------------------------------------------------------------------------------

def test_wrap_short_line_is_one_row():
    assert rr.wrap("hello", 10) == ["hello"]
    assert rr.wrap("", 10) == [""]


def test_wrap_breaks_at_words_with_an_indent():
    rows = rr.wrap("⏺ alpha beta gamma delta", 12, "  ")
    assert rows == ["⏺ alpha beta", "  gamma", "  delta"]
    assert all(rr.width(r) <= 12 for r in rows)


def test_wrap_hard_breaks_a_long_word():
    assert rr.wrap("abcdefghij", 4) == ["abcd", "efgh", "ij"]
    assert rr.wrap("abcdefghij", 4, "  ") == ["abcd", "  ef", "  gh", "  ij"]


def test_wrap_counts_wide_chars_and_keeps_every_char():
    rows = rr.wrap("日本語のテキスト", 5)
    assert all(sum(rr._tw(c) for c in r) <= 5 for r in rows)
    assert "".join(rows) == "日本語のテキスト"


def test_wrap_is_ansi_aware_and_reopens_the_style():
    s = "\x1b[1mbold words here\x1b[0m plain"
    rows = rr.wrap(s, 6)
    assert [rr.strip(r) for r in rows] == ["bold", "words", "here", "plain"]
    assert rows[0].startswith("\x1b[1m") and rows[0].endswith(rr.RESET)
    assert rows[1].startswith("\x1b[1m") and rows[1].endswith(rr.RESET)  # style carried to the next row
    assert not rows[3].startswith("\x1b[1m")  # reset before the break: plain row


def test_wrap_indent_wider_than_the_row_is_dropped():
    assert rr.wrap("abcdef", 2, "    ") == ["ab", "cd", "ef"]
