"""Bitbucket Cloud through its REST API: read a PR into a snapshot, reply, resolve. Stdlib only."""
from __future__ import annotations

import base64
import http.client
import json
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402

STATE = {"OPEN": "open", "MERGED": "merged", "DECLINED": "closed", "SUPERSEDED": "closed"}
CHECK = {"SUCCESSFUL": "pass", "INPROGRESS": "pending", "FAILED": "fail", "STOPPED": "fail"}
BOT_NAME = re.compile(r"coderabbit|atlassian|rovo", re.I)
SCOPES = "read:pullrequest:bitbucket, read:repository:bitbucket, read:user:bitbucket"
MAX_PAGES = 200
RECENT_PRS = 10
MERGE_GAP = "the merge checks could not be read"
NO_CONFLICT_ANSWER = "Bitbucket has not worked out whether there are merge conflicts"
NOT_SENT = (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)
BUILD_CHECKS = ("require_passing_builds_to_merge", "minimum_successful_builds")
CHECK_WORDS = {"PENDING": "pending", "UNKNOWN": "unknown"}
# decided only as part of the merge: not passed beforehand is their usual state, so only `blocking` counts
AT_MERGE = ("custom_on_merge_check", "merge_queue_check")
LIMITS = ("Bitbucket has no API to request Atlassian's Code Reviewer: set it to \"Every commit\", "
          "or the PR author presses \"Review code\"",
          "failed build logs are only reachable through their links")


