import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))

import adversary_contract  # noqa: E402
import planfile  # noqa: E402


def write(tmp_path, text, name="source.md"):
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return path


def read_items(tmp_path, text):
    return adversary_contract.items(write(tmp_path, text), tmp_path)


PLAN = """# X

**Goal:** ship it
**Tech stack:** Python

## Global constraints

- stdlib only

### T1 engine · Complexity 3
**Owns:** a.py
**Produces:** f(x: int) -> int
"""


def test_plan_example(tmp_path):
    write(tmp_path, "# R\n\n## Acceptance checks\n\n- it runs\n\n## Code map\n\n- not this\n", "r.md")
    plan = PLAN.replace("**Tech stack:**", "**Review plan:** r.md\n**Tech stack:**")
    assert read_items(tmp_path, plan) == [
        "Goal: ship it",
        "Constraint: stdlib only",
        "T1 engine: produces f(x: int) -> int; owns a.py",
        "Acceptance: it runs",
    ]


def test_task_without_produces_or_owns_is_still_listed(tmp_path):
    text = "### T1 docs\n**Produces:** none\n**Owns:** a.md, b.md\n### T2 check\n**Produces:** none\n"
    assert read_items(tmp_path, text) == ["T1 docs: owns a.md, b.md", "T2 check"]


def test_no_task_or_constraint_is_skipped():
    path = ROOT / "docs" / "plans" / "2026-12-13-runs-tui-int.md"
    text = path.read_text(encoding="utf-8")
    section = text.split("## Global constraints")[1].split("```")[0]
    got = adversary_contract.items(path, ROOT)
    tasks = re.findall(r"^### (T\d+)", text, re.M)
    assert [i.split()[0] for i in got if re.match(r"T\d+ ", i)] == tasks
    assert len([i for i in got if i.startswith("Constraint: ")]) == len(re.findall(r"^- ", section, re.M))
    assert got[0].startswith("Goal: ")


def test_review_plan_acceptance_checks_are_included():
    path = ROOT / "docs" / "plans" / "2026-12-13-runs-tui-int.md"
    feature = (ROOT / "docs" / "plans" / "2026-12-13-runs-tui.feature.md").read_text(encoding="utf-8")
    section = feature.split("## Acceptance checks")[1].split("\n## ")[0]
    checks = [i for i in adversary_contract.items(path, ROOT) if i.startswith("Acceptance: ")]
    assert len(checks) == len(re.findall(r"^\d+[a-z]*\. ", section, re.M)) > 3
    assert checks[0].startswith("Acceptance: **Auto-open at start.**")
    assert checks[0].endswith("no second pane opens.")


def test_missing_review_plan_raises(tmp_path):
    plan = PLAN.replace("**Tech stack:**", "**Review plan:** `gone.md`\n**Tech stack:**")
    with pytest.raises(FileNotFoundError):
        read_items(tmp_path, plan)


def test_checkbox_and_acceptance_sections_of_a_ticket(tmp_path):
    text = """# Ticket

Background prose.

- background bullet

## Acceptance Criteria:
- login works
### Errors
1. a bad password is refused

## Notes
- not a criterion
- [ ] docs updated
- [x] login works

**Definition of done**
* tests pass

**Out of scope**
- billing

Requirements
------------
+ fast
"""
    assert read_items(tmp_path, text) == [
        "login works", "a bad password is refused", "docs updated", "tests pass", "fast"]


def test_old_plugin_contract_lines(tmp_path):
    text = """# Contract

Source: #12

- [ ] C1. text
- [x] **C2.** second
  - Produces f()
C3: third
wrapped lazily
- [ ] not numbered
"""
    assert read_items(tmp_path, text) == ["text", "second Produces f()", "third wrapped lazily"]


