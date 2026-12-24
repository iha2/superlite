"""A fake `gh` over one mutable pull request: a callable standing in for `subprocess.run`."""
import itertools
import json
import subprocess

HEAD = "a" * 40
T0 = "2026-01-01T00:00:00Z"
RUN_IDS = itertools.count(150_000_000_000)  # GitHub gives each new check run a higher id


def who(login: str, bot: bool = False) -> dict:
    return {"__typename": "Bot" if bot else "User", "login": login}


def check_run(name: str, conclusion: str = "SUCCESS", status: str = "COMPLETED", at: str = T0, flow: str = "CI",
              event: str = "pull_request") -> dict:
    n = next(RUN_IDS)
    return {"__typename": "CheckRun", "databaseId": n, "name": name, "status": status, "conclusion": conclusion,
            "detailsUrl": f"https://github.com/o/r/actions/runs/{n}/job/{n}", "startedAt": at,
            "checkSuite": {"databaseId": n, "workflowRun": {"event": event, "workflow": {"name": flow}}}}


def new_pr(**over) -> dict:
    pr = {"number": 9, "repo": "o/r", "server": "github.com", "viewer": "me", "state": "OPEN", "title": "T",
          "head": HEAD, "branch": "feat", "base": "main", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": None,
          "requests": [], "threads": [], "reviews": [], "comments": [], "checks": [], "history": [],
          "isDraft": False}
    pr.update(over)
    pr.setdefault("headRepository", {"nameWithOwner": pr["repo"]})
    pr.setdefault("url", f"https://{pr['server']}/{pr['repo']}/pull/{pr['number']}")
    return pr


