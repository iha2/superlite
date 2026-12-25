import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
import plan_view  # noqa: E402
from cloud_client import CloudError  # noqa: E402

DOCS = [
    {"path": "docs/plans/2026-12-13-x.review.md", "kind": "review", "markdown": "# R\nbody\n" + "x" * 4200},
    {"path": "docs/plans/x.feature.md", "kind": "feature", "markdown": "# F"},
    {"path": "plan.json", "kind": "machine", "markdown": "{}"},
]
ESC = "\x1b"


class P:
    def __init__(self, result=None, exc=None):
        self.result, self.exc = result, exc

    def plan(self, ref):
        if self.exc:
            raise self.exc
        return self.result


def err(status):
    e = CloudError("x")
    e.status = status
    return e


def test_fetch_ok():
    assert plan_view.fetch(P(DOCS), "r1") == (DOCS, None)


def test_fetch_errors():
    newer = "plan view needs a newer superlite-cloud"
    assert plan_view.fetch(object(), "r") == (None, newer)
    assert plan_view.fetch(P(exc=err(404)), "r") == (None, newer)
    assert plan_view.fetch(P(exc=err(401)), "r") == (None, "⚿ login expired · run /superlite:factory login")
    d, m = plan_view.fetch(P(exc=err(500)), "r")
    assert d is None and m
    d, m = plan_view.fetch(P(exc=err(None)), "r")
    assert d is None and m


def test_download(tmp_path):
    paths = plan_view.download(tmp_path, "run-1", DOCS)
    assert len(paths) == 3
    base = tmp_path / ".superlite/runs-tui/plans/run-1"
    for p in paths:
        assert Path(p).parent == base
        assert Path(p).is_file()
    assert Path(paths[1]).read_text() == "# F"
    assert Path(paths[0]).name == "2026-12-13-x.review.md"


def test_names_never_escape(tmp_path):
    evil = [
        {"path": "../../etc/passwd", "kind": "review", "markdown": "a"},
        {"path": "..", "kind": "review", "markdown": "b"},
        {"path": "/abs/../../x.md", "kind": "review", "markdown": "c"},
        {"path": "a\\..\\b.md", "kind": "review", "markdown": "d"},
        {"path": "x.md", "kind": "review", "markdown": "e"},
        {"path": "other/x.md", "kind": "review", "markdown": "f"},
    ]
    paths = plan_view.download(tmp_path, "../evil/run", evil)
    base = (tmp_path / ".superlite/runs-tui/plans/evil-run").resolve()
    assert base.is_dir()
    assert len(set(paths)) == 6
    for p in paths:
        r = Path(p).resolve()
        assert r.parent == base
        assert re.fullmatch(r"[A-Za-z0-9._-]+", r.name) and not r.name.startswith(".")
    assert {p.relative_to(tmp_path).parts[:3] for p in tmp_path.rglob("*") if p.is_file()} == {
        (".superlite", "runs-tui", "plans")}
    plan_view.download(tmp_path, "", evil[:1])
    plan_view.download(tmp_path, "..", evil[:1])
    assert not (tmp_path.parent / "evil").exists()


def test_overwrite(tmp_path):
    plan_view.download(tmp_path, "r", [{"path": "a.md", "kind": "review", "markdown": "old"}])
    p = plan_view.download(tmp_path, "r", [{"path": "a.md", "kind": "review", "markdown": "new"}])
    assert Path(p[0]).read_text() == "new"
    assert len(list(Path(p[0]).parent.iterdir())) == 1


def test_install_cmd_pinned():
    assert plan_view.install_cmd() == ["uv", "tool", "install", "innomd==0.5.1"]
    assert plan_view.innomd_cmd("/t/a.md") == ["innomd", "-W", "/t/a.md"]


def test_innomd_missing():
    assert plan_view.innomd_path(which=lambda n: None) is None
    assert plan_view.innomd_path(which=lambda n: "/bin/" + n) == "/bin/innomd"