def test_fenced_examples_are_not_items(tmp_path):
    text = """## Requirements
- real
```md
- [ ] C9. fake
- fake bullet
```
  ~~~~
  - [ ] indented fake
  ```
  still fenced
  ~~~~
<!--
- [ ] commented out
-->
- also <!-- hidden --> real
- keeps `<!-- adversary -->` in code
```
- unclosed fence
"""
    assert read_items(tmp_path, text) == ["real", "also real", "keeps `<!-- adversary -->` in code"]


def test_wrapped_bullets_join(tmp_path):
    text = "## Requirements\r\n- one\r\n  two\r\nthree\r\n\r\n  four\r\n\r\nprose\r\n- next\x07\u2028line\r\n"
    assert read_items(tmp_path, text) == ["one two three four", "next line"]


def test_bom_bad_bytes_and_prose(tmp_path):
    path = tmp_path / "t.md"
    path.write_bytes(b"\xef\xbb\xbf## Requirements\n- caf\xe9\n")
    assert adversary_contract.items(path, tmp_path) == ["caf\ufffd"]
    assert read_items(tmp_path, "Just prose.\n") == []


def test_task_bodies_below_global_constraints_are_not_constraints(tmp_path):
    plan = "**Goal:** g\n\n## Global constraints\n\n- stdlib only\n\n### T1 engine\n**Owns:** a.py\n\n- write the test\n"
    assert read_items(tmp_path, plan) == ["Goal: g", "Constraint: stdlib only", "T1 engine: owns a.py"]


def test_a_comment_opened_after_text_stops_at_the_next_item(tmp_path):
    text = "## Requirements\n\n- real <!--\n- hidden\n-->\n- shown `<!--` here\n- also shown\n"
    # the next list item ends the block, so the mark is text: a hidden bullet shown, never a criterion lost
    assert read_items(tmp_path, text) == ["real <!--", "hidden -->", "shown `<!--` here", "also shown"]


def test_a_comment_mark_that_never_closes_is_text(tmp_path):
    text = "## Requirements\n\n- strip every <!-- mark\n- and this stays\n"
    assert read_items(tmp_path, text) == ["strip every <!-- mark", "and this stays"]


def test_a_comment_opened_after_text_closes_within_its_block(tmp_path):
    text = "## Requirements\n\n- real <!--\n  hidden `-->` still\n  --> and shown\n- next\n"
    assert read_items(tmp_path, text) == ["real and shown", "next"]


def test_an_arrow_further_down_does_not_close_a_mark_in_a_constraint(tmp_path):
    plan = ("**Goal:** g\n\n## Global constraints\n\n- strip every <!-- mark\n- second rule\n- third rule\n\n"
            "```mermaid\nT1 --> T2\n```\n\n### T1 engine\n**Owns:** a.py\n")
    assert read_items(tmp_path, plan)[1:4] == [
        "Constraint: strip every <!-- mark", "Constraint: second rule", "Constraint: third rule"]


def test_an_arrow_in_prose_does_not_close_a_mark_in_a_ticket(tmp_path):
    text = "## Requirements\n\n- drop <!-- from titles\n- must not crash\n- keeps order\n\nFlow: a --> b\n"
    assert read_items(tmp_path, text) == ["drop <!-- from titles", "must not crash", "keeps order"]


@pytest.mark.parametrize("after", [
    "", "\nFlow: a --> b\n", "\n```mermaid\nT1 -->\n```\n", "\n<!-- a note -->\n", "\nsee `-->`\n"])
def test_a_comment_opening_a_line_and_never_closed_hides_nothing(tmp_path, after):
    text = "## Requirements\n\n<!-- draft\n\n- must not crash\n- keeps order\n" + after
    assert read_items(tmp_path, text)[-2:] == ["must not crash", "keeps order"]


@pytest.mark.parametrize("close", ["-->", "  --> ", "```\ncode\n```\n-->"])
def test_a_comment_opening_a_line_hides_across_blocks_until_it_closes(tmp_path, close):
    text = f"## Requirements\n\n<!--\n\n- hidden\n\n{close}\n- shown\n"
    assert read_items(tmp_path, text) == ["shown"]