class _Refused(host.HostError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class _Broke(_Refused, host.Unsure):
    """A 5xx: the host may have taken the request before it failed."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Bitbucket:
    name = "bitbucket"

    def __init__(self, repo: str, env: dict, api: str = "https://api.bitbucket.org/2.0", me: str = ""):
        self.repo, self.me, self.api = repo, me, api.rstrip("/")
        self._name = ""  # the signed-in account's name, as posts give it
        self.limits = list(LIMITS)
        self._token = (env.get("BITBUCKET_TOKEN") or "").strip()
        self._email = (env.get("BITBUCKET_EMAIL") or "").strip()
        self._open = urllib.request.build_opener(_NoRedirect).open

    # --- transport

    def _auth(self) -> str:
        if not self._token:
            raise host.HostError("set BITBUCKET_TOKEN (and BITBUCKET_EMAIL for an API token) to use Bitbucket")
        if not all(s.isascii() and s.isprintable() for s in (self._token, self._email)):
            raise host.HostError("BITBUCKET_TOKEN or BITBUCKET_EMAIL holds characters that cannot be sent")
        if not self._email:
            return "Bearer " + self._token
        return "Basic " + base64.b64encode(f"{self._email}:{self._token}".encode()).decode()

    def _scrub(self, text: str, auth: str) -> str:
        for secret in (auth.split(" ", 1)[1], self._token):
            text = text.replace(secret, "***")
        return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())[:300]

    def _origin(self, url: str) -> tuple:
        parts = urlsplit(url)
        return parts.scheme.lower(), parts.netloc.lower()

    def _call(self, method: str, url: str, body: dict | None = None) -> dict:
        """One request. `url` is a path under the API, or a `next` link, which must stay on the API's origin."""
        auth = self._auth()
        if url.startswith("/"):
            url = self.api + url
        if self._origin(url) != self._origin(self.api):
            raise host.HostError("bitbucket: refused a link to another host")
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": auth, "Accept": "application/json", "Content-Type": "application/json"})
        try:
            with self._open(req, timeout=30) as reply:
                raw = reply.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raise self._refused(e, method, auth) from None
        except (OSError, http.client.HTTPException, ValueError) as e:
            # a URLError can also come from a request cut off while it was sent: only these prove it never left
            kind = host.HostError if isinstance(getattr(e, "reason", None), NOT_SENT) else host.Unsure
            raise kind(f"bitbucket did not answer: {type(e).__name__}") from None

    def _refused(self, e: urllib.error.HTTPError, method: str, auth: str) -> _Refused:
        try:
            raw = e.read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):
            raw = ""
        try:
            raw = str(json.loads(raw)["error"]["message"])
        except (ValueError, KeyError, TypeError):
            pass
        text = f"bitbucket {method} failed: {e.code} {self._scrub(raw, auth)}"
        if e.code in (401, 403):
            text += f" - check BITBUCKET_TOKEN and BITBUCKET_EMAIL, with scopes {SCOPES}"
        return (_Broke if e.code >= 500 else _Refused)(e.code, text)

    def _all(self, path: str) -> list:
        out: list = []
        for _ in range(MAX_PAGES):
            page = self._call("GET", path)
            if not isinstance(page.get("values"), list):
                raise host.HostError("bitbucket: an answer that should hold a list did not")
            out += page["values"]
            path = page.get("next")
            if not path:
                return out
        raise host.HostError("bitbucket: a list did not end")

    def _pulls(self, tail: str = "") -> str:
        return f"/repositories/{self.repo}/pullrequests{tail}"

    # --- reading

    @host.shaped("bitbucket")
    def find(self, branch: str) -> int:
        name = branch.replace("\\", "\\\\").replace('"', '\\"')
        query = urlencode({"q": f'source.branch.name="{name}" AND state="OPEN"'})
        # a fork's branch can have the same name, and be the only one: only a PR from this repository is taken
        rows = [r for r in self._all(self._pulls("?" + query))
                if str(((r.get("source") or {}).get("repository") or {}).get("full_name")).lower() == self.repo.lower()]
        if not rows:
            raise host.HostError("no open pull request for this branch: give its number or URL")
        if len(rows) > 1:
            raise host.HostError("this branch name has several open pull requests: give the number or URL")
        return int(rows[0]["id"])

    def _whoami(self) -> str:
        """The signed-in account's uuid; repository tokens cannot ask, so the last known one is kept."""
        try:
            user = self._call("GET", "/user")
            self.me, self._name = user.get("uuid") or self.me, _login(user) if user.get("uuid") else ""
        except _Refused as e:
            if e.status not in (401, 403):
                raise
        return self.me

    @host.shaped("bitbucket")
    def snapshot(self, n: int) -> dict:
        return self._snapshot(int(n))

    def _snapshot(self, n: int) -> dict:
        pr = self._call("GET", self._pulls(f"/{n}"))
        me = self._whoami()
        gaps: list = []
        source = pr.get("source") or {}
        short = (source.get("commit") or {}).get("hash") or ""
        head = self._full_hash(source, short, gaps)
        url = _href(pr)
        threads, own = self._threads(n, me, url)
        comments = threads + [self._task(t, me, url) for t in self._all(self._pulls(f"/{n}/tasks?pagelen=100"))]
        comments = [c for c in comments if c]
        host.attach_replies(comments, own)
        checks = _checks(self._all(self._pulls(f"/{n}/statuses?pagelen=100")), head)
        again = self._call("GET", self._pulls(f"/{n}")).get("source") or {}
        if ((again.get("commit") or {}).get("hash") or "") != short:
            gaps.append(host.MOVED)
        voted = [p for p in pr.get("participants") or [] if p.get("state") in ("approved", "changes_requested")]
        states = {p["state"] for p in voted}
        decision = next((s for s in ("changes_requested", "approved") if s in states), "none")
        conflict, blocked = None, []
        if pr["state"] == "OPEN":  # one more request a read, so about 60 an hour while watched
            # what another blocker already says is not said again; an open task may be handled on our list, so not that
            said = {"draft": pr.get("draft"), "builds": any(c["state"] != "pass" for c in checks),
                    "changes": decision == "changes_requested"}
            conflict, blocked = self._merge_checks(n, said, gaps)
            blocked = (["the PR is a draft"] if pr.get("draft") else []) + blocked
        return {"host": self.name, "repo": self.repo, "pr": n, "url": url, "state": STATE.get(pr["state"], "closed"),
                "title": pr.get("title") or "", "head": head, "branch": (source.get("branch") or {}).get("name") or "",
                "base": ((pr.get("destination") or {}).get("branch") or {}).get("name") or "", "conflict": conflict,
                "head_repo": (source.get("repository") or {}).get("full_name") or "",
                "blocked": blocked,
                "decision": decision, "pending_ai": [], "checks": checks, "comments": comments, "gaps": gaps,
                # posts name their author, not the uuid: `me` must compare with those names
                "me": self._name if me else "",
                # Bitbucket does not say which commit a vote was for
                "reviews": [{"author": _login(p.get("user")), "head": "", "at": p.get("participated_on") or "",
                             "bot": _bot(p.get("user"))} for p in voted]}

    def _merge_checks(self, n: int, said: dict, gaps: list) -> tuple:
        """(conflict, lines for `blocked`) from what Bitbucket says stops a merge. Unreadable is a gap: 429 when rate
        limited, 500 when a custom check's result cannot be had."""
        try:
            conflict, lines = _verdict(self._all(self._pulls(f"/{n}/mergeability/checks")), said)
        except _Refused as e:
            gaps.append(f"{MERGE_GAP} ({e.status})")
            return None, []
        except (host.HostError, KeyError, TypeError, AttributeError):
            gaps.append(MERGE_GAP)
            return None, []
        if conflict is None:
            gaps.append(NO_CONFLICT_ANSWER)
        return conflict, lines

    def _full_hash(self, source: dict, short: str, gaps: list) -> str:
        """The PR names its head by a short hash; a fork's commit lives in the fork."""
        if not short:
            gaps.append("the head commit could not be read")
            return ""
        repo = (source.get("repository") or {}).get("full_name") or self.repo
        try:
            return self._call("GET", f"/repositories/{quote(repo)}/commit/{quote(short, safe='')}")["hash"]
        except _Refused as e:
            if e.status not in (403, 404):
                raise  # for a moment only: with the short id this reading would be of another head
            gaps.append("the head commit could not be read")
            return short

    def _threads(self, n: int, me: str, pr_url: str) -> tuple[list, list]:
        """(threads with a post of someone else, our own marked posts of the threads we started)."""
        rows = {c["id"]: c for c in self._all(self._pulls(f"/{n}/comments?pagelen=100"))}
        groups: dict = {}
        for c in sorted(rows.values(), key=lambda c: (c["created_on"], c["id"])):
            if not c.get("deleted") and not c.get("pending"):
                groups.setdefault(_root(rows, c), []).append(_message(c, me))
        if me and not self._name:  # a token that cannot ask: our own posts tell
            self._name = next((_login(c["user"]) for c in rows.values() if (c.get("user") or {}).get("uuid") == me), "")
        out, own = [], []
        for root_id, posts in groups.items():
            root = rows[root_id]
            inline = root.get("inline") or {}
            item = host.comment(f"thread:{root_id}", "thread", posts, _href(root) or f"{pr_url}#comment-{root_id}",
                                inline.get("path") or "", inline.get("to") or inline.get("from"),
                                bool(root.get("resolution")), True)
            if item:
                out.append(item)
            # a thread we started stands alone even once someone replies to it: what it answered stays answered
            if _message(root, me)["mark"]:
                own += [m for m in posts if m["mark"]]
        return out, own

    def _task(self, task: dict, me: str, pr_url: str) -> dict | None:
        raw = (task.get("content") or {}).get("raw") or ""
        mine = bool(me) and (task.get("creator") or {}).get("uuid") == me
        # A task counts as a person's, whatever its creator is called: only a resolve or our reply handles it.
        post = host.message(_login(task.get("creator")), raw, task.get("created_on") or "", False, mine, _edited(task))
        return host.comment(f"task:{task['id']}", "task", [post], _href(task) or pr_url,
                            resolved=task.get("state") == "RESOLVED", resolvable=True)

    @host.shaped("bitbucket")
    def seen_ai(self) -> list:
        """AI reviewers that commented on the most recently updated PRs."""
        query = urlencode([("state", "OPEN"), ("state", "MERGED"), ("sort", "-updated_on"), ("pagelen", RECENT_PRS)])
        names = set()
        for pr in self._call("GET", self._pulls("?" + query)).get("values") or []:
            page = self._call("GET", self._pulls(f"/{int(pr['id'])}/comments?pagelen=100"))
            names |= {_login(c.get("user")) for c in page.get("values") or [] if _bot(c.get("user"))}
        return sorted(names)

    # --- writing

    @host.shaped("bitbucket")
    def _post(self, n: int, body: str, parent: int | None = None) -> str:
        payload: dict = {"content": {"raw": body}}
        if parent:
            payload["parent"] = {"id": parent}
        out = self._call("POST", self._pulls(f"/{int(n)}/comments"), payload)
        self.me = (out.get("user") or {}).get("uuid") or self.me
        return _href(out)

    def post(self, n: int, body: str) -> str:
        return self._post(n, body)

    def reply(self, n: int, item: dict, body: str) -> str:
        if item["kind"] == "thread":
            return self._post(n, body, _number(item))
        return self._post(n, f"{item['url']}\n\n{body}")

    @host.shaped("bitbucket")
    def thread(self, n: int, item: dict) -> dict | None:
        """The one thread or task as it is now, for the look before it is resolved. A thread's posts have no list of
        their own, so the PR's comments are read."""
        if item["kind"] == "task":
            task = self._call("GET", self._pulls(f"/{int(n)}/tasks/{_number(item)}"))
            return self._task(task, self.me, item["url"])
        threads, _ = self._threads(n, self.me, item["url"])
        return next((c for c in threads if c["key"] == item["key"]), None)

    @host.shaped("bitbucket")
    def resolve(self, n: int, item: dict) -> None:
        if item["kind"] == "task":
            self._call("PUT", self._pulls(f"/{int(n)}/tasks/{_number(item)}"), {"state": "RESOLVED"})
            return
        if item["kind"] != "thread":
            return
        try:
            self._call("POST", self._pulls(f"/{int(n)}/comments/{_number(item)}/resolve"))
        except _Refused as e:
            if e.status != 409:  # already resolved
                raise

    def ask_copilot(self, n: int) -> bool:
        return False


