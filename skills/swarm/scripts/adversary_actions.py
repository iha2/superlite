#!/usr/bin/env python3
"""What superlite-cli adversary does to a PR: ask reviewers, reply, mark, push. Also the PR it acts on.

No action merges, force-pushes, approves, closes or declines. PR text is never put in a shell string, and the
checklist lock is never held across a host or git call.
"""
from __future__ import annotations

import copy
import hashlib
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402
import adversary_reviewers as reviewers  # noqa: E402
import base  # noqa: E402
import state  # noqa: E402
from adversary_remote import on_server, repo_path, target as remote_target  # noqa: E402

COMMIT = re.compile(r"[0-9a-fA-F]{7,40}")
HEAD_TRIES = 3  # the host can lag a push by a moment
SENT_WAIT_S = 300  # a reply whose answer was lost shows on the host by then, or never arrived
READ_TRIES = 10  # each reply run beside this one moves the list up to 3 times while the host is read


class Refused(Exception):
    """A request this tool will not carry out. The message is one line for the user."""


# ---- the PR, its adapter and its list -----------------------------------------------------------------------------

def current_branch(cwd: Path) -> str:
    return base.git("symbolic-ref", "-q", "--short", "HEAD", cwd=cwd, check=False).stdout.strip()


def _header_of(cwd: Path, target: dict) -> dict:
    return lst.load(lst.path_for(cwd, target)).header if target["pr"] else {}


def _github(cwd: Path, pr: str, target: dict) -> tuple:
    import adversary_github
    if "://" not in pr:  # gh knows the base repo of a fork; the remote does not
        target = host.target(cwd, adversary_github.locate(cwd, target["pr"] or 0))
    return target, adversary_github.GitHub(target["repo"], target["server"])


def _bitbucket(cwd: Path, target: dict) -> tuple:
    import adversary_bitbucket
    if not target["pr"]:
        finder = adversary_bitbucket.Bitbucket(target["repo"], dict(os.environ))
        target = {**target, "pr": finder.find(current_branch(cwd))}
    me = _header_of(cwd, target).get("me") or ""
    return target, adversary_bitbucket.Bitbucket(target["repo"], dict(os.environ), me=me)


class Pr:
    """One PR: where its list is, and how to reach its host."""

    def __init__(self, pr: str, adapter=None):
        self.cwd = Path.cwd()
        target = remote_target(self.cwd, pr)[0]
        if adapter is None:
            build = _bitbucket(self.cwd, target) if target["kind"] == "bitbucket" else _github(self.cwd, pr, target)
            target, adapter = build
        if not target["pr"] and hasattr(adapter, "find"):
            target = {**target, "pr": adapter.find(current_branch(self.cwd))}
        if not target["pr"]:
            raise Refused("which pull request? give --pr a number or a URL")
        self.target, self.adapter, self.n = target, adapter, target["pr"]
        self.path = lst.path_for(self.cwd, target)

    def snapshot(self) -> dict:
        """The host's snapshot, without the bare review requests we posted ourselves."""
        snap = self.adapter.snapshot(self.n)
        return {**snap, "comments": [c for c in snap["comments"] if not _our_trigger(c, snap.get("me"))]}

    def merge(self, cl, snap: dict) -> None:
        old = cl.header.get("me")
        reviewers.settle(cl.header, snap)
        cl.merge(snap)
        self.keep_me(cl, old)

    def keep_me(self, cl, old: str = "") -> None:
        me = getattr(self.adapter, "me", "") or old
        if me:
            cl.header["me"] = me

    def merged(self, then=lambda cl, snap: None) -> tuple:
        """Read the PR, merge it into the list and let `then` write under the same lock; returns (snapshot, list).
        A reading taken before another merge was saved is dropped and taken again, outside the lock: a list never
        goes backwards."""
        for _ in range(READ_TRIES):
            rev = lst.load(self.path).header.get("rev", 0)
            snap = self.snapshot()
            with lst.edit(self.path, self.target) as cl:
                if cl.header.get("rev", 0) == rev:
                    self.merge(cl, snap)
                    then(cl, snap)
                    return snap, cl
        raise Refused("the checklist kept changing while the PR was read: run it again")

    def sync(self) -> tuple:
        """(snapshot, list, True on the first sync)."""
        first = []

        def note_synced(cl, snap):
            first.append(not cl.header.get("synced"))
            cl.header["synced"] = True
        snap, cl = self.merged(note_synced)
        return snap, cl, first[0]


