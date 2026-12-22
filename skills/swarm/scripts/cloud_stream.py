"""T4: cloud stream. Reads a run's SSE events, resuming after drops; the token never appears in errors."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from cloud_client import CloudError  # noqa: E402

TERMINAL = ("done", "failed", "cancelled")


def _frames(lines) -> Iterator[dict]:
    """Yield {"id", "event", "data"} per SSE frame; a comment line yields {"keepalive": True}."""
    fid, ev, data = None, "message", []
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data or fid is not None:
                yield {"id": fid, "event": ev, "data": "\n".join(data)}
            fid, ev, data = None, "message", []
        elif line.startswith(":"):
            yield {"keepalive": True}
        else:
            name, _, val = line.partition(":")
            val = val[1:] if val.startswith(" ") else val
            if name == "data":
                data.append(val)
            elif name == "id":
                fid = val
            elif name == "event":
                ev = val


def _open(url: str, token: str, ref: str, after: int):
    path = "/api/runs/" + urllib.parse.quote(ref, safe="/") + "/events"
    full = url.rstrip("/") + path + (f"?after={after}" if after else "")
    req = urllib.request.Request(full)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "text/event-stream")
    if after:
        req.add_header("Last-Event-ID", str(after))
    return urllib.request.urlopen(req, timeout=30)


def _scrub(s, token: str) -> str:
    s = str(s)
    return s.replace(token, "***") if token else s


def _decode(fr: dict, last: int):
    """(id, data) for a frame that is new after `last`, else None."""
    try:
        eid = int(fr["id"])
    except (TypeError, ValueError):
        return None
    if eid <= last:
        return None
    try:
        data = json.loads(fr["data"]) if fr["data"] else {}
    except ValueError:
        data = {"text": fr["data"]}
    return eid, data


DRAIN_S = 0.5  # after an end and its result, read on this long: a replay's later reopen is in the same burst


def _settled(kind: str, data, st: dict, clock, grace: float) -> bool:
    """Update `st` for one yielded event; True when the run has ended with its result. The reader still drains
    for DRAIN_S (or until the server closes): a replay of a reopened run carries its old end, then the reopen."""
    if kind == "result" and st["ended"]:
        st["result"], st["deadline"] = True, min(st["deadline"], clock() + DRAIN_S)
        return True
    if kind == "status" and isinstance(data, dict) and data.get("to") == "queued":
        st["ended"] = st["result"] = False  # a reopen goes to queued: a past end no longer ends the stream
        return False
    if kind == "status" and isinstance(data, dict) and data.get("to") in TERMINAL:
        st["ended"] = True  # the server closes after this; wait only `grace` for a trailing result
        st["deadline"] = clock() + grace
        if data.get("result"):
            st["result"], st["deadline"] = True, clock() + DRAIN_S  # the result is embedded
            return True
    return False


def _read(url: str, token: str, ref: str, st: dict, clock=time.monotonic, grace: float = 5.0) -> Iterator[dict]:
    """Yield the new events of one connection, keeping `st` (last id, fails, ended) current.

    A result is not the end of a run (a plan result precedes `waiting`, the final result precedes `done`);
    only a terminal status ends it. After one, a late result is still yielded within `grace` seconds."""
    with _open(url, token, ref, st["last"]) as r:
        for fr in _frames(r):
            if st["ended"] and clock() >= st["deadline"]:
                return
            if fr.get("keepalive"):
                continue
            got = _decode(fr, st["last"])
            if got is None:
                continue
            eid, data = got
            st["last"], st["fails"] = eid, 0
            yield {"id": eid, "kind": fr["event"], "data": data}
            _settled(fr["event"], data, st, clock, grace)


def _http_failure(e: urllib.error.HTTPError, ref: str, token: str) -> None:
    """Raise for a failure that retrying cannot fix (404, other 4xx); a 5xx returns and is retried."""
    if e.code == 404:
        raise CloudError(f"{ref}: not found") from None
    if e.code < 500:
        raise CloudError(_scrub(f"{ref}: HTTP {e.code}", token)) from None


def events(url: str, token: str, ref: str, after: int = 0, sleep=time.sleep, max_retries: int = 8,
           clock=time.monotonic, grace: float = 5.0) -> Iterator[dict]:
    st = {"last": after, "fails": 0, "ended": False, "result": False, "deadline": 0.0}
    while True:
        try:
            yield from _read(url, token, ref, st, clock, grace)
            if st["result"] or st["ended"]:
                return
        except urllib.error.HTTPError as e:
            if st["ended"]:
                return
            _http_failure(e, ref, token)
        except (urllib.error.URLError, OSError, ValueError):
            if st["ended"]:
                return
        st["fails"] += 1
        if st["fails"] > max_retries:
            raise CloudError(_scrub(f"{ref}: stream lost after {max_retries} retries ({url})", token))
        sleep(min(10, 0.5 * 2 ** (st["fails"] - 1)))