def _verdict(rows: list, said: dict) -> tuple:
    """(True/False/None for a conflict, the other checks that stop the merge now)."""
    conflict, lines = None, []
    queue = any(r["type"] == "merge_queue_check" and r["blocking"] for r in rows)
    for row in rows:
        kind, status = row["type"], row.get("status")
        if kind == "git_mergeability_check":
            conflict = {"PASSED": False, "FAILED": True}.get(status)
        # current_user_permission_check is left out: merging is the user's, and our token may be a bot's
        # elsewhere a required check that is not evaluated yet is not a pass
        elif kind != "current_user_permission_check" and \
                (row["blocking"] or kind not in AT_MERGE and row["required"] and status in CHECK_WORDS):
            lines.append(_blocker(row, {**said, "queue": queue}))
    return conflict, list(dict.fromkeys(x for x in lines if x))


def _blocker(row: dict, said: dict) -> str:
    """One blocking check in plain words; "" when another blocker says it already."""
    kind, state = row["type"], CHECK_WORDS.get(row.get("status"), "not met")
    if kind == "pullrequest_state_check":
        shown = said["queue"] or said["draft"] and row.get("state") == "DRAFT"
        return "" if shown else "Bitbucket will not merge the PR in its current state"
    if kind == "standard_merge_check":
        name = row["check"]["kind"]
        shown = (name in BUILD_CHECKS and said["builds"]) \
            or (name == "require_no_changes_requested" and said["changes"])
        return "" if shown else f"merge check {state}: {lst.clean(name.replace('_', ' '), 80)}"
    if kind in ("custom_pre_merge_check", "custom_on_merge_check"):
        return f"custom merge check {state}: {lst.clean(row['check'].get('name') or 'unnamed', 80)}"
    if kind == "merge_queue_check":
        if row.get("queued"):
            return "the PR is queued to merge"
        queue = row["merge_queue"]
        return f"merge queue {lst.clean(queue.get('name') or '', 60)} is {lst.clean(queue.get('state') or 'unknown', 20)}"
    return f"merge check {state}: {lst.clean(kind.replace('_', ' '), 80)}"