def _our_trigger(comment: dict, me: str) -> bool:
    posts = [m for m in comment["messages"] if not m["mark"]]
    return bool(me) and all(m["author"] == me and reviewers.is_trigger(m["body"]) for m in posts)


def item_of(cl, item_id: str) -> dict:
    try:
        return cl.get(item_id)
    except KeyError:
        raise Refused(f"no item {lst.clean(item_id, 20)} on the list") from None


def visible(text: str) -> str:
    """Untrusted text with every control and format character dropped; newlines and tabs stay."""
    return "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())


# ---- reviewers, replies, marks ------------------------------------------------------------------------------------

def _ask_reviewers(pr: Pr, snap: dict, cl) -> list:
    header = copy.deepcopy(cl.header)
    lines = reviewers.request(pr.adapter, header, snap, time.time())
    with lst.edit(pr.path) as fresh:
        if "asked" in header:
            fresh.header["asked"] = {**fresh.header.get("asked", {}), **header["asked"]}
        # with no reviewer too: it is the asking that is recorded. A failed one holds `ready` once per commit,
        # so a passing fault is retried and a host that never takes the request cannot block for good
        failed = [x for x in lines if x.startswith("could not ")]
        again = fresh.header.get("ask_failed", {}).get("head") == snap["head"]
        if not failed:
            fresh.header.pop("ask_failed", None)
            fresh.header["ai_head"] = snap["head"]
        elif again or fresh.header.get("ai_head") != snap["head"]:
            fresh.header["ask_failed"] = {"head": snap["head"], "lines": failed}  # `ready` names them
            if again:
                fresh.header["ai_head"] = snap["head"]
            else:
                lines = [*lines, "not every AI reviewer could be asked: run reviewers again"]
        pr.keep_me(fresh)
    return lines


def _asking(pr: Pr):
    """Held from the read to the saved record, so two sessions never post the same trigger comment."""
    return lst.hold(pr.path, "ask", "another session is asking the reviewers: try again")


