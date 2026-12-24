"""An in-process Bitbucket Cloud API holding one mutable pull request, on 127.0.0.1 port 0.

fake = BitbucketFake(); Bitbucket("ws/r", {"BITBUCKET_TOKEN": "t"}, api=fake.url); ... fake.close()
Change the PR with add_comment, add_task, move_head, set_status, reopen and fail; `requests` lists
(method, path with query, Authorization header, JSON body). `page` is the page size of every list.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

HEAD = "a" * 40
ME = {"uuid": "{me}", "nickname": "me", "type": "user"}
ROOT = "/2.0/repositories/ws/r"
STAMP = "2026-01-01T00:{:02d}:00.000000+00:00"


def user(nickname: str, kind: str = "user") -> dict:
    return {"uuid": "{%s}" % nickname, "nickname": nickname, "type": kind}


def merge_check(kind: str, status: str = "PASSED", blocking: bool = False, required: bool = True, **more) -> dict:
    return {"type": kind, "status": status, "required": required, "blocking": blocking, **more}


class BitbucketFake:
    def __init__(self):
        self.number, self.state, self.head, self.branch, self.base = 7, "OPEN", HEAD, "feat/a", "main"
        self.comments, self.tasks, self.statuses, self.participants = [], [], [], []
        self.me, self.page, self.requests, self._fails, self._next = dict(ME), 100, [], [], 100
        self.lock = threading.Lock()
        self.draft, self.source_repo = False, {"full_name": "ws/r"}
        self.merge_checks = [merge_check("git_mergeability_check")]
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_one(self):
                fake.handle(self)

            do_GET = do_POST = do_PUT = handle_one

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.url = self.origin + "/2.0"
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def _id(self) -> int:
        self._next += 1
        return self._next

    def add_comment(self, body: str, by: dict = None, parent: int = None, inline: dict = None, **extra) -> int:
        cid = self._id()
        row = {"id": cid, "content": {"raw": body}, "user": by or user("ann"), "deleted": False,
               "created_on": STAMP.format(cid % 60), "updated_on": STAMP.format(cid % 60),
               "links": {"html": {"href": f"https://bitbucket.org/ws/r/pull-requests/{self.number}#comment-{cid}"}}}
        if parent:
            row["parent"] = {"id": parent}
        if inline:
            row["inline"] = inline
        self.comments.append({**row, **extra})
        return cid

    def add_task(self, text: str, by: dict = None) -> int:
        tid = self._id()
        self.tasks.append({"id": tid, "content": {"raw": text}, "creator": by or user("ann"), "state": "UNRESOLVED",
                           "created_on": STAMP.format(tid % 60)})
        return tid

    def comment(self, cid: int) -> dict:
        return next(c for c in self.comments if c["id"] == cid)

    def move_head(self, sha: str):
        self.head = sha

    def set_status(self, key: str, state: str, updated: int = 0, commit: str = None):
        """A status of `commit` (default: the head now); "" names no commit."""
        self.statuses = [s for s in self.statuses if s["key"] != key]
        row = {"key": key, "name": key, "state": state, "url": "https://ci/" + key,
               "updated_on": STAMP.format(updated)}
        commit = self.head if commit is None else commit
        if commit:
            row["links"] = {"commit": {"href": f"{self.url}/repositories/ws/r/commit/{commit}"}}
        self.statuses.append(row)

    def reopen(self, item_id: int):
        for row in self.tasks:
            if row["id"] == item_id:
                row["state"] = "UNRESOLVED"
        for row in self.comments:
            if row["id"] == item_id:
                row.pop("resolution", None)

    def fail(self, method: str, suffix: str, status: int = 500, message: str = "boom", location: str = ""):
        """The next request of `method` whose path ends with `suffix` fails."""
        self._fails.append((method, suffix, status, message, location))

    def handle(self, h):
        parts = urlsplit(h.path)
        size = int(h.headers.get("Content-Length") or 0)
        body = json.loads(h.rfile.read(size)) if size else None
        with self.lock:
            self.requests.append((h.command, h.path, h.headers.get("Authorization"), body))
            status, out, location = self._answer(h.command, parts.path, parse_qs(parts.query), body)
        raw = json.dumps(out).encode()
        h.send_response(status)
        if location:
            h.send_header("Location", location)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def _answer(self, method: str, path: str, query: dict, body) -> tuple:
        for i, (m, suffix, status, message, location) in enumerate(self._fails):
            if m == method and path.endswith(suffix):
                del self._fails[i]
                return status, {"type": "error", "error": {"message": message}}, location
        if method == "GET" and path == "/2.0/user":
            return 200, self.me, ""
        commit = re.fullmatch(ROOT + r"/commit/(\w+)", path)
        if commit and self.head.startswith(commit[1]):
            return 200, {"hash": self.head}, ""
        if method == "GET" and path == ROOT + "/pullrequests":
            return 200, self._page(path, query, [self._pr()]), ""
        m = re.fullmatch(ROOT + rf"/pullrequests/{self.number}(/.*)?", path)
        status, out = self._pull(method, m[1] or "", path, query, body) if m else (404, None)
        return status, out if status < 400 else {"error": {"message": "not found" if status == 404 else "conflict"}}, ""

    def _pull(self, method: str, rest: str, path: str, query: dict, body) -> tuple:
        lists = {"/comments": self.comments, "/tasks": self.tasks, "/statuses": self.statuses,
                 "/mergeability/checks": self.merge_checks}
        if method == "GET" and not rest:
            return 200, self._pr()
        if method == "GET" and rest in lists:
            return 200, self._page(path, query, lists[rest])
        if method == "POST" and rest == "/comments":
            cid = self.add_comment(body["content"]["raw"], dict(self.me), (body.get("parent") or {}).get("id"))
            return 201, self.comment(cid)
        resolve = re.fullmatch(r"/comments/(\d+)/resolve", rest)
        if method == "POST" and resolve:
            row = self.comment(int(resolve[1]))
            if row.get("resolution"):
                return 409, None
            row["resolution"] = {"user": dict(self.me)}
            return 200, row["resolution"]
        task = re.fullmatch(r"/tasks/(\d+)", rest)
        if method == "GET" and task:
            return 200, next(t for t in self.tasks if t["id"] == int(task[1]))
        if method == "PUT" and task:
            row = next(t for t in self.tasks if t["id"] == int(task[1]))
            row["state"] = body["state"]
            return 200, row
        return 404, None

    def _pr(self) -> dict:
        return {"id": self.number, "title": "A change", "state": self.state, "participants": self.participants, "draft": self.draft,
                "source": {"branch": {"name": self.branch}, "commit": {"hash": self.head[:12]},
                           "repository": self.source_repo},
                "destination": {"branch": {"name": self.base}},
                "links": {"html": {"href": f"https://bitbucket.org/ws/r/pull-requests/{self.number}"}}}

    def _page(self, path: str, query: dict, rows: list) -> dict:
        at = int(query.get("page", ["1"])[0])
        out = {"values": rows[(at - 1) * self.page:at * self.page]}
        if at * self.page < len(rows):
            out["next"] = f"{self.origin}{path}?{urlencode({'page': at + 1})}"
        return out
