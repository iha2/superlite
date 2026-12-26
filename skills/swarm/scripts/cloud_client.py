"""T3: cloud client. Small stdlib HTTP client; the token never appears in errors."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request


class CloudError(Exception):
    status: int | None = None  # the HTTP status of an error reply; None for a network failure

    def __init__(self, message: str) -> None:
        super().__init__(message)


# What a provider (this client, a fake, a test double) may raise: callers that must outlive a provider failure catch these.
PROVIDER_ERRORS = (CloudError, OSError, ValueError, TypeError, AttributeError, LookupError, RuntimeError)


class Client:
    def __init__(self, url: str, token: str, timeout: float = 5.0) -> None:
        self.url = url.rstrip("/")
        self._token = token
        self.timeout = timeout

    def _scrub(self, s: str) -> str:
        s = str(s)
        return s.replace(self._token, "***") if self._token else s

    def _call(self, method: str, path: str, body: dict | None = None, ref: str | None = None,
              expect: tuple = (200, 201, 202, 204)):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self._token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                status = getattr(r, "status", 200)
                raw = r.read()
        except urllib.error.HTTPError as e:
            msg = ""
            try:
                msg = str(json.loads(e.read() or b"{}").get("error") or "")
            except (OSError, ValueError, AttributeError, http.client.HTTPException):
                pass
            msg = self._scrub(msg) or f"HTTP {e.code}"
            err = CloudError(f"{ref}: {msg}" if ref else msg)
            err.status = e.code
            raise err from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            raise CloudError(f"cloud unreachable: {self.url}") from None
        if status not in expect:
            raise CloudError(self._scrub(f"{ref}: " if ref else "") + f"unexpected status {status}")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            raise CloudError("bad response from cloud") from None

    @staticmethod
    def _task(ref: str, suffix: str = "", base: str = "tasks") -> str:
        return f"/api/{base}/" + urllib.parse.quote(ref, safe="/") + suffix

    def me(self) -> dict:
        return self._call("GET", "/api/me")

    def status(self) -> dict:
        return self._call("GET", "/api/status")

    def runs(self, all: bool = False) -> list[dict]:
        return self._call("GET", "/api/tasks?all=1" if all else "/api/tasks")

    def nudge(self, ref: str, text: str) -> str | None:
        """Send a nudge; the server's word on it ("queued" until the worker hands it to the agent), or None."""
        res = self._call("POST", self._task(ref, "/nudge", "runs"), {"text": text}, ref, expect=(202,))
        st = res.get("status") if isinstance(res, dict) else None
        return st if isinstance(st, str) else None

    def give(self, ref: str, email: str) -> dict:
        return self._call("POST", self._task(ref, "/give", "runs"), {"email": email}, ref)

    def respond(self, ref: str, text: str) -> None:
        self._call("POST", self._task(ref, "/respond"), {"answer": text}, ref)

    def cancel(self, ref: str) -> None:
        self._call("POST", self._task(ref, "/cancel"), {}, ref)

    def task(self, ref: str) -> dict:
        """GET /api/tasks/{ref}: one run by name or id. Unlike the list call it does not mark notices seen."""
        return self._call("GET", self._task(ref), None, ref)

    def events(self, ref: str) -> list[dict]:
        """GET /api/tasks/{ref}/events: the run's events so far, oldest first."""
        return self._call("GET", self._task(ref, "/events"), None, ref) or []

    def attach(self, ref: str) -> dict:
        return self._call("GET", self._task(ref, "/attach", "runs"), None, ref)

    # --- runs TUI verbs (additive) ---

    def visible_runs(self) -> list[dict]:
        """GET /api/runs: every run the caller can see. An older cloud answers 404 (CloudError.status)."""
        return self._call("GET", "/api/runs") or []

    def plan(self, ref: str) -> list[dict]:
        """GET /api/runs/{ref}/plan -> [{path, kind, markdown}]. 404 on an older cloud.

        The cloud answers {"plans": [...]}; a bare list (older or other servers) is
        accepted too. Non-dict entries are dropped; any other body gives []."""
        body = self._call("GET", self._task(ref, "/plan", "runs"), None, ref)
        if isinstance(body, dict):
            body = body.get("plans")
        if not isinstance(body, list):
            return []
        return [d for d in body if isinstance(d, dict)]

    def last_event_id(self) -> int:
        """Newest workspace event id, from the X-Last-Event-Id header of GET /api/runs.

        0 when the header is absent (older cloud) or unreadable; never opens the SSE stream."""
        req = urllib.request.Request(self.url + "/api/runs")
        req.add_header("Authorization", f"Bearer {self._token}")
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                val = r.headers.get("X-Last-Event-Id")
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            return 0
        try:
            return max(0, int(val))
        except (TypeError, ValueError):
            return 0

    def workspace_events(self, after: int = 0):
        """GET /api/events (SSE), resuming after id `after` (query and Last-Event-ID).

        Yields {"id", "kind", "data"} for each new event; ends when the server closes the stream (the caller
        reconnects with the last id). HTTP errors raise CloudError with .status; a read failure mid-stream raises
        CloudError with status None, so the caller marks the pane disconnected and reloads the snapshot."""
        import cloud_stream  # late: cloud_stream imports this module

        req = urllib.request.Request(self.url + "/api/events" + (f"?after={after}" if after else ""))
        req.add_header("Authorization", f"Bearer {self._token}")
        req.add_header("Accept", "text/event-stream")
        if after:
            req.add_header("Last-Event-ID", str(after))
        try:
            r = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as e:
            msg = ""
            try:
                msg = str(json.loads(e.read() or b"{}").get("error") or "")
            except (OSError, ValueError, AttributeError, http.client.HTTPException):
                pass
            err = CloudError(self._scrub(msg) or f"HTTP {e.code}")
            err.status = e.code
            raise err from None
        except (urllib.error.URLError, OSError, ValueError):
            raise CloudError(f"cloud unreachable: {self.url}") from None
        try:
            with r:
                yield from self._events_from(r, after, cloud_stream)
        except (OSError, ValueError, http.client.HTTPException) as e:  # a drop is not a clean end: reload and resync
            raise CloudError(f"event stream lost: {type(e).__name__}") from None

    @staticmethod
    def _events_from(r, last: int, cloud_stream):
        for fr in cloud_stream._frames(r):
            if fr.get("keepalive"):
                continue
            got = cloud_stream._decode(fr, last)
            if got is None:
                continue
            last = got[0]
            yield {"id": got[0], "kind": fr["event"], "data": got[1]}
