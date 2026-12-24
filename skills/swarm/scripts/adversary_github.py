"""GitHub through `gh`: read a PR into a snapshot, reply, resolve, request reviews. Stdlib only."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_host as host  # noqa: E402

PASS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
WAIT = {"PENDING", "EXPECTED"}
STATE = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
CONFLICT = {"CONFLICTING": True, "MERGEABLE": False}

WHO = "author{__typename login}"
PR = "query($o:String!,$r:String!,$n:Int!%s){viewer{login} repository(owner:$o,name:$r){pullRequest(number:$n){%s}}}"
BASE = PR % ("", """number url state title headRefOid headRefName baseRefName mergeable mergeStateStatus reviewDecision
 isDraft headRepository{nameWithOwner} reviewRequests(first:50){nodes{requestedReviewer{__typename ... on Bot{login} ... on User{login}}}}""")
PAGE = "pageInfo{hasNextPage endCursor}"
# pullRequestReview.commit is the commit the review was submitted for, the same field `reviews` is matched on;
# originalCommit is where the line comment is anchored, which need not be it
POST = "url body createdAt lastEditedAt pullRequestReview{commit{oid}} " + WHO
THREADS = PR % (",$c:String", "reviewThreads(first:50,after:$c){" + PAGE + """ nodes{id isResolved path line originalLine
 comments(first:100){totalCount """ + PAGE + " nodes{" + POST + "}}}}")
ONE_THREAD = """query($id:ID!){viewer{login} node(id:$id){... on PullRequestReviewThread{id isResolved path line
 originalLine comments(first:100){totalCount """ + PAGE + " nodes{" + POST + "}}}}}"
MORE_POSTS = ("query($id:ID!,$c:String){node(id:$id){... on PullRequestReviewThread{comments(first:100,after:$c){"
              + PAGE + " nodes{" + POST + "}}}}}")
REVIEWS = PR % (",$c:String", "reviews(first:100,after:$c){" + PAGE + """ nodes{id url body state submittedAt lastEditedAt commit{oid}
 comments(first:100){totalCount nodes{replyTo{id}}}
 """ + WHO + "}}")
COMMENTS = PR % (",$c:String", "comments(first:100,after:$c){" + PAGE + " nodes{id url body createdAt lastEditedAt isMinimized " + WHO + "}}")
CHECKS = PR % (",$c:String", "commits(last:1){nodes{commit{oid statusCheckRollup{contexts(first:100,after:$c){" + PAGE + """
 nodes{__typename ... on CheckRun{databaseId name status conclusion detailsUrl startedAt
 checkSuite{databaseId app{slug} workflowRun{event workflow{id name}}}}
 ... on StatusContext{context state targetUrl createdAt}}}}}}}""")
SEEN = """query($o:String!,$r:String!){repository(owner:$o,name:$r){pullRequests(last:20){nodes{
 reviews(last:20){nodes{""" + WHO + "}} comments(last:20){nodes{" + WHO + "}}}}}}"
REPLY = """mutation($id:ID!,$body:String!){addPullRequestReviewThreadReply(
 input:{pullRequestReviewThreadId:$id,body:$body}){comment{url}}}"""
RESOLVE = "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{isResolved}}}"
JOB = re.compile(r"/actions/runs/\d+/job/\d+")  # what a step posts as a check has another link
TOKEN = re.compile(r"gh[a-z]_\w+|github_pat_\w+")
NO_THREAD = "review bodies and PR comments get a linked PR comment and cannot be resolved on GitHub"
NO_COPILOT = "Copilot review is not available on GitHub Enterprise Server"
NO_MERGEABLE = "GitHub has not worked out yet whether there are merge conflicts"
DRAFT = "the PR is a draft"
BEHIND = "the branch is behind its base and must be updated"
UNRESOLVED = "GitHub blocks the merge: a conversation is still unresolved"
BLOCKED = ("GitHub blocks the merge and does not say why: a required check may not have reported, "
           "or a branch rule is not met")


def _said(text: str) -> str:
    """What the host said, cut short and with any token blanked."""
    return TOKEN.sub("***", text.strip())[:300]


# only these prove that GitHub did not do it: a request that never got there, or an answer that says no
NOT_SENT = re.compile(r"\bdial |error connecting to|no such host|x509|certificate|gh auth login", re.I)
SAID_NO = re.compile(r"HTTP 4\d\d|status code: 4\d\d|^(?:gh|GraphQL): |could not resolve|rate limit", re.I | re.M)
BROKE = re.compile(r"HTTP 5\d\d|status code: 5\d\d|something went wrong|timeout|timed out", re.I)


def _failed(said: str, message: str) -> host.HostError:
    """A plain HostError for a proven refusal, else Unsure: a wait for nothing costs less than a second post."""
    refused = NOT_SENT.search(said) or SAID_NO.search(said) and not BROKE.search(said)
    return (host.HostError if refused else host.Unsure)(message)


def _gh(run, args: tuple, stdin: str | None = None, cwd: Path | None = None) -> str:
    try:
        r = run(["gh", *args], input=stdin, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        kind = host.Unsure if isinstance(e, subprocess.TimeoutExpired) else host.HostError
        raise kind(f"gh did not run: {type(e).__name__}") from None
    if r.returncode:
        said = r.stderr or r.stdout
        proof = said if r.returncode > 0 else ""  # ended by a signal: what it said last proves nothing
        raise _failed(proof, f"gh {args[0]} {args[1]}: {_said(said)}")
    return r.stdout


def _answer(out: str) -> dict:
    try:
        parsed = json.loads(out)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise host.Unsure("github: the answer was not JSON")
    return parsed


def locate(cwd: Path, pr: int, run=subprocess.run) -> str:
    """The URL of PR `pr` (0: the current branch's) as gh sees it from cwd, which finds the base repo of a fork."""
    url = _answer(_gh(run, ("pr", "view", *([str(pr)] if pr else []), "--json", "url"), cwd=cwd)).get("url")
    if not url:
        raise host.HostError("github: gh gave no pull request URL")
    return url


class GitHub:
    name = "github"

    def __init__(self, repo: str, server: str = "github.com", run=subprocess.run):
        self.repo, self.server, self._run = repo, server, run
        self.limits = [NO_THREAD] + ([NO_COPILOT] if server != "github.com" else [])
        self._slug = repo if server == "github.com" else f"{server}/{repo}"

    def gh(self, *args: str, stdin: str | None = None) -> str:
        return _gh(self._run, args, stdin)

    def graphql(self, query: str, **variables) -> dict:
        out = _answer(self.gh("api", "graphql", "--hostname", self.server, "--input", "-",
                              stdin=json.dumps({"query": query, "variables": variables})))
        if out.get("errors"):
            said = str(out["errors"][0].get("message"))
            raise _failed(f"GraphQL: {said}", "github: " + _said(said))
        if not out.get("data"):
            raise host.Unsure("github: the answer held no data")
        return out["data"]

    def _pr(self, query: str, n: int, **more) -> tuple[str, dict]:
        owner, name = self.repo.split("/")
        data = self.graphql(query, o=owner, r=name, n=n, **more)
        pr = (data.get("repository") or {}).get("pullRequest")
        if not pr:
            raise host.HostError(f"github: no pull request {self.repo}#{n}")
        return data["viewer"]["login"], pr

    def _base(self, n: int) -> tuple[str, dict]:
        try:
            return self._pr(BASE, n)
        except host.HostError as e:
            if "mergeStateStatus" not in str(e):
                raise
            return self._pr(BASE.replace(" mergeStateStatus", ""), n)  # an older Enterprise Server

    def _all(self, query: str, n: int, pick) -> list:
        """Every node of a paged connection; pick(pr) returns the connection or None."""
        nodes, cursor = [], None
        while True:
            conn = pick(self._pr(query, n, c=cursor)[1])
            if not conn:
                return nodes
            nodes += conn["nodes"]
            if not conn["pageInfo"]["hasNextPage"]:
                return nodes
            cursor = conn["pageInfo"]["endCursor"]

    @host.shaped("github")
    def snapshot(self, n: int) -> dict:
        return self._snapshot(n)

    def _snapshot(self, n: int) -> dict:
        me, pr = self._base(n)
        gaps: list = []
        reviews = [r for r in self._all(REVIEWS, n, lambda p: p["reviews"]) if r["state"] != "PENDING"]
        comments, unresolved = self._threads(n, me, gaps)
        flat, own = [], []
        for kind, node, at in [("review", r, r["submittedAt"]) for r in reviews] + \
                [("comment", c, c["createdAt"]) for c in self._all(COMMENTS, n, lambda p: p["comments"])]:
            m = _message(node, at, me)
            if m["mark"]:
                own.append(m)
            elif m["body"].strip():
                flat.append(host.comment(f"{kind}:{node['id']}", kind, [m], node["url"], resolved=bool(node.get("isMinimized"))))
        host.attach_replies(flat, own)
        if pr["state"] == "OPEN" and pr["mergeable"] not in CONFLICT:
            gaps.append(NO_MERGEABLE)
        decision = (pr["reviewDecision"] or _decision(reviews)).lower()
        checks = self._checks(n, pr["headRefOid"], gaps)
        # what `ready` blocks on by itself; an answered thread stays unresolved and is not one of these
        explained = (pr["isDraft"] or decision in ("review_required", "changes_requested")
                     or any(c["state"] != "pass" for c in checks))
        held = pr.get("mergeStateStatus") == "BLOCKED" and not explained
        if pr["state"] == "OPEN" and held and not unresolved:
            gaps.append(BLOCKED)
        reasons = ((DRAFT, pr["isDraft"]), (BEHIND, pr.get("mergeStateStatus") == "BEHIND"),
                   (UNRESOLVED, held and unresolved))
        blocked = [why for why, holds in reasons if holds and pr["state"] == "OPEN"]
        asked = [q["requestedReviewer"] or {} for q in pr["reviewRequests"]["nodes"]]
        return {"host": self.name, "repo": self.repo, "pr": n, "url": pr["url"], "state": STATE[pr["state"]],
                "title": pr["title"], "head": pr["headRefOid"], "branch": pr["headRefName"], "base": pr["baseRefName"],
                "conflict": CONFLICT.get(pr["mergeable"]), "decision": decision,
                "pending_ai": [a["login"] for a in asked if a.get("__typename") == "Bot"],
                "blocked": blocked, "head_repo": (pr["headRepository"] or {}).get("nameWithOwner") or "",
                "checks": checks, "comments": comments + flat, "gaps": gaps, "me": me,
                "reviews": [{"author": _login(r), "head": (r["commit"] or {}).get("oid", ""), "at": r["submittedAt"],
                             "bot": (r.get("author") or {}).get("__typename") == "Bot", "reply_only": _reply_only(r)}
                            for r in reviews]}

    def _threads(self, n: int, me: str, gaps: list) -> tuple[list, bool]:
        """(comments, True when any thread is unresolved, our own included)."""
        out, unresolved = [], False
        for t in self._all(THREADS, n, lambda p: p["reviewThreads"]):
            unresolved = unresolved or not t["isResolved"]
            c, url, whole = self._thread_comment(t, me)
            if not whole:
                gaps.append(f"thread {url}: not every post could be read")
            if c:
                out.append(c)
        return out, unresolved

    def _thread_comment(self, t: dict, me: str) -> tuple:
        """(the comment of a thread or None, the URL of its first post, True when every post was read)."""
        posts, whole = self._posts(t)
        c = host.comment(f"thread:{t['id']}", "thread", [_message(p, p["createdAt"], me) for p in posts],
                         posts[0]["url"], t["path"], t["line"] or t["originalLine"], t["isResolved"], True)
        if c:
            review = posts[0].get("pullRequestReview") or {}
            c["review_head"] = (review.get("commit") or {}).get("oid", "")
            # its fingerprint misses posts: nothing may be answered or resolved on the strength of it
            c.update({} if whole else {"incomplete": True, "done": None})
        return c, posts[0]["url"], whole

    @host.shaped("github")
    def thread(self, n: int, item: dict) -> dict | None:
        """The one thread as it is now, for the look before it is resolved."""
        got = self.graphql(ONE_THREAD, id=item["key"].partition(":")[2])
        if not got.get("node"):
            return None
        return self._thread_comment(got["node"], got["viewer"]["login"])[0]

    def _posts(self, thread: dict) -> tuple[list, bool]:
        """(every post of the thread that could be read, True when that is all of them)."""
        page = thread["comments"]
        posts = list(page["nodes"])
        try:
            while page["pageInfo"]["hasNextPage"]:
                page = self.graphql(MORE_POSTS, id=thread["id"], c=page["pageInfo"]["endCursor"])["node"]["comments"]
                posts += page["nodes"]
        except (host.HostError, KeyError, TypeError):
            return posts, False
        return posts, len(posts) >= thread["comments"]["totalCount"]

    def _checks(self, n: int, head: str, gaps: list) -> list:
        def pick(pr):
            commit = pr["commits"]["nodes"][0]["commit"]
            if commit["oid"] != head and host.MOVED not in gaps:
                gaps.append(host.MOVED)
            return (commit["statusCheckRollup"] or {}).get("contexts")
        found = [_check(c) for c in self._all(CHECKS, n, pick)]
        runs: dict = {}
        for key, at, batch, _ in found:
            of = runs.setdefault(key, {})
            of[batch] = max(at, of.get(batch, at))
        # only a newer run replaces a run: of the jobs of one name in it, and of same-named runs from another event or
        # app, the worst one shows
        return host.by_name(row for key, _, batch, row in found if not _replaced(batch, runs[key]))

    def post(self, n: int, body: str) -> str:
        return self.gh("pr", "comment", str(n), "--repo", self._slug, "--body-file", "-", stdin=body).strip()

    @host.shaped("github")
    def reply(self, n: int, item: dict, body: str) -> str:
        """Answer in the thread; anything else has none, so a PR comment that links to it."""
        if item["kind"] != "thread":
            return self.post(n, f"Re: {item['url']}\n\n{body}")
        out = self.graphql(REPLY, id=item["key"].partition(":")[2], body=body)
        return out["addPullRequestReviewThreadReply"]["comment"]["url"]

    @host.shaped("github")
    def resolve(self, n: int, item: dict) -> None:
        if item["kind"] == "thread":
            self.graphql(RESOLVE, id=item["key"].partition(":")[2])

    @host.shaped("github")
    def ask_copilot(self, n: int) -> bool:
        """True only when a fresh read shows the request: gh can exit 0 and do nothing."""
        if self.server != "github.com":
            return False
        self.gh("pr", "edit", str(n), "--repo", self._slug, "--add-reviewer", "@copilot")
        asked = self._base(n)[1]["reviewRequests"]["nodes"]
        return any("copilot" in (q["requestedReviewer"] or {}).get("login", "").lower() for q in asked)

    @host.shaped("github")
    def seen_ai(self) -> list:
        """Bot logins that reviewed or commented on the last 20 PRs."""
        owner, name = self.repo.split("/")
        prs = (self.graphql(SEEN, o=owner, r=name).get("repository") or {}).get("pullRequests") or {"nodes": []}
        posts = [p for pr in prs["nodes"] for p in pr["reviews"]["nodes"] + pr["comments"]["nodes"]]
        return sorted({_login(p) for p in posts if (p.get("author") or {}).get("__typename") == "Bot"})


def _login(node: dict) -> str:
    return (node.get("author") or {}).get("login") or "ghost"


def _message(node: dict, at: str, me: str) -> dict:
    who = node.get("author") or {}
    return host.message(_login(node), node["body"], at, who.get("__typename") == "Bot", _login(node) == me,
                        node.get("lastEditedAt") or "")


def _reply_only(review: dict) -> bool:
    """The review GitHub makes around a thread reply: talk, not a look at the PR. Comments that could not be read
    are not taken as a new one."""
    if review["body"].strip() or review["state"] != "COMMENTED":
        return False
    comments = review.get("comments")
    return not comments or bool(comments["totalCount"]) and all(c["replyTo"] for c in comments["nodes"])


def _decision(reviews: list) -> str:
    """reviewDecision is null where no review is required: take each author's latest verdict."""
    latest = {_login(r): r["state"] for r in sorted(reviews, key=lambda r: r["submittedAt"])
              if r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")}
    return next((s for s in ("CHANGES_REQUESTED", "APPROVED") if s in latest.values()), "none")


def _replaced(batch, runs: dict) -> bool:
    """Whether another run is newer both by its own id and by its last job's. A job is made once those it needs are
    done, so an older run can make one later than a newer run: then both count."""
    ran, at = runs[batch]
    return any(other > (ran, at) and (other[0], b) > (ran, batch) for b, other in runs.items())


def _check(c: dict) -> tuple:
    """(what a newer run replaces, its place among those, what it came with, the row). Jobs of one workflow run come
    together: GitHub lists only the newest attempt of each, so two of one name are two jobs."""
    if c["__typename"] == "StatusContext":
        state = "pass" if c["state"] in PASS else "pending" if c["state"] in WAIT else "fail"
        at = c["createdAt"] or ""
        return (c["context"],), (True, at), at, {"name": c["context"], "state": state, "url": c["targetUrl"] or ""}
    suite = c["checkSuite"] or {}
    ran = suite.get("workflowRun") or {}
    workflow = ran.get("workflow") or {}
    flow = workflow.get("name")
    name = f"{flow} / {c['name']}" if flow else c["name"]
    state = "pending" if c["status"] != "COMPLETED" else "pass" if c["conclusion"] in PASS else "fail"
    # each new run, a rerun too, gets a higher id; start times tie, and a run cancelled before it began has none
    at = c.get("databaseId") or 0
    job = bool(ran and JOB.search(c["detailsUrl"] or ""))
    key = ((suite.get("app") or {}).get("slug"), workflow.get("id"), ran.get("event"), name, job)
    if not at or job and not suite.get("databaseId"):
        key += (state,)  # nothing says which run replaces which: one of each result is kept, and the worst one wins
    place = (not job or c["conclusion"] != "SKIPPED", at)  # a run that skips the job says nothing about its last result
    return key, place, (suite.get("databaseId") if job else None) or at, {"name": name, "state": state, "url": c["detailsUrl"] or ""}
