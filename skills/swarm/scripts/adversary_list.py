"""The PR checklist: one markdown file a person can read and this module reads back. Stdlib only.

Each item is one line, `- [x] P3 fixed: text <!-- {json} -->`. The JSON is the truth; the words before it are its display.
Criteria are C1.., comments P1... States: open, fixed, answered, needs me.

Header: server, host, repo, pr, url, state, head, branch, base, decision, conflict, me (from the snapshot); checks {name: state},
had_checks, expected (checks awaited on this head), head_at, synced_at, synced, rev (see `moved`); reviews (keys seen),
asked {reviewer: {head, at, answered, adopted}}, ai_head, ask_failed {head, lines};
last_c (highest criterion id ever used); rows.
Every item: id, state, text, note. Criterion: head (commit checked), evidence, marked (the head when marked).
Comment: replied (the fp of our reply no reading has shown yet), key, fp, author, bot, kind,
path, line, url, resolvable, closed (resolved on the host), sha, again (reopened), shown (fp read), gone (deleted),
seq (0 when missing; raised when the comment is changed, reopened, deleted, back, marked, or our reply is gone: see
`stamp`), onhost (a reading showed our reply), lost (open because it was then deleted), manual (state set by `mark`),
ours (replies of ours last seen there), older (what our last reply said: open because it
was deleted while an earlier one is still there), had (replies of ours there before the one in `replied`),
sent {fp, at, ours (our replies there before it)} (a reply given to the host whose answer has not come).

Locks, beside the list: `<list>.lock` for one read and write of the file, never held across a host call (`edit`);
`<list>.P3.lock` and `<list>.ask.lock` held across the host calls of one reply or one asking of reviewers (`hold`).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_host as host  # noqa: E402
import base  # noqa: E402
import state  # noqa: E402

if os.name == "nt":
    import msvcrt
else:
    import fcntl

STATES = ("open", "fixed", "answered", "needs me")
UNHANDLED = ("open", "needs me")  # a comment in one of these is still due an answer
DATA = re.compile(r"<!-- (\{(?:(?!<!--).)*\}) -->\s*$")
AI_WAIT_S = 1800  # a requested AI review holds `ready` this long
LATE_CHECK_S = 600  # how long a new head waits for checks that were there before
WAIT_S = 60  # how long a second session waits for the first to be done with the host
_pause = time.sleep


def line(text: str) -> str:
    """One whole line with no control characters. A criterion is printed this way: cut or stripped, it asks less."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(text or "")).split())


def clean(text: str, limit: int = 110) -> str:
    """One safe line of someone else's text: no control characters, no HTML comment, cut to limit."""
    text = re.sub(r"<!--.*?(-->|$)", "", str(text or ""), flags=re.S)
    text = line(text)
    text = text.replace("<!--", "<!")  # removing a comment can join the pieces of another
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _data(value: dict) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return "<!-- " + text.replace("<", "\\u003c").replace(">", "\\u003e").replace("--", "-\\u002d") + " -->"


def _about(item: dict) -> str:
    """Who posted a comment and where, never its text."""
    where = f" at {item['path']}:{item['line']}" if item.get("path") else ""
    return f"{item['kind']} from @{item['author']}{where}"


def _note(state: str, note: str) -> str:
    """A note for display. The question of a `needs me` criterion is only on the list, so it is never cut."""
    return clean(note, max(len(note), 1) if state == "needs me" else 160)


def summary(cl: Checklist, item: dict) -> str:
    """One item on one line, safe to print: the contract's words for a criterion, only who and where for a comment."""
    if item["id"][0] == "C":
        note = f" ({_note(cl.state(item), item['note'])})" if item.get("note") else ""
        return f"{item['id']} {cl.state(item)}: {line(item['text'])}{note}"
    return f"{item['id']} {cl.state(item)}: {_about(item)}"


def stamp(item: dict) -> tuple:
    """What a command acted on: a comment's fingerprint and its counter. A write is saved only while both hold."""
    return item.get("fp"), item.get("seq", 0)


def changed_outside(item: dict) -> None:
    """Count a change of a comment's state that a command already acting on it has not seen."""
    item["seq"] = item.get("seq", 0) + 1


def review_key(review: dict) -> str:
    return f"{review['author']} {review['head']} {review['at']}"


