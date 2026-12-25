"""Watch a PR: one line per event, compared with the checklist, so a restart repeats nothing handled and misses nothing.

Lines carry ids, names and places only, never comment text.
"""
from __future__ import annotations

import copy
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402
import adversary_reviewers as reviewers  # noqa: E402

EXIT = {"event": 0, "error": 2, "closed": 3, "timeout": 4}
TRIES = 5  # failed reads in a row before an outage is said


def _comment_events(cl: lst.Checklist, after: lst.Checklist) -> list:
    before = {i["id"]: (i["fp"], i["state"]) for i in cl.comments}
    out = []
    for i in after.comments:
        old = before.get(i["id"])
        if i["state"] == "open" and (old is None or old[0] != i["fp"] or old[1] != "open"):
            where = f" at {i['path']}:{i['line']}" if i["path"] else ""
            why = ": our reply was deleted" if i.get("lost") or i.get("older") else ""
            out.append((f"{i['key']} {i['fp']} {i.get('again')} {i.get('lost')}",
                        f"{i['kind']} {i['id']} from @{i['author']}{where}{why}"))
    return out


def _check_events(cl: lst.Checklist, snap: dict, awaited: bool, seen: dict) -> list:
    head = snap["head"]
    was = cl.header.get("checks", {}) if head == cl.header.get("head") else {}
    # a saved failure seen running or passing since is a rerun: its next failure is news
    for c in snap["checks"]:
        if was.get(c["name"]) != "fail":
            seen.pop((head, c["name"]), None)
        elif c["state"] != "fail":
            seen[(head, c["name"])] = True
    out = [(f"{head} fail {c['name']}", f"check failed: {lst.clean(c['name'], 80)}") for c in snap["checks"]
           if c["state"] == "fail" and (was.get(c["name"]) != "fail" or (head, c["name"]) in seen)]
    green = bool(snap["checks"]) and all(c["state"] == "pass" for c in snap["checks"]) and not awaited
    # news unless the list already saw these same checks all passing, and none was seen running or failing since
    listed = bool(was) and all(s == "pass" for s in was.values()) and all(c["name"] in was for c in snap["checks"])
    if not listed:
        seen.pop(("rerun", head), None)
    elif any(c["state"] != "pass" for c in snap["checks"]):
        seen["rerun", head] = True
    if green and (not listed or ("rerun", head) in seen):
        out.append((f"{head} green", "all checks passed"))
    return out


def _review_events(cl: lst.Checklist, snap: dict) -> list:
    """Reviews the list has not seen. Ours are left out: a reply in a thread counts as one."""
    known = set(cl.header.get("reviews", []))
    new = [r for r in snap.get("reviews", []) if r["author"] != snap.get("me") and lst.review_key(r) not in known]
    return [(f"review {lst.review_key(r)}", f"new review from @{lst.clean(r['author'], 40)}") for r in new]


def _late_reviews(cl: lst.Checklist, after: lst.Checklist, snap: dict, now: float) -> list:
    """Asked reviews whose wait ended since the list was last synced."""
    reviewers.settle(after.header, snap)
    out = []
    for name, at in lst.waiting_ai(after, snap).items():
        end = at + lst.AI_WAIT_S
        if now >= end and cl.header.get("synced_at", 0) < end:
            out.append((f"late {name} {at}", f"no review from {lst.clean(name, 40)} after {lst.AI_WAIT_S // 60} min"))
    return out


def events(cl: lst.Checklist, snap: dict, now: float, seen: dict) -> list:
    """[(key, line)]: what the snapshot and the clock have that the checklist does not. `seen` is this run's memory: when it
    first saw each head the list has not synced, and which saved results it saw run again."""
    if snap["state"] != "open":
        return [(snap["state"], f"PR {snap['state']}")]
    head = snap["head"]
    after = copy.deepcopy(cl)
    after.merge(snap)
    since = cl.header.get("head_at", 0) if head == cl.header.get("head") else seen.setdefault(head, now)
    end = since + lst.LATE_CHECK_S
    missing = lst.unstarted(after, snap)
    out = [(head, f"new commit {head[:7]}")] if head != cl.header.get("head") else []
    out += _comment_events(cl, after)
    out += _review_events(cl, snap)
    out += _check_events(cl, snap, bool(missing) and now < end, seen)
    if missing and now >= end and cl.header.get("synced_at", 0) < end:
        out.append((f"{head} unstarted", f"checks that did not start: {len(missing)}"))
    if snap["decision"] != cl.header.get("decision"):
        out.append((f"decision {snap['decision']}", f"review decision: {snap['decision']}"))
    if snap["conflict"] is not None:
        seen["conflict", head] = snap["conflict"]
    if seen.get(("conflict", head)) and not cl.header.get("conflict"):  # a reading that cannot tell changes nothing
        out.append((f"{head} conflict", "merge conflict with the base branch"))
    return out + _late_reviews(cl, after, snap, now)


def _why(e: Exception) -> str:
    """Host and system errors say why; a parse error could quote the PR, so only its kind is named."""
    return lst.clean(str(e), 200) if isinstance(e, (host.HostError, OSError)) else type(e).__name__


def watch(read, load, say, every: float, limit: float, first: bool, clock=time.monotonic, sleep=time.sleep,
          now=time.time) -> str:
    """Poll until the PR closes, `limit` seconds pass (None: no limit) or, with `first`, something happens.
    Returns a key of EXIT."""
    end, told, seen, fails = None if limit is None else clock() + limit, set(), {}, 0
    why = ""
    while True:
        try:
            found = events(load(), read(), now(), seen)
            if fails >= TRIES:
                say("reading again")
            fails = 0
            told &= {k for k, _ in found}  # a sync absorbed the rest: it is news if it happens again
        except (host.HostError, OSError, ValueError, LookupError) as e:
            found, fails, why = [], fails + 1, _why(e)
            if fails == TRIES:
                say(f"cannot read the PR ({TRIES} tries): {why}")
        fresh = [(k, line) for k, line in found if k not in told]
        for key, line in fresh:
            told.add(key)
            say(line)
        if any(k in ("merged", "closed") for k, _ in fresh):
            return "closed"
        if first and (fresh or fails >= TRIES):
            return "event" if fresh else "error"
        pause = min(every * 2 ** min(fails, 4), 900)
        if end is not None and clock() + pause > end:
            if not fails:
                return "timeout"
            if fails < TRIES:  # the limit ends during an outage: silence would read as "nothing happened"
                say(f"cannot read the PR ({fails} tries): {why}")
            return "error"
        sleep(pause)
