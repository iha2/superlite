"""Run list model: pure state, no I/O. `now` is always passed in (epoch seconds)."""
from datetime import datetime, timezone

LIVE = ("queued", "running", "waiting")
WINDOWS = ("1d", "7d", "30d", "all")
_SPAN = {"1d": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": None}
STATUSES = ("all", "running", "waiting", "queued", "done", "failed", "cancelled")
_STATUS_SET = {"done": ("done", "succeeded", "completed", "success"), "failed": ("failed", "error"),
               "cancelled": ("cancelled", "canceled")}
_CANON = {a: k for k, v in _STATUS_SET.items() for a in v}


def canon_status(status):
    """The canonical status word for an alias the list treats alike (succeeded -> done); others pass through."""
    return _CANON.get(status, status) if isinstance(status, str) else status


NEW_S = 60.0
CHANGED_S = 5.0


def needs_you(run: dict) -> str | None:
    """'plan' / 'question' (the waiting_on kind) when a run waits on a human, else None."""
    if run.get("status") != "waiting":
        return None
    return run.get("waiting_on") or None


def epoch(v):
    """Epoch seconds from a float, an int, a numeric string or an ISO-8601 string (Z or offset); else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return float(v)
    except ValueError:
        pass
    try:
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _stamped(run: dict, fill: bool) -> dict:
    """A copy with `updated` (and `created`) as epoch floats; `fill`: a missing updated -> created -> 0."""
    out = dict(run)
    if "created" in out:
        out["created"] = epoch(out["created"])
    if "updated" in out or fill:
        up = epoch(out.get("updated"))
        out["updated"] = up if up is not None else (out.get("created") or 0.0)
    return out


def _is_live(run: dict) -> bool:
    return run.get("status") in LIVE


class RunsModel:
    def __init__(self, now: float, idle_s: float = 1200):
        self.now = now
        self.idle_s = idle_s
        self.filters = {"window": "7d", "live": False, "needs_you": False, "status": "all"}
        self._runs: dict[str, dict] = {}
        self._new: dict[str, float] = {}
        self._changed: dict[str, float] = {}
        self._sel: str | None = None
        self._last_active = now

    def _tick(self, now: float) -> None:
        self.now = now
        if any(_is_live(r) for r in self._runs.values()):
            self._last_active = now

    def load(self, runs, now: float) -> None:
        self._runs = {r["ref"]: _stamped(r, True) for r in runs if r.get("ref")}
        self._new.clear()
        self._changed.clear()
        self._tick(now)

    def apply(self, event: dict, now: float):
        """Merge a run update (a run dict, or a workspace event with `data`)."""
        data = event.get("data") if isinstance(event.get("data"), dict) else event
        ref = data.get("ref") or event.get("ref")
        if not ref:
            return None
        self._tick(now)  # a live run until this event still counts as activity
        old = self._runs.get(ref)
        data = dict(data)
        if "status" not in data and data.get("to"):  # older clouds send only `to`
            data["status"] = data["to"]
        if epoch(data.get("updated")) is None and "status" in data:
            data["updated"] = now
        data = _stamped(data, old is None)
        if old is None:
            self._runs[ref] = dict(data, ref=ref)
            self._new[ref] = now
            self._tick(now)
            return "new"
        changed = any(k in data and data[k] != old.get(k) for k in ("status", "waiting_on"))
        old.update(data)
        self._tick(now)
        if changed:
            self._changed[ref] = now
            return "changed"
        return None

    def visible(self, now: float | None = None) -> list:
        if now is not None:
            self.now = now
        span = _SPAN[self.filters["window"]]
        out = []
        for r in self._runs.values():
            if span is not None and self.now - r.get("updated", 0) > span:
                continue
            if self.filters["live"] and not _is_live(r):
                continue
            if self.filters["needs_you"] and needs_you(r) is None:
                continue
            want = self.filters["status"]
            if want != "all" and r.get("status") not in _STATUS_SET.get(want, (want,)):
                continue
            out.append(r)
        out.sort(key=lambda r: r.get("updated", 0), reverse=True)
        return out

    def cycle_window(self) -> None:
        i = WINDOWS.index(self.filters["window"])
        self.filters["window"] = WINDOWS[(i + 1) % len(WINDOWS)]

    def cycle_status(self) -> None:
        i = STATUSES.index(self.filters["status"])
        self.filters["status"] = STATUSES[(i + 1) % len(STATUSES)]

    def toggle_live(self) -> None:
        self.filters["live"] = not self.filters["live"]

    def toggle_needs_you(self) -> None:
        self.filters["needs_you"] = not self.filters["needs_you"]

    def counts(self) -> dict:
        runs = list(self._runs.values())
        c = {"shown": len(self.visible()), "total": len(runs)}
        for s in ("queued", "running", "waiting"):
            c[s] = sum(1 for r in runs if r.get("status") == s)
        c["needs_you"] = sum(1 for r in runs if needs_you(r))
        return c

    def marks(self, run: dict, now: float) -> set:
        ref = run.get("ref")
        out = set()
        if ref in self._new and now - self._new[ref] < NEW_S:
            out.add("new")
        if ref in self._changed and now - self._changed[ref] < CHANGED_S:
            out.add("changed")
        return out

    def idle_left(self, now: float):
        if not self.idle_s:
            return None
        if any(_is_live(r) for r in self._runs.values()):
            self._last_active = now
            return None
        return max(0.0, self.idle_s - (now - self._last_active))

    def touch(self, now: float) -> None:
        self._last_active = now

    def select(self, delta: int) -> None:
        vis = self.visible()
        if not vis:
            self._sel = None
            return
        refs = [r["ref"] for r in vis]
        cur = refs.index(self._sel) if self._sel in refs else 0
        self._sel = refs[max(0, min(len(refs) - 1, cur + delta))]

    def selected(self):
        vis = self.visible()
        if not vis:
            return None
        for r in vis:
            if r["ref"] == self._sel:
                return r
        return vis[0]