def test_an_archived_plan_reads_the_review_file_archived_with_it(tmp_path):
    live, archive = tmp_path / ".superlite", tmp_path / ".superlite" / "runs" / "20260101-x"
    archive.mkdir(parents=True)
    plan = PLAN.replace("**Tech stack:**", "**Review plan:** .superlite/r.md\n**Tech stack:**")
    write(archive, plan, "plan.md")
    write(live, "## Acceptance checks\n\n- of a newer run\n", "r.md")
    with pytest.raises(OSError):  # never the live file
        adversary_contract.items(archive / "plan.md", tmp_path)
    write(archive, "## Acceptance checks\n\n- of this run\n", "r.md")
    assert adversary_contract.items(archive / "plan.md", tmp_path)[-1] == "Acceptance: of this run"


@pytest.mark.parametrize("later", ["", "\n```\ncode\n```\n"])
def test_a_fence_inside_a_comment_means_nothing(tmp_path, later):
    text = "## Requirements\n\n<!--\n```\nfoo\n-->\n- one\n- two\n" + later
    assert read_items(tmp_path, text) == ["one", "two"]


def test_what_follows_a_comment_stays_in_its_item(tmp_path):
    text = "## Requirements\n\n  - real <!--\n    hidden\n    --> and logs it\n  - next\n"
    assert read_items(tmp_path, text) == ["real and logs it", "next"]


def _closed(lines):
    """The line numbers inside a comment that is certainly closed: opened on its own line, closed on its own line,
    with no other mark between."""
    hidden = set()
    for start, line in enumerate(lines):
        if not line.startswith("<!--"):
            continue
        said = [re.sub(r"`[^`]*`", "", x) for x in lines]  # a mark quoted in a code span is text
        end = next((n for n in range(start + 1, len(lines)) if "<!--" in said[n] or "-->" in said[n]), None)
        if end is not None and lines[end].strip().startswith("-->"):
            hidden.update(range(start, end + 1))
    return hidden


def test_no_bullet_outside_a_closed_comment_is_lost_or_cut(tmp_path):
    noise = [["<!--"], ["<!-- draft"], ["-->"], ["Flow: a --> b"], ["```", "x --> y", "```"], [""], ["prose"],
             ["- see <!--"], ["  --> tail"], ["- `<!--` quoted"], ["<!--", "### T1 hidden", "-->"]]
    pick = random.Random(7)
    for _ in range(400):
        chunks = [[f"- b{n} keep" + pick.choice(["", "", " <!--", " <!-- x"])] for n in range(8)]
        for extra in pick.choices(noise, k=pick.randint(1, 8)):
            chunks.insert(pick.randint(0, len(chunks)), extra)
        lines = [line for chunk in chunks for line in chunk]
        text = "## Requirements\n\n" + "\n".join(lines) + "\n"
        got = read_items(tmp_path, text)
        hidden = _closed(lines)
        for number, line in enumerate(lines):
            name = re.match(r"- (b\d) keep", line)
            if name and number not in hidden:
                assert any(x.startswith(f"{name[1]} keep") for x in got), text


def test_a_comment_over_blocks_ending_amid_a_line_is_shown(tmp_path):
    text = "## Requirements\n\n<!--\n\n- maybe hidden\n\nold -->\n- shown\n"
    assert read_items(tmp_path, text) == ["maybe hidden", "shown"]
    assert read_items(tmp_path, "## Requirements\n\n<!-- Describe\nthe change -->\n- shown\n") == ["shown"]


def test_a_commented_out_task_heading_does_not_make_a_ticket_a_plan(tmp_path):
    text = "## Requirements\n\n<!--\n### T1 template\n-->\n- real one\n- real two\n"
    assert read_items(tmp_path, text) == ["real one", "real two"]


def test_a_commented_out_task_is_not_in_the_plan(tmp_path):
    plan = PLAN + "\n<!--\n### T2 dropped · Complexity 1\n**Owns:** b.py\n-->\n"
    assert read_items(tmp_path, plan) == ["Goal: ship it", "Constraint: stdlib only",
                                          "T1 engine: produces f(x: int) -> int; owns a.py"]


