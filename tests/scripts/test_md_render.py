import builtins
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import cloud_watch  # noqa: E402
import feed_scroll  # noqa: E402
import md_lex  # noqa: E402
import md_render  # noqa: E402
import runs_render  # noqa: E402
from md_render import render  # noqa: E402
from test_run_detail import det  # noqa: E402

ESC = "\x1b"
B, I, U, D, CODE, OFF = "\x1b[1m", "\x1b[3m", "\x1b[4m", "\x1b[2m", "\x1b[94m", "\x1b[0m"


def types(toks):
    return [t["type"] for t in toks]


# -- lexer: blocks --------------------------------------------------------

def test_lex_heading_atx_and_setext():
    toks = md_lex.lex("# One #\n### three\nTwo\n---\nAlso\n===")
    assert [(t["type"], t["depth"]) for t in toks] == [("heading", 1), ("heading", 3), ("heading", 2), ("heading", 1)]
    assert toks[0]["tokens"] == [{"type": "text", "text": "One"}]


def test_lex_paragraph_keeps_line_breaks():
    (p,) = md_lex.lex("one\ntwo")
    assert p["type"] == "paragraph" and types(p["tokens"]) == ["text", "br", "text"]


def test_lex_lists_ordered_unordered_nested_task():
    (ul,) = md_lex.lex("- a\n- b\n  - c\n- [x] done\n- [ ] todo")
    assert ul["type"] == "list" and not ul["ordered"] and len(ul["items"]) == 4
    assert types(ul["items"][1]["tokens"]) == ["paragraph", "list"]
    assert [(it["task"], it["checked"]) for it in ul["items"][2:]] == [(True, True), (True, False)]
    (ol,) = md_lex.lex("3. x\n4. y")
    assert ol["ordered"] and ol["start"] == 3 and len(ol["items"]) == 2
    loose = md_lex.lex("1. x\n\n2. y\n\nafter")
    assert types(loose) == ["list", "paragraph"] and len(loose[0]["items"]) == 2


def test_lex_list_lazy_continuation_and_different_markers_split():
    (ul,) = md_lex.lex("- a\ncontinued")
    assert len(ul["items"]) == 1
    assert types(md_lex.lex("- a\n+ b")) == ["list", "list"]


def test_lex_code_fenced_and_indented():
    toks = md_lex.lex("```py\nx = 1\n\n  y\n```\n\n    raw\n    more")
    assert toks[0] == {"type": "code", "lang": "py", "text": "x = 1\n\n  y"}
    assert toks[1] == {"type": "code", "lang": "", "text": "raw\nmore"}
    (unclosed,) = md_lex.lex("~~~\nopen")
    assert unclosed["text"] == "open"


def test_lex_blockquote_nests_blocks():
    (q,) = md_lex.lex("> # h\n> - a\nlazy")
    assert q["type"] == "blockquote" and types(q["tokens"]) == ["heading", "list"]


def test_lex_table_with_alignment_and_escaped_pipe():
    (t,) = md_lex.lex("| a | b | c |\n|:--|:-:|--:|\n| 1 | x \\| y |\n")
    assert t["type"] == "table" and t["align"] == ["left", "center", "right"]
    assert t["rows"][0][1] == [{"type": "text", "text": "x | y"}] and t["rows"][0][2] == []
    assert types(md_lex.lex("a | b\nnot a delimiter")) == ["paragraph"]


def test_lex_hr():
    assert types(md_lex.lex("para\n\n***\n- - -\n___")) == ["paragraph", "hr", "hr", "hr"]


# -- lexer: inline --------------------------------------------------------

def test_inline_kinds():
    toks = md_lex.inline("**b** *e* _u_ `c` ~~d~~ [t](http://x.y \"T\") <https://a.b> http://q.r/s.")
    kinds = [t["type"] for t in toks if t["type"] != "text"]
    assert kinds == ["strong", "em", "em", "codespan", "del", "link", "link", "link"]
    links = [t for t in toks if t["type"] == "link"]
    assert [l["href"] for l in links] == ["http://x.y", "https://a.b", "http://q.r/s"]
    assert toks[-1] == {"type": "text", "text": "."}  # trailing punctuation is not part of the url


