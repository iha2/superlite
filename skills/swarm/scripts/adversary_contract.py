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
import state  # noqa: E402

SECTION = r"(?:acceptance (?:checks|criteria)|definition of done|requirements|global constraints)"
FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$")
ATX = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+[a-z]?[.)])\s+(?:\[([ xX])\](?:\s+|$))?(.*)$")
FIELD = re.compile(r"^\*\*[^*]+?(?::\*\*|\*\*:)")
BOLD_LINE = re.compile(r"^(\*\*|__)[^*_]+\1:?$")
CN = re.compile(r"^(?:\*\*|__)?C\d+(?:\*\*|__)?\s*[.:)](?:\*\*|__)?\s+(.*)$")
CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+\1")
CODE_OR_COMMENT = re.compile(r"(`+)(?:(?!\1).)+\1|<!--.*?-->|(?P<opens><!--.*)")
TASK = r"t\d+\b"  # a plan's task heading, as _name gives it
UNDERLINE = re.compile(r"^\s{0,3}(?:(=+)|-+)\s*$")
NO_TITLE = re.compile(r"[>|<]|\[[^\]]+\]:|.*-\s*\|\s*:?-")  # quote, table, HTML, link: a line under it is a rule
PSEUDO = 7  # level of a heading written as a bold or plain line


@dataclass
class Block:
    kind: str  # "heading", "item" or "para"
    text: str
    indent: int = 0
    level: int = 0
    box: bool = False


def _masked(row: str) -> str:
    """The row with its code spans blanked, same length: what a span quotes opens and closes nothing."""
    return CODE_SPAN.sub(lambda m: "x" * len(m.group(0)), row)


def _ends_block(row: str) -> bool:
    bare = row.strip()
    return not bare or bool(FENCE.match(row) or _start(row) or FIELD.match(bare) or CN.match(bare))


def _closing_row(rows: list, number: int, leading: bool) -> int:
    """The row that certainly closes a comment left open on row `number`, else -1 and its `<!--` is text: a hidden
    line shown is a lesser mistake than a criterion lost. Within its own block any `-->` closes it. Past the block,
    only one that started its line is still open, and only a `-->` starting a line closes it (others are arrows).
    Fences mean nothing inside a comment."""
    inside = True
    for at in range(number + 1, len(rows)):
        inside = inside and not _ends_block(rows[at])
        if not (inside or leading):
            return -1
        seen = _masked(rows[at])
        opens, closes = seen.find("<!--"), seen.find("-->")
        if opens >= 0 and (closes < 0 or opens < closes):
            return -1  # another comment opens first: this one never closed
        if closes >= 0:
            return at if inside or rows[at].strip().startswith("-->") else -1
    return -1


def _closes_fence(row: str, fence: str) -> bool:
    m = FENCE.match(row)
    return bool(m and m.group(1).startswith(fence) and not m.group(2).strip())


def _uncomment(rows: list, number: int, before: str, line: str) -> tuple:
    """(`before` plus what shows of `line`, the end of row `number`; the row closing a comment left open, or -1).
    Code spans keep what they quote."""
    until = -1

    def drop(m):
        nonlocal until
        if m["opens"]:
            until = _closing_row(rows, number, not (before + line[:m.start()]).strip())
            return "" if until >= 0 else m.group(0)
        return m.group(0) if m.group(1) else ""
    return before + CODE_OR_COMMENT.sub(drop, line), until


def _lines(text: str, fenced: bool = False):
    """The lines a reader sees: no fenced blocks, no HTML comments. A fence yields one blank line. A line left open
    by a comment is joined to what follows its `-->`. With `fenced`, fenced blocks stay as written and a row that was
    all comment yields nothing: the text planfile reads, so a task inside a comment is not a task."""
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fence, until, before = "", -1, ""  # `until`: the row that closes the comment we are in
    for number, raw in enumerate(rows):
        if number < until:
            continue
        closing = number == until
        m = None if fence or closing else FENCE.match(raw)
        if m or fence and not closing:
            fence = m.group(1) if m else "" if _closes_fence(raw, fence) else fence
            if fenced or m:
                yield raw if fenced else ""
            continue
        if closing:
            raw = raw[_masked(raw).find("-->") + 3:]
        line, until = _uncomment(rows, number, before, raw)
        before = line if until > number else ""
        shown = "" if until > number else line
        if not before.strip() and (not fenced or shown.strip() or not rows[number].strip()):
            yield shown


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


def _underlined(line: str, last: Block, gap: bool) -> int:
    """The level this line gives the text right above it as its underline, else 0. A field, a `Cn` line and
    indented text stay what they are: a heading too many loses criteria, one too few only adds some."""
    m = UNDERLINE.match(line)
    if not m or gap or last is None or last.kind == "item" or last.kind == "heading" and last.level != PSEUDO:
        return 0
    if last.indent or any(p.match(last.text) for p in (FIELD, CN, NO_TITLE)):
        return 0
    return 1 if m.group(1) else 2


def _blocks(text: str) -> list:
    out, last, gap = [], None, False
    for line in _lines(text):
        if not line.strip():
            gap = True
            continue
        level = _underlined(line, last, gap)
        if level:
            last.kind, last.level = "heading", level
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


def _review_file(source: Path, root: Path, review: str) -> Path:
    """Where the review plan is. A plan in an archived run still names the run folder it was written in, but the
    archive moved that file beside it; the live file of that name belongs to a newer run."""
    folder, parts = source.resolve().parent, Path(review).parts
    archive = next((p for p in (folder, *folder.parents)
                    if p.parent.name == "runs" and p.parent.parent.name == state.DIR_NAME), None)
    if archive and len(parts) > 1 and parts[0] == state.DIR_NAME and parts[1] != "runs":
        return archive.joinpath(*parts[1:])
    return Path(root) / review


def _plan(plan: planfile.Plan, blocks: list, source: Path, root: Path) -> list:
    goal = _field(blocks, "Goal")
    out = [f"Goal: {goal}"] if goal else []
    out += [f"Constraint: {b.text}" for b, inside in _marked(blocks, "global constraints", TASK)
            if inside and b.kind == "item" and b.text]
    out += [_task(t) for t in plan.tasks.values()]
    review = _field(blocks, "Review plan").strip("`")
    if review and review.lower() not in ("none", "-"):
        checks = _marked(_blocks(_read(_review_file(source, root, review))), "acceptance (?:checks|criteria)")
        out += [f"Acceptance: {b.text}" for b, inside in checks if inside and b.kind == "item" and b.text]
    return out


def _read(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _one_line(text: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def items(path: Path, root: Path) -> list:
    """The criteria in `path`, in file order, no duplicates. A missing file or review plan raises OSError."""
    text = _read(path)
    plan = planfile.Plan("\n".join(_lines(text, fenced=True)), Path(path))
    blocks = _blocks(text)
    found = _plan(plan, blocks, Path(path), root) if plan.tasks else _generic(blocks)
    return [line for line in dict.fromkeys(map(_one_line, found)) if line]