def test_the_tasks_of_the_plans_in_this_repo_are_unchanged():
    seen = 0
    for path in sorted((ROOT / "docs" / "plans").glob("*.md")):
        tasks = planfile.Plan(path.read_text(encoding="utf-8"), path).tasks.values()
        try:
            got = adversary_contract.items(path, ROOT)
        except OSError:
            continue  # its review plan is elsewhere
        for task in tasks:
            seen += 1
            assert adversary_contract._one_line(adversary_contract._task(task)) in got, path.name
    assert seen > 100


@pytest.mark.parametrize("comment", ["<!-- a b -->\n", "<!-- a\nb -->\n", "<!-- a\nb\nc -->\n"])
def test_a_comment_between_two_files_does_not_end_the_field(tmp_path, comment):
    plan = f"### T1 engine\n**Owns:**\n- a.py\n{comment}- b.py\n"
    assert read_items(tmp_path, plan) == ["T1 engine: owns a.py, b.py"]


def test_text_after_the_closing_mark_of_a_plan_comment_stays(tmp_path):
    plan = "### T1 engine\n**Owns:**\n- a.py\n<!-- a\nb --> - c.py\n- d.py\n"
    assert read_items(tmp_path, plan) == ["T1 engine: owns a.py, c.py, d.py"]


@pytest.mark.parametrize("text, expected", [
    ("Ticket\n===\n\nAcceptance criteria\n---\n\n- must a\n\nBackground\n---\n\n- note b\n", ["must a"]),
    ("## Requirements\n- must a\n\n**Why**\n---\n- note b\n", ["must a"]),
    ("## Requirements\n- must a\n\n---\n\n- must b\n", ["must a", "must b"]),
    ("## Requirements\n- must a\n---\n- must b\n", ["must a", "must b"]),
    ("## Requirements\n- must a\n\nSome text\n\n---\n- must b\n", ["must a", "must b"]),
    ("C1. one\n---\nC2. two\n===\n", ["one", "two"])],
    ids=["ends the section", "bold", "rule", "rule under an item", "rule after a gap", "numbered lines"])
def test_an_underlined_heading_is_a_heading_and_a_rule_is_not(tmp_path, text, expected):
    ticket = tmp_path / "ticket.md"
    ticket.write_text(text, encoding="utf-8")
    assert adversary_contract.items(ticket, tmp_path) == expected


def test_a_rule_under_the_goal_of_a_plan_keeps_the_goal(tmp_path):
    plan = tmp_path / "plan.md"
    plan.write_text("**Goal:** ship it\n---\n\n### T1: Do it\n", encoding="utf-8")
    assert "Goal: ship it" in adversary_contract.items(plan, tmp_path)


@pytest.mark.parametrize("above", [
    "> a note", "> a note\ngoes on", "| a | b |\n|---|---|\n| 1 | 2 |", "a | b\n--- | ---\n1 | 2", "Text\n\n    code",
    "<details>x</details>", "[spec]: https://example.com",
    "<details>\n<summary>Log</summary>\n\nlong output\n</details>",
    "See this\n<div>x</div>", "a | b\n:---: | ---\n1 | 2", "- more\n**Note**", "> quote\n**Note**", "Text\n___", "___"],
    ids=["quote", "lazy quote", "table", "open table", "indented", "html", "link", "closed details", "tag below text",
         "centred table", "bold under an item", "bold under a quote", "two rules", "a rule"])
def test_a_rule_under_what_cannot_be_a_heading_loses_no_criterion(tmp_path, above):
    assert read_items(tmp_path, f"## Requirements\n- must a\n\n{above}\n---\n\n- must b\n")[-1] == "must b"


def test_a_rule_under_the_detail_of_a_numbered_line_keeps_the_detail(tmp_path):
    assert read_items(tmp_path, "C1. one\n\n  and it must log\n---\nC2. two\n") == ["one and it must log", "two"]