def test_inline_escapes_and_edge_cases():
    assert md_lex.inline(r"\*not\* \`x\`") == [{"type": "text", "text": "*not* `x`"}]
    assert md_lex.inline("snake_case_name") == [{"type": "text", "text": "snake_case_name"}]
    assert md_lex.inline("a * b * c") == [{"type": "text", "text": "a * b * c"}]
    assert md_lex.inline("``a ` b``") == [{"type": "codespan", "text": "a ` b"}]
    assert md_lex.inline("`open") == [{"type": "text", "text": "`open"}]
    (s,) = md_lex.inline("***both***")
    assert s["type"] == "strong" and s["tokens"][0]["type"] == "em"
    (n,) = md_lex.inline("**a *b* c**")
    assert types(n["tokens"]) == ["text", "em", "text"]


# -- renderer -------------------------------------------------------------

def test_render_plain_layout():
    md = "# Head\n\nSome **bold** `code` and [site](https://s.io) and https://u.io\n\n---"
    assert list(render(md, 60, False)) == ["Head", "", "Some bold code and site (https://s.io) and https://u.io",
                                           "", "─" * 60]


def test_render_colour_styles():
    out = render("# H1\n\n## H2\n\n**b** *i* `c` ~~d~~", 40, True)
    assert out[0] == f"{B}{U}H1{OFF}" and out[2] == f"{B}H2{OFF}"
    assert f"{B}b{OFF}" in out[4] and f"{I}i{OFF}" in out[4] and f"{CODE}c{OFF}" in out[4]
    assert "\x1b[9md" in out[4]
    assert not any(ESC in ln for ln in render("# H1\n\n**b** *i* `c`", 40, False))


def test_render_nested_style_reopens_outer():
    (ln,) = render("**a `c` b**", 40, True)
    assert ln == f"{B}a {B}\x1b[94mc{OFF}{B} b{OFF}"


def test_render_lists_bullets_numbers_hanging_indent():
    out = list(render("- alpha beta gamma\n  - inner\n- [x] done\n\n9. nine\n10. ten", 12, False))
    assert out[:3] == ["- alpha beta", "  gamma", "  - inner"]
    assert out[3] == "- [x] done"
    assert out[5:] == [" 9. nine", "10. ten"]


def test_render_blockquote_gutter():
    assert list(render("> quoted\n> more", 40, False)) == ["│ quoted", "│ more"]
    out = render("> quoted", 40, True)
    assert out[0].startswith(f"{D}│ {OFF}")


def test_render_code_block_indented_dim_and_plain_without_pygments(monkeypatch):
    assert list(render("```\nx = 1\n```", 40, False)) == ["  x = 1"]
    assert render("```\nx = 1\n```", 40, True) == (f"  {D}x = 1{OFF}",)
    real = builtins.__import__

    def no_pygments(name, *a, **k):
        if name.startswith("pygments"):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_pygments)
    md_render.render.cache_clear()
    assert render("```python\ndef f(): pass\n```", 40, True) == (f"  {D}def f(): pass{OFF}",)
    md_render.render.cache_clear()


def test_render_table_box_and_alignment():
    out = render("| name | n |\n|---|--:|\n| ab | 7 |", 40, False)
    assert out == ("┌──────┬───┐", "│ name │ n │", "├──────┼───┤", "│ ab   │ 7 │", "└──────┴───┘")
    col = render("| name | n |\n|---|--:|\n| ab | 7 |", 40, True)
    assert f"{B}name{OFF}" in col[1] and col[0].startswith(D)


def test_render_table_shrinks_then_stacks_when_narrow():
    md = "| key | description |\n|---|---|\n| a | a long sentence of words |"
    mid = render(md, 22, False)
    assert all(runs_render.width(l) <= 22 or md_render.cells(l) <= 22 for l in mid) and mid[0].startswith("┌")
    assert len(mid) > 5  # the long cell wrapped inside its column
    narrow = render(md, 12, False)
    assert narrow[0] == "key: a" and narrow[1].startswith("description:")
    assert all(md_render.cells(l) <= 12 for l in narrow)