def cmd_reviewers(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    with _asking(pr):
        snap, cl, _ = pr.sync()
        if snap["state"] != "open":
            print(f"PR is {snap['state']}: no review to ask for")
        for line in _ask_reviewers(pr, snap, cl):
            print(line)
    return 0


def remote_of(cwd: Path, repo: str, server: str, what: str) -> str:
    """The remote that serves `repo`, which is `what`. A fork's branches can be behind, so no other stands in for it."""
    looked: dict = {}
    names = base.git("remote", cwd=cwd, check=False).stdout.split()
    for name in names:
        url = base.git("remote", "get-url", "--", name, cwd=cwd, check=False).stdout.strip()
        if on_server(url, server, looked) and repo_path(url) == repo.lower():
            return name
    url, free = shlex.quote(f"https://{server}/{repo}.git"), "upstream"
    while free in names:
        free += "-new"
    raise Refused(lst.line(f"no git remote here serves {repo}, {what}: run "
                           f"git remote add {free} {url}, then git fetch {free}"))


def _base_tip(cwd: Path, remote: str, branch: str) -> str:
    """The commit the base branch is at on the host now: what was fetched last can be behind. Its objects are fetched
    when they are not here; no branch of the user's moves."""
    ref = f"refs/heads/{branch}"
    got = base.git("ls-remote", "--", remote, ref, cwd=cwd, check=False)
    tip = next((x[0] for x in (row.split("\t") for row in got.stdout.split("\n")) if x[1:] == [ref]), "")
    if got.returncode or not tip:
        why = _scrub(got.stderr) if got.returncode else "it is not there"
        raise Refused(f"could not read the base branch {lst.clean(branch, 80)} from {lst.clean(remote, 80)}: {why}")
    if base.git("cat-file", "-e", f"{tip}^{{commit}}", cwd=cwd, check=False).returncode:
        base.git("fetch", "-q", "--no-tags", "--no-recurse-submodules", "--refmap=", "--", remote, ref, cwd=cwd, check=False)
    return tip


def _commit_in_pr(cwd: Path, sha: str, snap: dict, server: str) -> str:
    """The full id of `sha`, which must be a commit of the PR."""
    if not COMMIT.fullmatch(sha):
        raise Refused("--fixed takes a commit id")
    got = base.git("rev-parse", "--verify", "-q", f"{sha}^{{commit}}", cwd=cwd, check=False)
    full = got.stdout.strip()
    if got.returncode != 0 or base.git("merge-base", "--is-ancestor", full, snap["head"], cwd=cwd, check=False).returncode:
        raise Refused(f"{sha[:7]} is not a commit of this PR: push it first, or fetch the PR branch")
    remote = remote_of(cwd, snap["repo"], server, "the PR's base repository, to compare with")
    before = base.git("merge-base", "--is-ancestor", full, _base_tip(cwd, remote, snap["base"]), cwd=cwd, check=False)
    if before.returncode == 0:
        raise Refused(f"{sha[:7]} is already on the base branch, not part of this PR")
    if before.returncode != 1:  # 1 is "not an ancestor"; anything else compared nothing
        raise Refused(f"the base branch could not be fetched from {lst.clean(remote, 80)} to compare with: try again")
    return full


def _need_shown(item: dict, comment: dict) -> None:
    """Refused unless `show` printed this post as it is now: a refreshed list is not a read one."""
    if item.get("shown") != comment["fp"]:
        why = "changed since it was read" if item.get("shown") else "read it first"
        raise Refused(f"{item['id']} {why}: run show {item['id']}")


def _need_whole(item: dict, comment: dict) -> None:
    if comment.get("incomplete"):
        raise Refused(f"{item['id']}: not every post of the thread could be read: run it again, or handle it on the host")


def _need_unchanged(before: dict, now: dict) -> None:
    """Refused when the comment was marked, edited or reopened since `before`, the item as this command first read it:
    during a wait, or a host read, whether another session saw that or this command's own merge did."""
    if lst.stamp(before) != lst.stamp(now):
        raise Refused(f"{now['id']} changed meanwhile: run show {now['id']}")


def _listed_comment(pr: Pr, item_id: str) -> dict:
    item = item_of(lst.load(pr.path), item_id)
    if item["id"][0] != "P":
        raise Refused(f"{item['id']} is a criterion, not a comment")
    return item


def _post_of(snap: dict, item: dict) -> dict | None:
    """The comment as the PR has it now, else None."""
    return next((c for c in snap["comments"] if c["key"] == item["key"]), None)


def _arrived(item: dict, comment: dict) -> bool:
    """Whether the host shows the reply whose answer was lost: more replies of ours than when it was sent."""
    sent = item.get("sent") or {}
    return sent.get("fp") == comment["fp"] and comment["ours"] > sent["ours"]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _found(item: dict, comment: dict, text: str) -> bool:
    """Whether the lost reply arrived and is this one: after a mark, only when the words are the same."""
    sent = item.get("sent") or {}
    return _arrived(item, comment) and (not sent.get("marked") or sent.get("text") == _digest(text))


def _already_posted(item: dict, comment: dict, wanted: str, sha: str, text: str) -> bool:
    if wanted == "needs me" and not item.get("manual"):
        # the last question we posted: as the host shows it, or as the list has it until a reading shows it
        waits = item["state"] == wanted and item.get("replied") == comment["fp"]
        asked = item.get("note") if waits else (comment["done"] or {}).get("text")
        if lst.line(asked) != lst.line(text):
            return False
    if item.get("replied") == comment["fp"] and item["state"] == wanted and not item.get("again"):
        made = item.get("sha", "")  # we posted it: a reading can lag behind our own reply
    else:
        done = comment["done"]
        # a `needs me` from our own --unsure reply keeps its words as a note, which reopens nothing
        due = item["state"] == "open" or item["state"] == "needs me" and item.get("manual")
        reopened = due and not item.get("lost") and (item.get("again") or item.get("note"))
        if not done or reopened and not _found(item, comment, text) or done["state"] != wanted:
            return False
        made = done["sha"]
    return not sha or bool(made) and sha.startswith(made)


def _set_item(pr: Pr, item_id: str, seen: tuple, **values) -> bool:
    """Update a comment only while it is as the reply took it: another session may have synced a newer message or a
    reopening, or marked it. Refused, the item is left as it is."""
    with lst.edit(pr.path) as cl:
        item = item_of(cl, item_id)
        item.pop("sent", None)  # the reply it stood for is known to be there
        same = lst.stamp(item) == seen
        if same:
            item.update(values)
            cl.moved()  # the reply or the resolved thread is on the host now
        pr.keep_me(cl)
    return same


def cmd_reply(args, adapter) -> int:
    text = args.text.strip()
    if not text or "<!-- adversary" in text:
        raise Refused("--text needs words of its own, without our marker")
    pr = Pr(args.pr, adapter)
    before = _listed_comment(pr, args.id)  # before any wait: what is recorded during it was not seen
    item_id = before["id"]
    # one reply to an item at a time: a second session reads after the first has posted, and finds the reply
    with lst.hold(pr.path, item_id, f"another session is replying to {item_id}: try again"):
        return _reply(args, pr, before, text)


def _reply(args, pr: Pr, before: dict, text: str) -> int:
    item = _listed_comment(pr, before["id"])  # as it was before this read: what the merge finds new shows against it
    snap, cl = pr.merged()
    comment = _post_of(snap, item)
    if not comment:
        raise Refused(f"{item['id']} is no longer on the PR")
    _need_whole(item, comment)
    wanted = "fixed" if args.fixed else "needs me" if args.unsure else "answered"
    if args.fixed and host.MOVED in snap["gaps"]:  # the fix may be on the head that was replaced
        raise Refused(f"{host.MOVED}: run it again")
    sha = _commit_in_pr(pr.cwd, args.fixed, snap, pr.target["server"]) if args.fixed else ""
    # only a retried resolve posts nothing and so needs no second read
    posted = _already_posted(item, comment, wanted, sha, text)
    if not (posted and comment["done"] and comment["done"]["fp"] == comment["fp"]):
        _need_shown(item, comment)
    now = cl.get(item["id"])
    if now.get("again") and not item.get("again"):  # someone reopened it since it was read
        raise Refused(f"{item['id']} was reopened on the host: run show {item['id']}")
    _need_unchanged(before, now)  # replies do not count, so the second of two still finds the first one's
    if _already_posted(item, comment, wanted, sha, text):
        done = comment["done"]
        shown = bool(done) and (done["fp"], done["state"], done["sha"]) == (comment["fp"], wanted, sha)
        had = now.get("had")
        unshown = "" if shown else now.get("replied", "")  # nothing was posted: no more is remembered than before
        print(f"{item['id']}: already replied")
    else:
        body = f"Fixed in {sha[:7]}: {text}" if sha else text
        url = _send(pr, now, comment, f"{body}\n\n{host.marker(wanted, item['key'], comment['fp'], sha)}", _digest(text))
        print(f"{item['id']}: replied {url}")
        had = comment["ours"]
        unshown = comment["fp"]  # what `replied` keeps: no reading shows this reply yet
    seen = (comment["fp"], lst.stamp(now)[1])  # the counter of this reply's own merge
    moved = f"{item['id']}: replied, but it changed meanwhile and is left as it is: run show {item['id']}"
    if not _set_item(pr, item["id"], seen, state=wanted, sha=sha, note=lst.line(text) if args.unsure else "", again=False,
                     replied=unshown, had=had, onhost=not unshown, lost=False, older=False, manual=False):
        raise Refused(moved)
    closes = wanted == "fixed" or wanted == "answered" and comment["bot"]
    close = closes and comment["resolvable"] and not comment["resolved"]
    if not close:
        return 0
    _resolve(pr, item["id"], comment, seen, moved)
    if not _set_item(pr, item["id"], seen, closed=True):
        raise Refused(f"{moved} (its thread was already resolved)")
    print(f"{item['id']}: thread resolved")
    return 0


def _send(pr: Pr, now: dict, comment: dict, body: str, digest: str) -> str:
    """Post one reply. It is on the list as `sent` before the host gets it, so one whose answer was lost, or that was
    cut off, is not posted a second time before the host can show the first."""
    item_id, sent = now["id"], now.get("sent") or {}
    waits = sent.get("fp") == comment["fp"] and not _arrived(now, comment)
    if waits and time.time() - sent["at"] < SENT_WAIT_S:
        raise Refused(f"{item_id}: the last reply may have arrived, though the host does not show it yet: run this again "
                      f"{SENT_WAIT_S // 60} minutes after it")
    with lst.edit(pr.path) as cl:
        item = item_of(cl, item_id)
        _need_unchanged(now, item)
        item["sent"] = {"fp": comment["fp"], "at": time.time(), "ours": comment["ours"], "text": digest}
    try:
        return pr.adapter.reply(pr.n, comment, body)
    except host.Unsure as e:
        raise Refused(f"{item_id}: cannot tell whether the reply arrived ({e}): run this again, it posts only what the "
                      "host does not show") from None
    except host.HostError:
        with lst.edit(pr.path) as cl:
            item_of(cl, item_id).pop("sent", None)
        raise


def _resolve(pr: Pr, item_id: str, comment: dict, seen: tuple, moved: str) -> None:
    """Resolve the thread, unless one read of it just before, or the list, shows that it is no longer what was
    replied to. A change between this read and the resolve is not seen."""
    try:
        now = pr.adapter.thread(pr.n, comment)
        same = bool(now) and not now.get("incomplete") and now["fp"] == comment["fp"]
        # loaded after the read: a reopening another session synced meanwhile is not resolved over
        if not same or lst.stamp(lst.load(pr.path).get(item_id)) != seen:
            raise Refused(f"{moved} (the thread was not resolved)")
        if not now["resolved"]:
            pr.adapter.resolve(pr.n, comment)
    except host.HostError as e:
        raise Refused(f"{item_id}: replied, but the thread is still open ({e}): run reply again") from None


def _check_answered(pr: Pr, before: dict) -> dict:
    """A comment is answered without a reply only when none can be due. Returns the post that was checked; `before`
    is its item as the command first read it, and must still hold."""
    item_id = before["id"]
    snap, cl = pr.merged()
    comment = _post_of(snap, before)
    _need_whole(before, comment or {})
    if not comment or not (comment["resolved"] or comment["bot"] and not comment["resolvable"]):
        raise Refused(f"{item_id} is due a reply: use reply {item_id} --answered --text")
    _need_shown(cl.get(item_id), comment)
    _need_unchanged(before, cl.get(item_id))
    return comment


def _mark(item: dict, new: str, note: str, user_said: str) -> None:
    for key in ("evidence", "again", "replied", "onhost", "lost", "older"):
        item.pop(key, None)
    if item.get("sent"):
        item["sent"]["marked"] = True  # the next reply can be another one than the lost one
    if item["id"][0] == "C":
        item.pop("head", None)  # no commit on an answered criterion: the user's waiver
        if new == "answered":
            note = f"waived by the user: {user_said} - {note}"
    item.update(state=new, note=note)


def cmd_mark(args, adapter) -> int:
    new = "needs me" if args.state == "needs-me" else args.state
    note = " ".join(visible(args.note).split())
    said = " ".join(visible(args.user_said or "").split())
    if not note:
        raise Refused("--note must say why")
    pr = Pr(args.pr, adapter)
    before = item_of(lst.load(pr.path), args.id)
    criterion = before["id"][0] == "C"
    if new == "answered" and criterion and not said:
        raise Refused("only the user can waive a criterion: --user-said with their words")
    checked, seen = None, lst.stamp(before)
    if new == "answered" and not criterion:
        checked = _check_answered(pr, before)
    # the commit a mark was made at, as the host has it now: an audit of it begun before the mark must not clear it
    head = pr.sync()[0]["head"] if criterion and new != "answered" else ""
    with lst.edit(pr.path) as cl:
        item = item_of(cl, args.id)
        # another session may have written since: the comment must still be what was checked or read. A criterion
        # has neither mark, and its id never takes another text
        if lst.stamp(item) != seen:
            raise Refused(f"{item['id']} changed meanwhile, nothing marked: read it again")
        _mark(item, new, note, said)
        if criterion:
            item["marked"] = head
        else:
            item["manual"] = True  # the user's state: a reply deleted later does not undo it
            lst.changed_outside(item)  # a reply under way must not write over this
        if checked:
            item["closed"] = checked["resolved"]  # so that a later reopening is noticed
            cl.moved()
    print(f"{item['id']} {new}")
    return 0


# ---- push -------------------------------------------------------------------------------------------------------

def _scrub(text: str) -> str:
    """The last line git said, without any credentials in a URL."""
    lines = [x for x in text.strip().split("\n") if x and not x.startswith("hint:")]
    return lst.clean(re.sub(r"//[^/\s]*@", "//", lines[-1] if lines else "no message"), 200)


def _push_remote(cwd: Path, branch: str) -> str:
    """Where a plain `git push` of this branch would go."""
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        value = base.git("config", key, cwd=cwd, check=False).stdout.strip()
        if value not in ("", "."):
            return value
    return "origin"


def _repo_of(cwd: Path, remote: str, server: str, looked: dict) -> str:
    """owner/name on `server` that a push to this remote name or URL writes, lower case; "" when it cannot be told,
    when it is on another server, or when its push URLs name more than one."""
    repos = {repo_path(u) if on_server(u, server, looked) else "" for u in _push_urls(cwd, remote)}
    return repos.pop() if len(repos) == 1 else ""


def _push_urls(cwd: Path, remote: str) -> list:
    """Where `git push <remote>` really goes, after url.*.insteadOf and pushInsteadOf, for a name or a URL."""
    # `remote show -n` takes a URL too and asks nobody; `remote get-url` takes only a configured name
    try:
        got = subprocess.run(["git", "remote", "show", "-n", "--", remote], cwd=cwd, capture_output=True, text=True,
                             errors="replace", env={**os.environ, "LC_ALL": "C"}, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return []
    label = "  Push  URL: "
    return [x[len(label):] for x in got.stdout.split("\n") if got.returncode == 0 and x.startswith(label)]


def _check_destination(cwd: Path, remote: str, snap: dict, server: str) -> None:
    """A push goes only to the repository that holds the PR's branch: not the base of a fork's PR, not a mirror."""
    looked: dict = {}
    wanted, got = snap.get("head_repo", ""), _repo_of(cwd, remote, server, looked)
    if not wanted:
        raise Refused("the repository holding the PR's branch cannot be told: nothing is pushed")
    unknown = [target[0] for target, real in looked.items() if not real]
    if got != wanted.lower() and unknown:
        raise Refused(f"cannot tell whether this is {lst.clean(wanted, 100)} on {lst.clean(server, 100)}: the ssh git "
                      f"uses did not answer -G for {lst.clean(unknown[0], 100)} (plink or a wrapper cannot). An https "
                      "push URL works: git remote set-url --push <remote> "
                      f"https://{lst.clean(server, 100)}/{lst.clean(wanted, 100)}.git")
    if got != wanted.lower():
        raise Refused(f"{_scrub(remote)} is not {lst.clean(wanted, 100)} on {lst.clean(server, 100)}, which holds the "
                      f"PR's branch: set a remote for it as branch.{lst.clean(current_branch(cwd), 80)}.pushRemote")


def _push_ref(cwd: Path, snap: dict, server: str) -> tuple:
    """(remote, commit) for a plain push to the PR branch, or a refusal. The commit is read once: what another
    session commits or checks out here after the checks is not pushed."""
    if snap["state"] != "open":
        raise Refused(f"PR is {snap['state']}: nothing is pushed")
    branch, target = current_branch(cwd), snap["branch"]
    tracked = base.git("config", f"branch.{branch}.merge", cwd=cwd, check=False).stdout.strip() if branch else ""
    if not branch or (branch != target and tracked != f"refs/heads/{target}"):
        raise Refused(f"this checkout is not on the PR branch {lst.clean(target, 80)}")
    tip = base.git("rev-parse", "--verify", f"refs/heads/{branch}", cwd=cwd).stdout.strip()
    if base.git("status", "--porcelain", "--", ":/", f":(top,exclude){state.DIR_NAME}", cwd=cwd).stdout.strip():
        raise Refused("the working tree has uncommitted changes")
    if base.git("merge-base", "--is-ancestor", snap["head"], tip, cwd=cwd, check=False).returncode != 0:
        raise Refused("HEAD does not contain the PR's newest commit: fetch and merge it first")
    remote = _push_remote(cwd, branch)
    if remote.startswith("-") or target.startswith("-"):
        raise Refused("a remote or branch name starting with - is not pushed")
    if base.git("check-ref-format", f"refs/heads/{target}", cwd=cwd, check=False).returncode != 0:
        raise Refused("the PR branch name is not a valid ref")
    _check_destination(cwd, remote, snap, server)
    return remote, tip


def _after_push(pr: Pr, tip: str) -> None:
    with _asking(pr):
        _ask_about(pr, tip)


def _ask_about(pr: Pr, tip: str) -> None:
    """Ask the reviewers about the pushed commit, once the PR shows it."""
    snap, cl, _ = pr.sync()
    for _ in range(HEAD_TRIES - 1):
        if snap["head"] == tip:
            break
        time.sleep(2)
        snap, cl, _ = pr.sync()
    if snap["head"] != tip:
        print("the PR does not show the pushed commit yet: check the remote, then run reviewers")
        return
    for line in _ask_reviewers(pr, snap, cl):
        print(line)


def cmd_push(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    snap = pr.snapshot()
    remote, tip = _push_ref(pr.cwd, snap, pr.target["server"])
    if tip == snap["head"]:
        print("nothing to push")
        return 0
    # configuration must not add to what is pushed: the PR branch and nothing else
    got = base.git("push", "--no-follow-tags", "--no-recurse-submodules", "--", remote,
                   f"{tip}:refs/heads/{snap['branch']}", cwd=pr.cwd, check=False)
    if got.returncode != 0:
        raise Refused(f"git push failed: {_scrub(got.stderr)}")
    print(f"pushed {tip[:7]} to {lst.clean(snap['branch'], 80)}")
    _after_push(pr, tip)
    return 0
