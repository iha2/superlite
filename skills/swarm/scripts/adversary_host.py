"""What every PR host adapter returns: one normalised snapshot, and the marker that names our own posts. Stdlib only.

A snapshot is a dict: host, repo, pr, url, state (open|merged|closed), title, head, branch, base, me (our name as
posts give it, "" when unknown), conflict (True|False|None when the host does not say), decision
(approved|changes_requested|review_required|none), pending_ai (names), checks [{name, state: pass|fail|pending, url}],
comments [comment()], reviews [{author, head, at, bot, reply_only (GitHub only: the wrapper of a thread reply)}], gaps
(what could not be read), head_repo (owner/name holding the PR branch, "" when gone or unreadable), blocked (why the
host would not merge it now, [] when nothing).
A comment's `ours` is how many replies of ours it has. A GitHub thread comment also has review_head (the commit the
review of its first post was for, "" when not said) and, when not every post could be read, incomplete: True.
"""
from __future__ import annotations

import hashlib
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import base  # noqa: E402

MARK = re.compile(r"<!-- adversary(?::(?P<state>fixed|answered|unsure))?(?P<rest>[^>]*)-->")
FIELD = re.compile(r"\b(sha|for|fp)=(\S+)")
LINK = re.compile(r"\A(?:Re: )?https?://\S+\r?\n\r?\n")  # what an adapter puts before a reply that has no thread
SHA = re.compile(r"\bFixed in ([0-9a-f]{7,40})\b")
NUMBER = re.compile(r"#?([0-9]+)")
SCP = re.compile(r"(?:[^@/:]+@)?(?P<host>[^/:]{2,}):(?P<path>.*)")
DATA_CENTER = re.compile(r"/(?:projects|users)/[^/]+/repos/|^/?scm/")
MOVED = "the PR moved while it was read"  # the gap of a snapshot whose parts are of two heads
ALIASES = {"altssh.bitbucket.org": "bitbucket.org", "ssh.github.com": "github.com"}


class HostError(Exception):
    """The host said no, or could not be reached. The message never holds a token."""


class Unsure(HostError):
    """No usable answer: the host may have done what was asked."""


@contextmanager
def shaped(host_name: str):
    """A host's answer of another shape than the one expected ends as a HostError."""
    try:
        yield
    except (KeyError, IndexError, TypeError, AttributeError):
        raise Unsure(f"{host_name}: an answer did not have the expected shape") from None


def marker(state: str, key: str, fp: str, sha: str = "") -> str:
    state = "unsure" if state == "needs me" else state
    return f"<!-- adversary:{state} for={key} fp={fp}" + (f" sha={sha}" if sha else "") + " -->"


def read_marker(body: str) -> dict | None:
    """{state, sha, for, fp} of our marker in body, else None; a `needs me` one also has text,
    the doubt it posted. The old plugin's bare marker has no `for` or `fp`."""
    m = MARK.search(body or "")
    if not m:
        return None
    out = {"state": m["state"] or "", "sha": "", "for": "", "fp": "", **dict(FIELD.findall(m["rest"]))}
    if out["state"] == "unsure":
        out.update(state="needs me", text=body[:m.start()])
    if not out["state"]:
        old = SHA.search(body)
        out.update(state="fixed" if old else "answered", sha=old[1] if old else "")
    return out


def message(author: str, body: str, at: str, bot: bool = False, me: bool = False, edited: str = "") -> dict:
    """One post. Only a post by the signed-in account can be ours: anyone can paste the marker."""
    return {"author": author, "body": body or "", "at": at, "edited": edited or "", "bot": bot, "mark": read_marker(body) if me else None}


def fingerprint(messages: list) -> str:
    """Changes when someone else posts or edits; our own replies do not change it."""
    text = "\0".join(f"{m['author']}\1{m['body']}" for m in messages if not m["mark"])
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def _changed(messages: list) -> str:
    """When someone else last posted or edited here."""
    return max((m["edited"] or m["at"] for m in messages if not m["mark"]), default="")