class Checklist:
    def __init__(self, header: dict, items: list):
        self.header, self.items = header, items

    @property
    def criteria(self) -> list:
        return [i for i in self.items if i["id"][0] == "C"]

    @property
    def comments(self) -> list:
        return [i for i in self.items if i["id"][0] == "P"]

    def get(self, item_id: str) -> dict:
        for i in self.items:
            if i["id"] == item_id:
                return i
        raise KeyError(item_id)

    def state(self, item: dict) -> str:
        """The state that counts now: a criterion met at an older commit is open again. `answered` with no commit
        is the user's waiver and stays."""
        if item["id"][0] != "C":
            return item["state"]
        checked = item.get("head")
        stale = checked != self.header.get("head")
        if (item["state"] == "fixed" and (stale or not checked)) or (item["state"] == "answered" and checked and stale):
            return "open"
        return item["state"]

    def set_criteria(self, texts: list) -> None:
        """Replace the contract, in the order given. A criterion whose text did not change keeps its id and state; a
        dropped id is never used again, so an audit made on an older contract cannot mark another criterion."""
        old = {i["text"]: i for i in self.criteria}
        last = max([self.header.get("last_c", 0), *(int(i["id"][1:]) for i in self.criteria)])
        rows = []
        for text in dict.fromkeys(texts):
            item = old.get(text)
            if item is None:
                last += 1
                item = {"id": f"C{last}", "state": "open", "text": text}
            rows.append(item)
        self.header["last_c"] = last
        self.items = rows + self.comments

    def moved(self) -> None:
        """Raise the revision: the list now records something the host shows too, so a reading taken earlier must not
        be merged over it."""
        self.header["rev"] = self.header.get("rev", 0) + 1

    def merge(self, snap: dict) -> None:
        """Bring the list up to the snapshot: new comments, comments that changed, the head and the checks."""
        known = {i["key"]: i for i in self.comments}
        for c in snap["comments"]:
            item = known.get(c["key"])
            if item is None:
                item = {"id": f"P{len(self.comments) + 1}", "key": c["key"], "state": "open", "fp": None}
                self.items.append(item)
            _update(item, c)
        if not snap["gaps"]:  # with gaps, a comment that is missing may only be unread
            _drop_deleted(self.comments, {c["key"] for c in snap["comments"]})
        self.moved()
        now = time.time()
        if self.header.get("head") not in (None, snap["head"]):
            # names still awaited from the head before are kept, so two quick pushes do not forget them
            recent = now - self.header.get("head_at", 0) < LATE_CHECK_S
            last = set(self.header.get("checks", {}))  # none at all: what it awaited is still what to expect
            names = last | set(self.header.get("expected", []) if recent or not last else [])
            self.header.update(head_at=now, expected=sorted(names), checks={})
        self.header["synced_at"] = now
        for k in ("repo", "pr"):  # whose list this is: the address it was named after, which a reading does not change
            self.header.setdefault(k, snap[k])
        self.header.update({k: snap[k] for k in ("host", "url", "state", "head", "branch", "base", "decision", "conflict", "me")})
        # the repository of the PR's branch: a fork's checkout finds this list by it. Kept when a read cannot tell
        self.header["head_repo"] = snap.get("head_repo") or self.header.get("head_repo", "")
        if host.MOVED not in snap["gaps"]:  # else they can be the checks of a commit after this head
            self.header["checks"] = {c["name"]: c["state"] for c in snap["checks"]}
        self.header["reviews"] = [review_key(r) for r in snap.get("reviews", [])]
        if snap["checks"]:
            self.header["had_checks"] = True

    def render(self, comment_text: bool = True) -> str:
        h = self.header
        # the count of items: a file cut at a line end must not read as a shorter list
        out = [f"# PR checklist: {h.get('repo')}#{h.get('pr')}", _data({**h, "rows": len(self.items)}), "", f"{h.get('url', '')}", "", "## Contract", ""]
        out += [self._line(i) for i in self.criteria] or ["No contract yet."]
        out += ["", "## Comments", ""] + ([self._line(i, comment_text) for i in self.comments] or ["None yet."])
        return "\n".join(out) + "\n"

    def _line(self, i: dict, comment_text: bool = True) -> str:
        state = self.state(i)
        where = f"{i.get('path')}:{i.get('line')} " if i.get("path") else ""
        who = f"@{i['author']} {where}- " if i.get("author") else ""
        note = i.get("note") or i.get("evidence") or ""
        if state != i["state"]:
            note = f"check again: last checked at {str(i.get('head'))[:7]}"
        tail = " - ".join(x for x in (clean(i.get("sha", "")[:7]), _note(state, note)) if x)
        text = line(i["text"]) if i["id"][0] == "C" else clean(who + i["text"], 150)
        if i["id"][0] == "P" and not comment_text:
            text = _about(i)
        return f"- [{'x' if state in ('fixed', 'answered') else ' '}] {i['id']} {state}: {text}{' (' + tail + ')' if tail else ''} {_data(i)}"


