"""In-memory stand-in for superlite-cloud (T0). Stdlib only; no network.

Provider verbs record their call in `.calls` as a tuple, then raise `cloud_client.CloudError` with `.status` set:
404 for an unknown ref, 409 for a bad state change, 401 for every verb after `expire()`.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import cloud_client  # noqa: E402

DAY = 86400
ENDED = ("done", "failed", "cancelled")
LIVE = ("queued", "running", "waiting")
STEP_S = 20  # a scripted run moves at most once per STEP_S, so a human can watch it
SCRIPT_RUNS = 3  # the script recycles tick-run-1..3, so it never buries the seeded live runs

# name, status, waiting_on, title, doing, step, age seconds, given, shared
_SEED = [
    ("swarm-lint", "running", None, "lint the swarm scripts", "linting", 2, 30, False, False),
    ("fix-login-redirect", "running", None, "fix the login redirect", "patching", 2, 95, False, False),
    ("cost-report-rework", "waiting", "plan", "rework the cost report", "", None, 600, False, False),
    ("migrate-db-index", "waiting", "question", "migrate the db index", "", None, 3600, False, True),
    ("docs-tools-table", "done", None, "tools table in docs", "", None, 7200, False, False),
    ("cache-warmup", "failed", None, "warm the cache", "", None, DAY, True, False),
] + [
    (f"old-run-{i + 1:02d}", ENDED[i % 3], None, f"old run {i + 1}", "", None, 31 * DAY + i * 3600, False, False)
    for i in range(55)
]

def _plan_docs(slug, what):
    return [{"path": f"docs/plans/{slug}.review.md", "kind": "review", "markdown": f"# Review\n\n{what}: review notes.\n"},
            {"path": f"docs/plans/{slug}.feature.md", "kind": "feature",
             "markdown": f"# Feature\n\n{what}: durable feature spec.\n"}]


_PLANS = {
    "me/swarm-lint": _plan_docs("swarm-lint", "Swarm lint"),
    "me/migrate-db-index": _plan_docs("migrate-db-index", "Migrate the db index"),
    "me/docs-tools-table": _plan_docs("docs-tools-table", "Docs tools table"),
    "me/cost-report-rework": [
        {"path": "docs/plans/cost-report-rework.review.md", "kind": "review",
         "markdown": "# Review\n\nCost report rework: review notes.\n"},
        {"path": "docs/plans/cost-report-rework.feature.md", "kind": "feature",
         "markdown": "# Feature\n\nCost report rework: durable feature spec.\n"},
    ],
}


def _run(name, status, waiting_on, title, doing, step, age, given, shared, now):
    return {
        "name": name, "ref": f"me/{name}", "status": status, "waiting_on": waiting_on,
        "title": title, "doing": doing, "step": step, "updated": now - age,
        "access": "owner", "owner_handle": "me", "started_by": "human",
        "url": f"https://example.invalid/runs/{name}", "given": given, "shared": shared,
        "has_plan": f"me/{name}" in _PLANS,
    }


def _err(status, message):
    err = cloud_client.CloudError(message)
    err.status = status
    return err


class FakeFactory:
    name = "superlite-cloud"
    caps = frozenset({"send", "visible_runs", "runs"})

    def __init__(self, clock=time.time, script=True):
        self.clock = clock
        self.script = script
        self.list_error = None  # raised by visible_runs once a send has happened
        self.send_error = None  # an exception the next send raises
        self.send_gate = None  # a threading.Event: send waits for it
        self.reopens = True  # False: an older cloud that refuses every ended run
        self.calls = []
        self._runs = {}
        self._log = []  # every event, ids ascending
        self._last_id = 0
        self._expired = False
        self._ticks = 0
        self._scripted = 0
        self._current = None  # ref of the scripted run the ticks are moving
        self._stepped = float("-inf")
        now = clock()
        for spec in _SEED:
            run = _run(*spec, now)
            self._runs[run["ref"]] = run
        for run in list(self._runs.values()):
            if run["status"] == "waiting":
                self._emit(run["waiting_on"], run)
            self._emit("status", run, to=run["status"])

    # --- test drivers (not provider verbs) ---

    def expire(self):
        self._expired = True

    def tick(self, now):
        """Advance the scripted run one step (at most once per STEP_S): queued, then running, then done, then the
        next run is added; after SCRIPT_RUNS runs the names are reused. Seeded runs never move."""
        if not self.script or now - self._stepped < STEP_S:
            return None
        self._stepped = now
        phase = self._ticks % 3
        self._ticks += 1
        if phase == 0:
            self._scripted += 1
            n = (self._scripted - 1) % SCRIPT_RUNS + 1
            run = _run(f"tick-run-{n}", "queued", None, "scripted run", "", None, 0, False, False, now)
            self._runs[run["ref"]] = run
            self._current = run["ref"]
            return self._emit("status", run, to="queued")
        run = self._runs[self._current]
        run["updated"] = now
        if phase == 1:
            run["status"], run["step"] = "running", 1
        else:
            run["status"], run["step"] = "done", None
        return self._emit("status", run, to=run["status"])

    # --- provider verbs ---

    def visible_runs(self):
        self._check(("visible_runs",))
        if self.list_error is not None and any(c[0] == "send" for c in self.calls):
            raise self.list_error
        return [dict(r) for r in self._runs.values()]

    def send(self, prompt, title=None, repo=None, base=None, superlite=False, orchestrator="ai"):
        self.calls.append(("send", prompt, repo, superlite, orchestrator))
        if self.send_gate is not None:
            self.send_gate.wait(5)
        if self.send_error is not None:
            raise self.send_error
        name = f"sent-run-{sum(1 for c in self.calls if c[0] == 'send')}"
        run = _run(name, "queued", None, "", "", None, 0, False, False, self.clock())
        self._runs[run["ref"]] = run
        self._emit("status", run, to="queued")
        return {"id": f"id-{name}", "name": name, "status": "queued", "owner": "me", "title": "", "url": run["url"]}

    def task(self, ref):
        self._check(("task", ref))
        return dict(self._get(ref))

    def events(self, ref, after=0):
        self._check(("events", ref, after))
        self._get(ref)
        return iter([e for e in self._log if e["data"]["ref"] == ref and e["id"] > after])

    def last_event_id(self):
        """The newest event id: visible_runs() already reflects every event up to it."""
        self._check(("last_event_id",))
        return self._last_id

    def workspace_events(self, after=0):
        self._check(("workspace_events", after))
        return iter([e for e in self._log if e["id"] > after])

    def nudge(self, ref, text):
        """A done or failed run reopens (202 "reopened"); a cancelled one is final. With `reopens` off it answers
        like an older cloud: 409 "has ended" for any ended run."""
        self._check(("nudge", ref, text))
        run = self._get(ref)
        if run["status"] in ENDED:
            if not self.reopens:
                raise _err(409, f"{run['name']} has ended")
            if run["status"] == "cancelled":
                raise _err(409, f"{run['name']} was cancelled; cancelled runs are final")
            run["status"], run["waiting_on"], run["updated"] = "queued", None, self.clock()
            self._emit("status", run, to="queued")
            return "reopened"
        return "queued"

    def respond(self, ref, text):
        self._check(("respond", ref, text))
        run = self._get(ref)
        if run["status"] != "waiting":
            raise _err(409, "run is not waiting")
        run["status"], run["waiting_on"], run["updated"] = "queued", None, self.clock()
        self._emit("status", run, to="queued")

    def cancel(self, ref):
        self._check(("cancel", ref))
        run = self._get(ref)
        if run["status"] in ENDED:
            raise _err(409, "run has already ended")
        run["status"], run["waiting_on"], run["updated"] = "cancelled", None, self.clock()
        self._emit("status", run, to="cancelled")

    def plan(self, ref):
        self._check(("plan", ref))
        self._get(ref)
        return [dict(d) for d in _PLANS.get(ref, [])]

    # --- internals ---

    def _check(self, call):
        self.calls.append(call)
        if self._expired:
            raise _err(401, "login expired")

    def _get(self, ref):
        if ref not in self._runs:
            raise _err(404, "no such run")
        return self._runs[ref]

    def _emit(self, kind, run, **extra):
        self._last_id += 1
        event = {"id": self._last_id, "kind": kind,
                 "data": {"run": run["name"], "ref": run["ref"], **extra}}
        self._log.append(event)
        return event