class GhFake:
    """`pr` is from new_pr(). `page` cuts every paged connection, `thread_cap` the posts one thread returns,
    `copilot=False` makes `gh pr edit` succeed and do nothing, `checks_head` answers the checks with another commit."""

    def __init__(self, pr: dict | None = None):
        self.pr = pr or new_pr()
        self.page, self.thread_cap, self.copilot, self.checks_head = 100, 100, True, None
        self.calls: list = []
        self._failing: set = set()
        self._ids = 0

    # -- what a test does to the PR --
    def _post(self, body: str, author: str, bot: bool, at: str, anchor: str) -> dict:
        self._ids += 1
        return {"id": f"N{self._ids}", "url": f"{self.pr['url']}#{anchor}{self._ids}", "body": body,
                "createdAt": at, "author": who(author, bot),
                "pullRequestReview": {"commit": {"oid": self.pr["head"]}}}

    def add_comment(self, body: str, author: str = "rev", bot: bool = False, at: str = T0) -> dict:
        node = {**self._post(body, author, bot, at, "issuecomment-"), "isMinimized": False}
        self.pr["comments"].append(node)
        return node

    def add_review(self, body: str, author: str = "rev", bot: bool = False, at: str = T0,
                   state: str = "COMMENTED") -> dict:
        node = self._post(body, author, bot, at, "pullrequestreview-")
        node.update(state=state, submittedAt=at, commit={"oid": self.pr["head"]}, comments={"totalCount": 0, "nodes": []})
        self.pr["reviews"].append(node)
        return node

    def add_thread(self, body: str, author: str = "rev", bot: bool = False, at: str = T0, path: str = "a.py",
                   line: int = 3) -> dict:
        post = self._post(body, author, bot, at, "discussion_r")
        thread = {"id": f"TH{self._ids}", "isResolved": False, "path": path, "line": line, "originalLine": line,
                  "posts": [post]}
        self.pr["threads"].append(thread)
        return thread

    def add_reply(self, thread_id: str, body: str, author: str = "rev", bot: bool = False, at: str = T0) -> dict:
        post = self._post(body, author, bot, at, "discussion_r")
        self._thread(thread_id)["posts"].append(post)
        # GitHub wraps every thread reply in a review of its own, with no body
        self.pr["reviews"].append({"id": post["id"] + "R", "url": post["url"], "body": "", "state": "COMMENTED",
                                   "submittedAt": at, "author": post["author"], "commit": {"oid": self.pr["head"]},
                                   "comments": {"totalCount": 1, "nodes": [{"replyTo": {"id": thread_id}}]}})
        return post

    def edit(self, post: dict, at: str) -> None:
        post["lastEditedAt"] = at

    def move_head(self, sha: str) -> None:
        self.pr["head"] = sha

    def set_check(self, name: str, conclusion: str = "SUCCESS", status: str = "COMPLETED", at: str = T0) -> None:
        kept = [c for c in self.pr["checks"] if c.get("name") != name]
        self.pr["checks"] = [*kept, check_run(name, conclusion, status, at)]

    def unresolve(self, thread_id: str) -> None:
        self._thread(thread_id)["isResolved"] = False

    def fail(self, what: str) -> None:
        """The next call of `what` fails: a mutation name, "pr comment" or "pr edit"."""
        self._failing.add(what)

    def _thread(self, thread_id: str) -> dict:
        return next(t for t in self.pr["threads"] if t["id"] == thread_id)

    # -- the `subprocess.run` side --
    def __call__(self, argv, input=None, cwd=None, **kwargs):
        self.calls.append((list(argv), input))
        args = list(argv[1:])
        try:
            if args[:2] == ["api", "graphql"]:
                request = json.loads(input)
                out = json.dumps(self._graphql(request["query"], request["variables"]))
            else:
                out = self._command(args, input)
        except Failed as e:
            return subprocess.CompletedProcess(argv, 1, "", str(e))
        return subprocess.CompletedProcess(argv, 0, out, "")

    def _maybe_fail(self, what: str) -> None:
        if what in self._failing:
            self._failing.remove(what)
            raise Failed(f"{what} failed")

    def _command(self, args: list, stdin: str | None) -> str:
        what = " ".join(args[:2])
        self._maybe_fail(what)
        if what == "pr view":
            return json.dumps({"url": self.pr["url"]})
        if what == "pr comment":
            return self.add_comment(stdin, self.pr["viewer"])["url"] + "\n"
        if what == "pr edit":
            if self.copilot:
                self.pr["requests"].append(who("copilot-pull-request-reviewer", True))
            return self.pr["url"] + "\n"
        raise AssertionError(f"unexpected gh call: {args}")

    def _connection(self, nodes: list, cursor: str | None) -> dict:
        start = int(cursor or 0)
        end = start + self.page
        return {"pageInfo": {"hasNextPage": end < len(nodes), "endCursor": str(end)}, "nodes": nodes[start:end]}

    def _posts(self, thread: dict, cursor: str | None) -> dict:
        start = int(cursor or 0)
        end = start + self.thread_cap
        return {"pageInfo": {"hasNextPage": end < len(thread["posts"]), "endCursor": str(end)},
                "nodes": thread["posts"][start:end]}

    def _mutation(self, query: str, v: dict) -> dict | None:
        if "addPullRequestReviewThreadReply" in query:
            self._maybe_fail("addPullRequestReviewThreadReply")
            post = self.add_reply(v["id"], v["body"], self.pr["viewer"])
            return {"addPullRequestReviewThreadReply": {"comment": {"url": post["url"]}}}
        if "resolveReviewThread" in query:
            self._maybe_fail("resolveReviewThread")
            self._thread(v["id"])["isResolved"] = True
            return {"resolveReviewThread": {"thread": {"isResolved": True}}}
        return None

    def _graphql(self, query: str, v: dict) -> dict:
        done = self._mutation(query, v)
        if done:
            return {"data": done}
        if query.lstrip().startswith("mutation"):
            raise AssertionError(f"unexpected mutation: {query[:80]}")
        if "pullRequests(last:20" in query:
            posts = {"nodes": [{"author": a} for a in self.pr["history"]]}
            return {"data": {"repository": {"pullRequests": {"nodes": [{"reviews": posts, "comments": {"nodes": []}}]}}}}
        if "node(id:$id)" in query:
            self._maybe_fail("thread posts")
            t = self._thread(v["id"])
            if "isResolved" not in query:  # the further posts of a long thread
                return {"data": {"node": {"comments": self._posts(t, v.get("c"))}}}
            node = {**t, "comments": {"totalCount": len(t["posts"]), **self._posts(t, None)}}
            return {"data": {"viewer": {"login": self.pr["viewer"]}, "node": node}}
        if v.get("n") != self.pr["number"]:
            return {"data": {"repository": {"pullRequest": None}}}
        data = {"viewer": {"login": self.pr["viewer"]},
                "repository": {"pullRequest": self._read(query, v.get("c"))}}
        return {"data": data}

    def _read(self, query: str, cursor: str | None) -> dict:
        pr = self.pr
        if "reviewThreads(first" in query:
            nodes = [{**t, "comments": {"totalCount": len(t["posts"]), **self._posts(t, None)}} for t in pr["threads"]]
            return {"reviewThreads": self._connection(nodes, cursor)}
        if "reviews(first" in query:
            return {"reviews": self._connection(pr["reviews"], cursor)}
        if "comments(first:100,after" in query:
            return {"comments": self._connection(pr["comments"], cursor)}
        if "statusCheckRollup" in query:
            rollup = {"contexts": self._connection(pr["checks"], cursor)} if pr["checks"] else None
            return {"commits": {"nodes": [{"commit": {"oid": self.checks_head or pr["head"],
                                                      "statusCheckRollup": rollup}}]}}
        if "reviewRequests" in query:
            merge = {"mergeStateStatus": pr["mergeStateStatus"]} if "mergeStateStatus" in query else {}
            return {**merge, "isDraft": pr["isDraft"], "headRepository": pr["headRepository"], "number": pr["number"], "url": pr["url"], "state": pr["state"], "title": pr["title"],
                    "headRefOid": pr["head"], "headRefName": pr["branch"], "baseRefName": pr["base"],
                    "mergeable": pr["mergeable"], "reviewDecision": pr["reviewDecision"],
                    "reviewRequests": {"nodes": [{"requestedReviewer": r} for r in pr["requests"]]}}
        raise AssertionError(f"unexpected query: {query[:80]}")


class Failed(Exception):
    pass