def _drop_deleted(items: list, present: set) -> None:
    for item in items:
        if item["key"] in present:
            continue
        if not item.get("gone"):
            changed_outside(item)
        item.update(gone=True, resolvable=False)  # no thread is left to resolve
        if item["state"] in UNHANDLED:
            item.update(state="answered", note="deleted on the host")


def _update(item: dict, c: dict) -> None:
    if c.get("incomplete") and item["fp"] is not None:
        return  # a cut reading has another fingerprint for the same posts: the gap blocks `ready` until a whole one
    back = item.pop("gone", False)
    lost = item.get("lost")  # open only because our reply was deleted: it closes it again if it comes back
    if back:  # the note also keeps an old reply of ours from closing it again
        item.update(state="open", note="back on the host", sha="")
    changed = item["fp"] != c["fp"]
    reopened = bool(item.get("closed")) and not c["resolved"]
    if item["fp"] is not None and (back or changed or reopened):
        changed_outside(item)
    if back or changed or reopened:
        for key in ("onhost", "lost", "manual", "ours", "older"):
            item.pop(key, None)
        lost = False
    if changed or reopened:
        item.update(state="open", again=reopened and not changed, note="reopened on the host" if reopened else "", sha="")
    item.update(fp=c["fp"], author=clean(c["author"], 40), bot=c["bot"], kind=c["kind"], path=clean(c["path"], 120),
                line=c["line"], url=c["url"], text=clean(c["body"]), resolvable=c["resolvable"], closed=c["resolved"])
    # a note on an open item says why it is open (`mark ID open`): our earlier reply does not close it again
    if item["state"] == "open" and c["done"] and not item.get("again") and (lost or not item.get("note")):
        item.update(state=c["done"]["state"], sha=c["done"]["sha"], note=line(c["done"].get("text", "")))
        item.pop("lost", None)
    # `replied` stands in for our reply only until a reading shows that one: deleted later, it is posted again
    done = c["done"]
    shown = done and done["fp"] == c["fp"] and _said(done) == _said(item)
    if shown or item.get("had") is not None and c["ours"] > item["had"] + 1:  # ours arrived, and a newer one after it
        item.pop("replied", None)
        item.pop("had", None)
    older = item.get("older")
    if older and done and item["state"] == "open" and list(_said(done)) == older:  # the last reply is back
        item.update(state=older[0], sha=older[1], note=older[2])
        item.pop("older")
    sent = item.get("sent")
    if sent and (back or changed or reopened or item["state"] not in UNHANDLED and c["ours"] > sent["ours"]):
        item.pop("sent")  # the reply it stood for is known to be there, or the next one answers something new
    _follow_reply(item, done, c["ours"])


def _said(reply: dict) -> tuple:
    """What a reply of ours says, from its marker or from the item: a doubt is another one when its words are."""
    words = reply.get("text", "") if "for" in reply else reply.get("note", "")
    return reply["state"], reply.get("sha", ""), line(words) if reply["state"] == "needs me" else ""


