"""Structured questions on a cloud run's question wait: parse them, format the answer, expand `1a 2b` shorthand.

Contract: a `question` event (or a waiting run) may carry `questions`: 1-4 of {header, question, multi, options:
[{label, description?}] (2-4), recommended?}. The answer is one line per question, `1. <header>: <label>`, labels
joined with `, `, an optional note after a blank line.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from terminal_text import clean  # noqa: E402

LETTERS = "abcd"
# the fenced block an agent message carries the questions in; unclosed runs to the end
_BLOCK = re.compile(r"```superlite-questions[^\n]*(?:\n(.*?))?(?:\n```[^\n]*|\Z)", re.S)


def parse_questions(raw) -> list[dict]:
    """A question event's (or waiting run's) structured questions, cleaned: [{header, question, multi, options:
    [{label, description}], recommended}]. Anything off the contract (1-4 questions, 2-4 labelled options) gives []:
    the run is then answered in free text, as with an older server."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 4:
        return []
    out = []
    for q in raw:
        if not isinstance(q, dict):
            return []
        opts = q.get("options")
        if not isinstance(opts, list) or not 2 <= len(opts) <= len(LETTERS):
            return []
        options = []
        for o in opts:
            label = clean(o.get("label")) if isinstance(o, dict) else ""
            if not label.strip():
                return []
            options.append({"label": label, "description": clean(o.get("description") or "")})
        rec = q.get("recommended")
        ok = isinstance(rec, int) and not isinstance(rec, bool) and 0 <= rec < len(options)
        out.append({"header": clean(q.get("header") or ""), "question": clean(q.get("question") or ""),
                    "multi": q.get("multi") is True, "options": options, "recommended": rec if ok else None})
    return out


def strip_question_block(text: str) -> str:
    """An agent message with its ```superlite-questions block swapped for `(N questions — answer below)`: the
    question event and the picker show the questions, so the raw JSON never reaches the feed."""
    def placeholder(m):
        try:
            raw = json.loads(m.group(1) or "")
        except ValueError:
            raw = None
        if isinstance(raw, dict):
            raw = raw.get("questions")
        n = len(raw) if isinstance(raw, list) and raw else 0
        what = f"{n} question{'s' if n != 1 else ''}" if n else "questions"
        return f"({what} \u2014 answer below)"
    return _BLOCK.sub(placeholder, text)


def answer_text(questions: list[dict], answers: list[list[str]], note: str = "") -> str:
    """The answer the server expects: `1. <header>: <label>` per question, labels joined with `, `, an optional note
    after a blank line. A question with no answer is left out."""
    lines = []
    for i, (q, vals) in enumerate(zip(questions, answers), 1):
        if vals:
            head = f"{q['header']}: " if q.get("header") else ""
            lines.append(f"{i}. {head}{', '.join(vals)}")
    text = "\n".join(lines)
    note = note.strip()
    return f"{text}\n\n{note}" if text and note else (text or note)


def expand_shorthand(line: str, questions: list[dict]) -> str | None:
    """`1a 2bc` -> the answer text; None unless every token names a real option (one per single question, each
    question once), so a free-text answer is never rewritten."""
    toks = [t for t in line.replace(",", " ").split() if t]
    if not toks or not questions:
        return None
    answers: list[list[str]] = [[] for _ in questions]
    seen = set()
    for t in toks:
        t = t.lower()
        num = t.rstrip(LETTERS)
        lets = t[len(num):]
        if not num.isdigit() or not lets or not 1 <= int(num) <= len(questions) or int(num) in seen:
            return None
        q = questions[int(num) - 1]
        idx = sorted({LETTERS.index(c) for c in lets})
        if len(idx) != len(lets) or idx[-1] >= len(q["options"]) or (len(idx) > 1 and not q["multi"]):
            return None
        seen.add(int(num))
        answers[int(num) - 1] = [q["options"][j]["label"] for j in idx]
    return answer_text(questions, answers)


def question_lines(qs: list[dict], dim=lambda t: t) -> list[str]:
    """The questions as a numbered list for a terminal (1a, 1b ...), recommended marked; dim styles the asides."""
    out = []
    for i, q in enumerate(qs, 1):
        head = f"{q['header']}: " if q["header"] else ""
        out.append(f"  {i}. {head}{q['question']}" + (" (pick any)" if q["multi"] else ""))
        for j, o in enumerate(q["options"]):
            ln = f"     {i}{LETTERS[j]}  {o['label']}" + (" (recommended)" if j == q["recommended"] else "")
            if o["description"]:
                ln += dim(f" \u2014 {o['description']}")
            out.append(ln)
    out.append(dim("  answer like 1a 2b, or type your own"))
    return out
