"""AI reviewers: which ones can look at a PR, asking them once per head, and noticing their answers. Stdlib only."""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_host as host  # noqa: E402

# name, login pattern, trigger comment (None: asked through the API), hosts
REVIEWERS = (
    ("Copilot", "copilot", None, ("github",)),
    ("CodeRabbit", "coderabbit", "@coderabbitai review", ("github", "bitbucket")),
    ("Codex", "codex", "@codex review", ("github",)),
    ("Gemini", "gemini-code-assist", "/gemini review", ("github",)),
    ("Cursor", "^cursor", "bugbot run", ("github",)),
    ("Greptile", "greptile", "@greptileai review", ("github",)),
    ("Claude", "^claude", "@claude review", ("github",)),
)
PATTERNS = {name: pattern for name, pattern, _, _ in REVIEWERS}
POST_DELAY_S = 120  # a plain post sooner than this only acknowledges the trigger
NONE_AVAILABLE = "no AI reviewer is available on this PR; superlite's own audit covers it"


def is_trigger(body: str) -> bool:
    """A bare comment that only asks a reviewer to look."""
    return (body or "").strip().lower() in {t for _, _, t, _ in REVIEWERS if t}


def _is(name: str, login: str) -> bool:
    return bool(re.search(PATTERNS[name], login, re.I))


def _by_bot(review: dict) -> bool:
    return review.get("bot", True)


def _on_pr(snap: dict) -> set:
    """Logins on this PR that may be AI reviewers. Anyone seen posting as a person is left out."""
    posts = [m for c in snap["comments"] for m in c["messages"] if not m["mark"]]
    people = {m["author"] for m in posts if not m["bot"]} | {snap.get("me")}
    logins = {m["author"] for m in posts if m["bot"]} | {r["author"] for r in snap["reviews"] if _by_bot(r)}
    return (logins | set(snap["pending_ai"])) - people


def _ask(adapter, name: str, trigger: str | None, n: int) -> bool:
    if trigger is None:
        return adapter.ask_copilot(n)
    adapter.post(n, trigger)
    return True


def _reviewed(snap: dict, name: str, head: str) -> bool:
    return any(r["head"] == head and _by_bot(r) and not r.get("reply_only") and _is(name, r["author"])
               for r in snap["reviews"])


def _ask_one(adapter, asked: dict, name: str, trigger: str | None, snap: dict, now: float) -> tuple:
    """Make sure one reviewer is asked about this head. Returns (available, unconfirmed, line or None)."""
    head, record = snap["head"], asked.get(name, {})
    pending = any(_is(name, x) for x in snap["pending_ai"])
    if _reviewed(snap, name, head):
        return True, False, None
    if record.get("head") == head:
        if pending or not record.get("adopted"):
            return True, False, None
        # The adopted request was for an older head and has been used up. Blanked, not deleted: the caller joins this
        # over the saved records, so a deleted one would come back and be waited for.
        asked[name] = {**record, "head": ""}
    fresh = {"head": head, "at": now, "answered": False}
    if pending:
        asked[name] = {**fresh, "adopted": True}
        return True, False, f"{name} already has a pending review of {head[:7]}"
    try:
        sent = _ask(adapter, name, trigger, snap["pr"])
    except host.HostError as e:
        if trigger and isinstance(e, host.Unsure):  # a second trigger could start a second review
            asked[name] = fresh
            return True, False, f"asked {name} for a review of {head[:7]}, but cannot tell whether it arrived: {e}"
        return trigger is not None, False, f"could not ask {name}: {e}"
    if not sent:
        return False, True, None
    asked[name] = fresh
    return True, False, f"asked {name} for a review of {head[:7]}"


def request(adapter, header: dict, snap: dict, now: float) -> list:
    """Ask every available AI reviewer to look at this head, once. Returns the lines to print."""
    if snap["state"] != "open":
        return []
    asked = header.setdefault("asked", {})
    lines = [limit for limit in adapter.limits if "review" in limit.lower()]
    logins = _on_pr(snap)
    try:
        logins |= set(adapter.seen_ai())
    except host.HostError as e:
        lines.append(f"could not list AI reviewers: {e}")
    available, unconfirmed = False, False
    for name, _, trigger, hosts in REVIEWERS:
        if adapter.name not in hosts or (trigger and not any(_is(name, x) for x in logins)):
            continue
        usable, silent, line = _ask_one(adapter, asked, name, trigger, snap, now)
        available, unconfirmed = available or usable, unconfirmed or silent
        if line:
            lines.append(line)
    if not available:
        lines.append(NONE_AVAILABLE)
    elif unconfirmed:
        lines.append("Copilot did not confirm the review request; not waiting for it")
    return lines


def _epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def _posted(name: str, at: float, head: str, comments: list) -> bool:
    """A new inline post made after the ask, or any other late enough to be more than a receipt. Only a root post by
    the bot counts: a reply in an older thread is talk. Review bodies are left out: a review answers for its own head.
    A post whose host names the commit its review was for counts only for that commit; the time alone decides where
    none is named."""
    threads = [c for c in comments if c["kind"] != "review" and c.get("review_head") in (None, "", head)]
    return any(_is(name, m["author"]) and m["bot"] and _epoch(m["at"]) >= at + (0 if c.get("path") else POST_DELAY_S)
               for c in threads for m in c["messages"][:1] if not m["mark"])


def settle(header: dict, snap: dict) -> None:
    """Mark the asked reviews that have arrived: a review of that head, or a post made after the ask."""
    for name, ask in header.get("asked", {}).items():
        if name not in PATTERNS:
            continue
        if _reviewed(snap, name, ask["head"]) or _posted(name, ask["at"], ask["head"], snap["comments"]):
            ask["answered"] = True