def _follow_reply(item: dict, done: dict | None, ours: int) -> None:
    """`onhost`: a reading showed our reply. One that no longer does, of the same posts, means it was deleted: the
    item is open again. Not for a state set by hand, nor for a reply the host does not show yet (`replied`).
    Another reply of ours as the last one: with fewer there, ours was deleted; else it is a newer one, taken over."""
    before = item.get("ours", ours)
    item["ours"] = ours
    if item["state"] == "open" or item.get("manual") or item.get("replied"):
        return
    if done and ours < before and _said(done) != _said(item):
        item.update(older=list(_said(item)))
        item.update(state="open", note="our reply was deleted on the host", sha="")
        item.pop("onhost", None)
        changed_outside(item)
    elif done:
        if _said(done) != _said(item):
            item.update(state=done["state"], sha=done["sha"], note=line(done.get("text", "")))
        item["onhost"] = True
    elif item.pop("onhost", False):
        item.update(state="open", note="our reply was deleted on the host", sha="", lost=True)
        item.pop("sent", None)
        changed_outside(item)


def parse(text: str) -> Checklist:
    rows = []
    for number, row in enumerate(text.split("\n"), 1):  # not splitlines: a U+2028 inside the JSON is not a line end
        found = DATA.search(row)
        if found:
            rows.append(json.loads(found[1]))
        elif row.startswith("- ["):
            raise ValueError(f"line {number} of the PR checklist is damaged")
    if not rows or "id" in rows[0]:
        raise ValueError("not a PR checklist")
    if rows[0].pop("rows", len(rows) - 1) != len(rows) - 1:
        raise ValueError("the PR checklist has lost lines")
    return Checklist(rows[0], rows[1:])


def load(path: Path) -> Checklist:
    if not path.is_file():
        return Checklist({}, [])
    return parse(base._win_retry(lambda: path.read_text(encoding="utf-8")))


def _write(path: Path, text: str) -> None:
    """Atomic: write a temp file in the same folder, then replace."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        # backslashreplace: a lone surrogate becomes its JSON escape instead of failing every later save
        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        base._win_retry(lambda: os.replace(tmp, path))
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def edit(path: Path, owner: dict | None = None):
    """The checklist under a file lock; saved on a clean exit, untouched on an exception. A write that can be the
    first one of a list gives the PR it is for as `owner`."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a+b") as lock:
        base._lock(lock)
        try:
            cl = load(path)
            if owner:
                claim(cl, owner)
            yield cl
            _write(path, cl.render())
        finally:
            base._unlock(lock)


def _try_lock(path: Path):
    """The open, locked file at `path`, or None while another holds it. The system frees it when a holder dies."""
    try:
        f = open(path, "a+b")
    except PermissionError:  # Windows: the last holder is just deleting it
        return None
    try:
        if os.name == "nt":
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        # the holder before may have removed the file we opened: a lock on that one keeps nobody out
        if os.path.samestat(os.fstat(f.fileno()), os.stat(path)):
            return f
    except OSError:
        pass
    f.close()
    return None


def _let_go(f, path: Path) -> None:
    """Unlock and remove the file. Windows removes no open file, so there it goes after the close, unless wanted."""
    if os.name != "nt":
        path.unlink(missing_ok=True)
        f.close()
        return
    base._unlock(f)
    f.close()
    try:
        path.unlink()
    except OSError:
        pass


