import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))

import adversary_contract  # noqa: E402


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


def test_a_comment_opened_after_text_hides_what_follows(tmp_path):
    text = "## Requirements\n\n- real <!--\n- hidden\n-->\n- shown `<!--` here\n- also shown\n"
    assert read_items(tmp_path, text) == ["real", "shown `<!--` here", "also shown"]


def test_a_comment_mark_that_never_closes_is_text(tmp_path):
    text = "## Requirements\n\n- strip every <!-- mark\n- and this stays\n"
    assert read_items(tmp_path, text) == ["strip every <!-- mark", "and this stays"]