MD = "\n".join(["# Title"] + [f"line {i}" for i in range(1, 49)] + ["```", "code", "```"])  # 53 rendered rows


def test_reader_paging():
    r = plan_view.Reader(MD, 10)
    assert r.lines(80, False)[0] == "Title"  # rendered markdown: no # marks
    assert len(r.lines(80, False)) == 10
    assert r.percent() == 0
    r.scroll(2)
    assert r.lines(80, False)[0] == "line 1"
    r.page(1)
    assert r.lines(80, False)[0] == "line 10"
    r.end()
    assert r.percent() == 100
    assert r.lines(80, False)[-1] == "  code"
    r.top()
    assert r.lines(80, False)[0] == "Title"
    r.page(-1)
    assert r.percent() == 0


def test_reader_scrolls_rendered_rows_at_the_pane_width():
    r = plan_view.Reader("word " * 40, 3)
    assert len(r.lines(20, False)) == 3
    assert r._n == 10 and all(len(l) <= 20 for l in r.lines(20, False))  # 40 words, four to a row
    r.end()
    assert r.percent() == 100 and r.off == 7


def test_reader_bounds():
    r = plan_view.Reader(MD, 10)
    r.scroll(-5)
    assert r.percent() == 0
    r.scroll(10_000)
    assert r.percent() == 100 and len(r.lines(80, False)) == 10
    r.page(50)
    assert r.percent() == 100
    s = plan_view.Reader("a\nb", 10)
    s.scroll(3)
    s.end()
    assert s.percent() == 100 and s.lines(80, False) == ["a", "b"]
    e = plan_view.Reader("", 5)
    e.page(1)
    assert e.lines(80, False) == [""] or e.lines(80, False) == []
    assert plan_view.Reader(MD, 0).lines(80, False) == []


def test_reader_color():
    r = plan_view.Reader(MD, 60)
    plain = "\n".join(r.lines(80, False))
    assert ESC not in plain
    col = r.lines(80, True)
    assert col[0] == "\x1b[1m\x1b[4mTitle\x1b[0m"  # h1 bold and underlined
    assert any("\x1b[2mcode" in l for l in col)  # code block dim
    assert all(len(l) <= 80 for l in plan_view.Reader("x" * 200, 5).lines(80, False))


def test_picker():
    ls = plan_view.picker_lines(DOCS, 0, 100, {})
    assert ls[0].startswith("▸ ▤ review")
    assert ls[0].endswith("4.1 KB")
    assert "docs/plans/2026-12-13-x.review.md" in ls[0]
    assert ls[1].startswith("  ◇ feature")
    assert ls[2].startswith("  ⚙ machine") and ls[2].endswith("2 B")
    assert plan_view.picker_lines(DOCS, 1, 100, {})[1].startswith("▸")
    narrow = plan_view.picker_lines(DOCS, 0, 40, {})
    assert all(len(l) <= 40 for l in narrow) and "…" in narrow[0]
    a = plan_view.picker_lines(DOCS, 0, 100, {"ascii": True})
    assert all(ord(c) < 128 for l in a for c in l)


def test_help_lists_close_paths():
    text = "\n".join(plan_view.help_lines(100, {}))
    for w in ("LIST", "RUN", "PLAN", "STATUS", "MARKS", "CONNECTION", "CLOSES WHEN",
              "q", "runs_tui close", "session ends", "idle 20m", "auto off",
              "running", "approve?", "answer?"):
        assert w in text
    assert ESC not in text
    assert all(len(l) <= 40 for l in plan_view.help_lines(40, {}))
    assert all(ord(c) < 128 for l in plan_view.help_lines(100, {"ascii": True}) for c in l)


def test_help_connection_legend_matches_the_header():
    """F-FR-6: the legend uses the header's connection labels (runs_render)."""
    import runs_model, runs_render
    text = "\n".join(plan_view.help_lines(100, {}))
    for conn in ("live", "polling", "disconnected", "expired"):
        tag = runs_render.list_screen(runs_model.RunsModel(0), 0, 120, 10, {"conn": conn})[0].rsplit("   ", 1)[-1]
        assert tag in text, tag
    assert "◌ polling" not in text