def _number(item: dict) -> int:
    found = re.fullmatch(r"(?:thread|task):([0-9]+)", item["key"])
    if not found:
        raise host.HostError("not a Bitbucket comment or task")
    return int(found[1])


def _root(rows: dict, comment: dict) -> int:
    seen = set()
    while comment["id"] not in seen:
        seen.add(comment["id"])
        parent = rows.get((comment.get("parent") or {}).get("id"))
        if not parent:
            break
        comment = parent
    return comment["id"]


def _href(node: dict) -> str:
    return ((node.get("links") or {}).get("html") or {}).get("href") or ""


def _login(user: dict | None) -> str:
    return (user or {}).get("nickname") or (user or {}).get("display_name") or "ghost"


def _bot(user: dict | None) -> bool:
    return (user or {}).get("type") == "app_user" or bool(BOT_NAME.search(_login(user)))


def _edited(node: dict) -> str:
    """`updated_on` when it moved. The docs do not say whether a resolve or a reply moves it: it counts as an edit."""
    updated = node.get("updated_on") or ""
    return "" if updated == node.get("created_on") else updated


def _message(c: dict, me: str) -> dict:
    who = c.get("user")
    mine = bool(me) and (who or {}).get("uuid") == me
    return host.message(_login(who), (c.get("content") or {}).get("raw") or "", c.get("created_on") or "", _bot(who), mine,
                        _edited(c))


def _of_head(status: dict, head: str) -> bool:
    """The list holds statuses of older commits of the PR too. One that names no commit is kept."""
    href = ((status.get("links") or {}).get("commit") or {}).get("href") or ""
    commit = href.rstrip("/").rsplit("/", 1)[-1]
    return not commit or commit.startswith(head) or head.startswith(commit)


def _checks(statuses: list, head: str) -> list:
    latest: dict = {}
    for s in sorted((s for s in statuses if _of_head(s, head)), key=lambda s: s.get("updated_on") or ""):
        name = s.get("name") or s.get("key") or "build"
        latest[s.get("key") or name] = {"name": name, "state": CHECK.get(s.get("state"), "pending"),
                                        "url": s.get("url") or ""}
    return host.by_name(latest.values())