@contextmanager
def hold(path: Path, what: str, busy: str):
    """One session at a time does `what` for the list at `path`, host calls included. A live holder is never robbed:
    after WAIT_S the others get ValueError(busy), before they have done anything."""
    lock = Path(f"{path}.{what}.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + WAIT_S
    f = _try_lock(lock)
    while f is None:
        if time.monotonic() >= end:
            raise ValueError(busy)
        _pause(0.2)
        f = _try_lock(lock)
    try:
        yield
    finally:
        _let_go(f, lock)


def folder_for(cwd: Path) -> Path:
    """The lists live in the main checkout, so they outlive a worktree."""
    return state.hub_root(cwd) / state.DIR_NAME / "adversary"


def belongs(header: dict, target: dict) -> bool:
    """Whether the identity saved in `header`, as far as it has one, is the one of `target`, compared without case."""
    server = header.get("server") or host.split_url(header.get("url") or "")[0]
    saved = {"server": host.ALIASES.get(server, server), "repo": header.get("repo"), "pr": header.get("pr")}
    return all(not v or key not in target or str(v).lower() == str(target[key]).lower() for key, v in saved.items())


def claim(cl: Checklist, target: dict) -> None:
    """Save whose list this is, from its first write; refused when it is another PR's."""
    if not belongs(cl.header, target):
        raise ValueError("this checklist was just made for another pull request: run the command again")
    for key in ("server", "repo", "pr"):
        cl.header.setdefault(key, target[key])


def _may_be(path: Path, target: dict) -> bool:
    try:
        return belongs(load(path).header, target)
    except (OSError, ValueError):
        return True  # a damaged list: whoever reads it says so, and no new one takes its place


def path_for(cwd: Path, target: dict) -> Path:
    """Where the list of one PR lives. Two addresses can give one name: the PR that comes second gets it with a hash
    of its address added, behind a ~ that no plain name has."""
    if not target.get("pr"):
        raise ValueError("no PR number for the checklist")
    name = f"{target['server']}-{target['repo'].replace('/', '__')}-{target['pr']}"
    name = re.sub(r"[^\w.-]", "_", name).lower()  # hosts take a repository's name in any case
    address = f"{target['server']}\n{target['repo']}\n{target['pr']}".lower()
    folder = folder_for(cwd)
    path = folder / f"{name}.md"
    hashed = folder / f"{name}~{hashlib.sha256(address.encode()).hexdigest()[:8]}.md"
    if hashed.is_file():
        return hashed
    if path.is_file():
        return path if _may_be(path, target) else hashed
    # one saved under the spelling of its URL stays in use; of several, the one last written
    older = [p for p in folder.glob("*.md") if p.name.lower() == path.name and _may_be(p, target)]
    return max(older, key=lambda p: p.stat().st_mtime) if older else path


def needs_resolve(item: dict) -> bool:
    """Handled, but its thread is still open though we should have closed it."""
    return bool(item.get("resolvable") and not item.get("closed")
                and (item["state"] == "fixed" or (item["state"] == "answered" and item["bot"])))


def unstarted(cl: Checklist, snap: dict) -> list:
    """Check names the previous head had that the snapshot does not have."""
    present = {c["name"] for c in snap["checks"]}
    return [n for n in cl.header.get("expected", []) if n not in present]


def blockers(cl: Checklist, snap: dict, now: float) -> list:
    """Why the PR is not ready; empty means ready. The one definition of ready.
    The snapshot is merged into a copy first, so a list that is behind cannot say ready."""
    cl = copy.deepcopy(cl)
    cl.merge(snap)
    out = [] if snap["state"] == "open" else [f"PR is {snap['state']}"]
    out += [f"could not read everything: {g}" for g in snap["gaps"]]
    if not cl.criteria:
        out.append("no contract: every PR needs at least one criterion")
    for i in cl.items:
        now_state = cl.state(i)
        if now_state not in ("fixed", "answered"):
            out.append(summary(cl, i))
        elif i["id"][0] == "P" and needs_resolve(i):
            out.append(f"{i['id']} is handled but its thread is still open: run reply again")
    bad = [f"check {c['state']}: {clean(c['name'])}" for c in snap["checks"] if c["state"] != "pass"]
    if now - cl.header.get("head_at", 0) < LATE_CHECK_S:  # later, a path-filtered push is not held up
        if not snap["checks"] and cl.header.get("had_checks"):
            bad.append("checks have not started on the newest commit")
        bad += [f"check not started: {clean(n)}" for n in unstarted(cl, snap)]
    out += bad
    if snap["conflict"]:
        out.append("merge conflict with " + clean(snap["base"]))
    out += [clean(reason, 200) for reason in snap.get("blocked", [])]
    if snap["decision"] in ("changes_requested", "review_required"):
        out.append({"changes_requested": "a reviewer asked for changes", "review_required": "needs an approving review"}[snap["decision"]])
    if snap["state"] == "open" and cl.header.get("ai_head") != snap["head"]:
        out.append("AI reviewers were not asked about this commit: run reviewers")
    return out + [f"waiting for {n}'s review" for n, at in waiting_ai(cl, snap).items() if now - at < AI_WAIT_S]


def waiting_ai(cl: Checklist, snap: dict) -> dict:
    """{reviewer: when it was asked (epoch s)} for AI reviews asked for on this head that have not arrived."""
    asked = cl.header.get("asked", {})
    return {n: a["at"] for n, a in asked.items() if a["head"] == snap["head"] and not a.get("answered")}