def test_welcome():
    ls = plan_view.welcome_lines(80, {})
    text = "\n".join(ls)
    assert "?" in text and "q" in text
    assert all(len(l) <= 80 for l in ls)
    assert ESC not in text
    assert all(ord(c) < 128 for l in plan_view.welcome_lines(80, {"ascii": True}) for c in l)


def test_help_and_welcome_use_the_one_key_map():
    import re
    text = "\n".join(plan_view.help_lines(100, {}))
    for k in ("↑↓/j k", "p  plan", "t  time window", "w  needs-you", "r  refresh", "F1", "/approve",
              "/cancel", "PgUp PgDn", "g/G", "d  download", "o  browser"):
        assert k in text
    assert not re.search(r"\b(f|n|a|x|y)  (filter|nudge|answer|approve|cancel)", text)
    assert "F1" in "\n".join(plan_view.welcome_lines(80, {}))


def test_reader_and_picker_strip_escapes_keep_newlines():
    r = plan_view.Reader(f"# a{ESC}[2Jb\nline2", 5)
    assert r.lines(80, False) == ["a[2Jb", "", "line2"]
    docs = [{"path": f"p{ESC}]0;x\x07.md", "kind": f"re{ESC}[2Jv", "markdown": "m"}]
    assert ESC not in "".join(plan_view.picker_lines(docs, 0, 80, {}))


def test_download_leaves_source_unchanged(tmp_path):
    (p,) = plan_view.download(tmp_path, "r", [{"path": "a.md", "markdown": f"x{ESC}[1m"}])
    assert Path(p).read_text() == f"x{ESC}[1m"


def test_newer_message_has_no_unreachable_action():
    assert "open in browser" not in plan_view.NEWER


def test_fetch_drops_non_dict_entries():
    assert plan_view.fetch(P(["plans", DOCS[1], 3]), "r") == ([DOCS[1]], None)
    assert plan_view.fetch(P({"plans": [DOCS[1]]}), "r") == ([DOCS[1]], None)
    assert plan_view.fetch(P({"plans": "x"}), "r") == ([], None)


def test_picker_skips_str_entry():
    ls = plan_view.picker_lines(["plans", DOCS[1]], 1, 100, {})
    assert len(ls) == 1 and ls[0].startswith("▸") and "x.feature.md" in ls[0]


def test_download_skips_non_dict(tmp_path):
    paths = plan_view.download(tmp_path, "run-1", ["plans", DOCS[1]])
    assert [Path(p).read_text() for p in paths] == ["# F"]


@pytest.mark.parametrize("body", [{"plans": 7}, {"plans": True}, 7, "text"])
def test_fetch_non_list_plans_give_empty(body):
    assert plan_view.fetch(P(body), "r") == ([], None)


def test_fetch_accepts_a_tuple_of_docs():
    assert plan_view.fetch(P((DOCS[1],)), "r") == ([DOCS[1]], None)


class _NoFiles:
    """A plan gate that adds no plan file (the plan files were in the base): the cloud lists none."""
    def __init__(self, plan):
        self._plan = plan

    def plan(self, ref):
        return []

    def task(self, ref):
        return {"status": "waiting", "waiting_on": "plan", "plan": self._plan}


def test_fetch_falls_back_to_the_plan_message():
    docs, err = plan_view.fetch(_NoFiles("Yes, that's the plan. Six tasks..."), "r1")
    assert err is None
    assert docs == [{"path": "plan message", "markdown": "Yes, that's the plan. Six tasks...", "kind": "plan"}]


def test_fetch_no_files_and_no_plan_message_is_empty():
    assert plan_view.fetch(_NoFiles(None), "r1") == ([], None)
    assert plan_view.fetch(_NoFiles("   "), "r1") == ([], None)
