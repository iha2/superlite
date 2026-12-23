"""The contract of a PR, read from its source: one line per thing that must be true. Stdlib only.

A superlite plan gives its goal, global constraints, tasks and the acceptance checks of its review plan.
Any other document gives its `Cn` lines, else its requirement bullets and checkboxes. Nothing found is [].
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import planfile  # noqa: E402

SECTION = r"(?:acceptance (?:checks|criteria)|definition of done|requirements|global constraints)"
FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$")
ATX = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+[a-z]?[.)])\s+(?:\[([ xX])\](?:\s+|$))?(.*)$")
FIELD = re.compile(r"^\*\*[^*]+?(?::\*\*|\*\*:)")
BOLD_LINE = re.compile(r"^(\*\*|__)[^*_]+\1:?$")
CN = re.compile(r"^(?:\*\*|__)?C\d+(?:\*\*|__)?\s*[.:)](?:\*\*|__)?\s+(.*)$")
CODE_OR_COMMENT = re.compile(r"(`+)(?:(?!\1).)+\1|<!--.*?-->|(?P<opens><!--.*)")
TASK = r"t\d+\b"  # a plan's task heading, as _name gives it
PSEUDO = 7  # level of a heading written as a bold or plain line


@dataclass
class Block:
    kind: str  # "heading", "item" or "para"
    text: str
    indent: int = 0
    level: int = 0
    box: bool = False


def _uncomment(line: str, hidden: bool, closes_later: bool) -> tuple:
    """(visible text, still inside a comment). Code spans keep what they quote. A `<!--` after text that no later
    line closes is text itself."""
    if hidden:
        if "-->" not in line:
            return "", True
        line = line.split("-->", 1)[1]
    if line.lstrip().startswith("<!--") and "-->" not in line:
        return "", True
    opened = []

    def drop(m):
        if m.group(1) or (m["opens"] and not closes_later):
            return m.group(0)
        opened.extend([True] if m["opens"] else [])
        return ""
    line = CODE_OR_COMMENT.sub(drop, line)
    return line, bool(opened)


def _lines(text: str):
    """The lines a reader sees: no fenced blocks, no HTML comments. A fence yields one blank line."""
    fence, hidden = "", False
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    last_close = max((n for n, row in enumerate(rows) if "-->" in row), default=-1)
    for number, raw in enumerate(rows):
        m = FENCE.match(raw)
        if fence:
            if m and m.group(1).startswith(fence) and not m.group(2).strip():
                fence = ""
            continue
        if m and not hidden:
            fence = m.group(1)
            yield ""
            continue
        line, hidden = _uncomment(raw, hidden, number < last_close)
        yield line


def _name(text: str) -> str:
    """A heading's words: no emphasis, numbering, trailing colon or parenthesis."""
    text = re.sub(r"[*_`]", "", text).strip().rstrip("#").strip()
    text = re.sub(r"^\d+[.)]\s+|\s*\([^()]*\)|\s*:$", "", text)
    return text.strip().lower()


def _start(line: str):
    """The block this line opens, or None when it is plain text."""
    head = ATX.match(line)
    if head:
        return Block("heading", head.group(2), level=len(head.group(1)))
    item = ITEM.match(line)
    if item:
        return Block("item", item.group(3).strip(), len(item.group(1).expandtabs()), box=item.group(2) is not None)
    bare = line.strip()
    if re.fullmatch(SECTION, _name(bare)) or BOLD_LINE.match(bare):
        return Block("heading", bare, level=PSEUDO)
    return None


def _continues(line: str, last: Block, gap: bool) -> bool:
    if last is None or last.kind == "heading":
        return False
    bare = line.strip()
    if gap:
        return last.kind == "item" and len(line) - len(line.lstrip()) > last.indent
    if line.startswith(bare) and (FIELD.match(bare) or CN.match(bare)):
        return False
    return not bare.startswith(("|", ">"))


def _blocks(text: str) -> list:
    out, last, gap = [], None, False
    for line in _lines(text):
        if not line.strip():
            gap = True
            continue
        if re.fullmatch(r"\s*(?:-{3,}|={3,}|\*{3,})\s*", line):
            last = None
            continue
        block = _start(line)
        if block is None and _continues(line, last, gap):
            last.text = f"{last.text} {line.strip()}".strip()
        else:
            last = block or Block("para", line.strip(), len(line) - len(line.lstrip()))
            out.append(last)
        gap = False
    return out


def _marked(blocks: list, section: str, stop: str = ""):
    """Each non-heading block with whether it sits under a heading matching `section`.
    A heading matching `stop` ends the section at any level."""
    level = 0
    for block in blocks:
        if block.kind != "heading":
            yield block, level > 0
            continue
        name = _name(block.text)
        match = re.fullmatch if block.level == PSEUDO else re.search
        if stop and re.match(stop, name):
            level = 0
        elif match(section, name):
            level = min(level or block.level, block.level)
        elif level and block.level <= level:
            level = 0


def _numbered(blocks: list) -> list:
    """The `Cn` lines, each with what is nested under it."""
    out, under = [], None
    for block in blocks:
        m = CN.match(block.text) if block.kind != "heading" else None
        if m:
            out.append(m.group(1))
            under = block.indent
        elif under is not None and block.kind != "heading" and block.indent > under:
            out[-1] = f"{out[-1]} {block.text}"
        else:
            under = None
    return out


def _generic(blocks: list) -> list:
    numbered = _numbered(blocks)
    if numbered:
        return numbered
    return [b.text for b, inside in _marked(blocks, SECTION) if b.kind == "item" and (b.box or inside)]


def _field(blocks: list, name: str) -> str:
    for block in blocks:
        m = re.match(rf"^\*\*{name}(?::\*\*|\*\*:)\s*(.*)$", block.text, re.I)
        if block.kind == "para" and m:
            return m.group(1).strip()
    return ""


def _task(task) -> str:
    parts = []
    for label, values in (("produces", task.produces), ("owns", task.owns)):
        values = [v for v in values if v.lower() != "none"]
        if values:
            parts.append(f"{label} {', '.join(values)}")
    head = f"{task.id} {task.title}".strip()
    return f"{head}: {'; '.join(parts)}" if parts else head


def _plan(plan: planfile.Plan, blocks: list, root: Path) -> list:
    goal = _field(blocks, "Goal")
    out = [f"Goal: {goal}"] if goal else []
    out += [f"Constraint: {b.text}" for b, inside in _marked(blocks, "global constraints", TASK)
            if inside and b.kind == "item" and b.text]
    out += [_task(t) for t in plan.tasks.values()]
    review = _field(blocks, "Review plan").strip("`")
    if review and review.lower() not in ("none", "-"):
        checks = _marked(_blocks(_read(Path(root) / review)), "acceptance (?:checks|criteria)")
        out += [f"Acceptance: {b.text}" for b, inside in checks if inside and b.kind == "item" and b.text]
    return out


def _read(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _one_line(text: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def items(path: Path, root: Path) -> list:
    """The criteria in `path`, in file order, no duplicates. A missing file or review plan raises OSError."""
    text = _read(path)
    plan = planfile.Plan(text, Path(path))
    blocks = _blocks(text)
    found = _plan(plan, blocks, root) if plan.tasks else _generic(blocks)
    return [line for line in dict.fromkeys(map(_one_line, found)) if line]