def test_render_wraps_to_width_with_double_width_chars():
    out = render("漢字漢字漢字 漢字漢字", 8, False)
    assert all(md_render.cells(l) <= 8 for l in out) and len(out) >= 2
    out = render("| 名前 | x |\n|---|---|\n| 漢字 | y |", 40, False)
    assert len({md_render.cells(l) for l in out}) == 1  # every table row the same display width


def test_render_every_row_fits_narrow_widths():
    md = ("# A heading that is long\n\n- item with **bold words** in it\n  1. nested\n\n> quote text here\n\n"
          "```\nsome long code line here\n```\n\n| a | b |\n|---|---|\n| one | two |\n\n---")
    for w in (6, 10, 20):
        for color in (False, True):
            assert all(md_render.cells(l) <= w for l in render(md, w, color)), (w, color)


def test_render_links():
    assert render("[https://a.b](https://a.b)", 40, False) == ("https://a.b",)
    assert render("<mailto:x@y.z>", 40, False) == ("mailto:x@y.z",)
    assert render("![alt](i.png)", 40, False) == ("alt (i.png)",)


def test_doc_feed_line():
    d = md_render.Doc("a\n**b**", False, "⏺ ", "  ")
    assert str(d) == "⏺ a\n  **b**" and d != "⏺ a\n  **b**" and d == md_render.Doc("a\n**b**", False, "⏺ ", "  ")
    assert d != md_render.Doc("a\n**b**", True, "⏺ ", "  ") and hash(d) != hash(str(d))
    assert d.rows(40) == ("⏺ a", "  b")


# -- integration ----------------------------------------------------------

MSG = "Done. **Two** fixes:\n\n- first *thing*\n- second"


def test_run_detail_feed_renders_markdown_styled():
    d, _ = det()
    d.on_event({"id": 200, "kind": "text", "data": {"text": MSG}})
    rows = feed_scroll.build(*d.feed(True), 40)[0]
    i = next(k for k, r in enumerate(rows) if "Done." in r)
    assert rows[i] == f"\x1b[1;36m⏺{OFF} Done. {B}Two{OFF} fixes:"  # the marker in the accent colour
    assert rows[i + 2:i + 4] == [f"  - first {I}thing{OFF}", "  - second"]
    plain = feed_scroll.build(*d.feed(False), 40)[0]
    assert plain[i:i + 4] == ["⏺ Done. Two fixes:", "", "  - first thing", "  - second"]


def test_run_detail_feed_rewraps_markdown_at_each_width_and_keeps_anchor():
    d, _ = det()
    d.on_event({"id": 200, "kind": "text", "data": {"text": "word " * 30}})
    d.on_event({"id": 201, "kind": "tool", "data": {"tool": "Read"}})
    wide, narrow = feed_scroll.build(*d.feed(False), 80), feed_scroll.build(*d.feed(False), 20)
    assert len(narrow[0]) > len(wide[0]) and all(md_render.cells(r) <= 20 for r in narrow[0])
    anchor = feed_scroll.anchor_at(narrow[1][-1], narrow)
    top, _ = feed_scroll.view(anchor, wide, 1)
    assert wide[0][top:top + 2] == ["", "  ⎿ Read"]  # the tool line keeps its blank gap under the message


def test_watch_pane_renders_question_markdown_at_its_width():
    ev = {"kind": "question", "data": {"text": "Pick **one**:\n\n1. a\n2. b"}}
    assert cloud_watch.render(ev, color=False, width=30) == "? Pick one:\n\n  1. a\n  2. b"
    assert f"{B}one{OFF}" in cloud_watch.render(ev, color=True, width=30)
    text = cloud_watch.render({"kind": "text", "data": {"text": "x " * 30}}, color=False, width=20)
    assert all(md_render.cells(l) <= 20 for l in text.split("\n"))