def comment(key: str, kind: str, messages: list, url: str = "", path: str = "", line: int | None = None,
            resolved: bool = False, resolvable: bool = False) -> dict | None:
    """One thing on the PR to handle, or None when every post in it is ours."""
    theirs = [m for m in messages if not m["mark"]]
    if not theirs:
        return None
    first, last = theirs[0], messages[-1]
    fp = fingerprint(messages)
    done = last["mark"] if last["mark"] and last["mark"]["fp"] in ("", fp) else None
    if done and not done["fp"] and _changed(messages) > last["at"]:  # a bare old marker says nothing of edits
        done = None
    return {"key": key, "kind": kind, "author": first["author"], "bot": all(m["bot"] for m in theirs), "path": path,
            "line": line, "url": url, "body": first["body"], "messages": messages, "fp": fp, "at": theirs[-1]["at"],
            "resolved": resolved, "resolvable": resolvable, "done": done,
            "ours": sum(1 for m in messages if m["mark"])}


def attach_replies(comments: list, own: list) -> None:
    """Give review bodies and PR comments, which have no thread, the replies we posted as PR comments (`own` messages).
    Only a marker naming its comment counts: the old bare one answers inside its own thread and nowhere else."""
    by_key = {c["key"]: c for c in comments}
    for m in own:
        c = by_key.get(m["mark"]["for"])
        if c and m["mark"]["fp"] == c["fp"]:
            c["done"] = dict(m["mark"])
            if "text" in c["done"]:
                c["done"]["text"] = LINK.sub("", c["done"]["text"], count=1)
            c["ours"] += 1


def by_name(rows) -> list:
    """The checks, one per name: of several with one name the worst."""
    shown: dict = {}
    for row in sorted(rows, key=lambda r: ("fail", "pending", "pass").index(r["state"])):
        shown.setdefault(row["name"], row)
    return [shown[name] for name in sorted(shown)]


def split_url(url: str) -> tuple:
    """(host, path) of a URL or a `git@host:path` remote; ("", "") when it is neither. Drops user, token and port."""
    if "://" not in url:
        m = SCP.fullmatch(url)
        return (m["host"].lower(), m["path"]) if m else ("", "")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return "", ""
    return (host, parts.path) if parts.scheme != "file" else ("", "")


def named(server: str, repo: str, pr: int | None) -> dict:
    server = ALIASES.get(server, server)
    if not server or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise HostError("cannot tell the repository from this address: give the pull request URL")
    return {"kind": "bitbucket" if server == "bitbucket.org" else "github", "server": server, "repo": repo, "pr": pr}


def refuse_data_center(path: str) -> None:
    if DATA_CENTER.search(path):
        raise HostError("Bitbucket Data Center is not supported, only Bitbucket Cloud (bitbucket.org) and GitHub")


def remote_url(cwd: Path) -> str:
    """The URL of the current branch's remote, else of origin."""
    try:
        branch = base.git("symbolic-ref", "-q", "--short", "HEAD", cwd=cwd, check=False).stdout.strip()
        remote = base.git("config", f"branch.{branch}.remote", cwd=cwd, check=False).stdout.strip() if branch else ""
        if "://" in remote or SCP.fullmatch(remote):
            return remote
        name = remote if remote not in ("", ".") else "origin"
        got = base.git("remote", "get-url", "--", name, cwd=cwd, check=False)
    except base.GitError:
        raise HostError("git did not run: give the pull request URL") from None
    if got.returncode != 0:
        raise HostError("no git remote to find the repository from: give the pull request URL")
    return got.stdout.strip()


def target(cwd: Path, pr: str) -> dict:
    """{kind, server, repo, pr} of a PR URL, or of the checkout's remote with `pr` as "", "9" or "#9"."""
    pr = pr.strip()
    if "://" in pr:
        server, path = split_url(pr)
        refuse_data_center(path)
        word = "pull-requests" if server == "bitbucket.org" else "pull"
        m = re.fullmatch(rf"/([^/]+/[^/]+)/{word}/([0-9]+)(?:/.*)?", path)
        if not m:
            raise HostError("not a pull request URL")
        return named(server, m[1], int(m[2]))
    number = NUMBER.fullmatch(pr)
    if pr and not number:
        raise HostError("give the pull request as a number or a URL")
    server, path = split_url(remote_url(cwd))
    refuse_data_center(path)
    return named(server, path.strip("/").removesuffix(".git"), int(number[1]) if number else None)
