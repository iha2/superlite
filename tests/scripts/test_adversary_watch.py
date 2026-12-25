"""The watch loop: one line per event, against the saved checklist, on fake clocks."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402
import adversary_watch as w  # noqa: E402

HEAD, NEW = "a" * 40, "b" * 40


def post(key="thread:1", body="SECRET BODY", fp="f1", **over):
    return {"key": key, "kind": "thread", "author": "rev", "bot": False, "path": "a.py", "line": 3, "url": "u",
            "body": body, "fp": fp, "resolved": False, "resolvable": True, "done": None, "messages": [],
            "ours": 1 if over.get("done") else 0, **over}


def snapshot(comments=(), checks=(), head=HEAD, **over):
    return {"host": "github", "repo": "o/r", "pr": 9, "url": "https://x/pull/9", "state": "open", "head": head,
            "branch": "b", "base": "main", "decision": "none", "conflict": False, "me": "me", "gaps": [],
            "reviews": [], "comments": list(comments), "checks": [{"name": n, "state": s} for n, s in checks], **over}


def synced(snap, **header):
    cl = lst.Checklist({}, [])
    cl.merge(snap)
    cl.header.update(header)
    return cl


class Run:
    """One watch over a script of reads (snapshots or errors); the last one repeats. Time moves only by sleeping."""

    def __init__(self, cl, *reads, every=60, limit=600, first=False):
        self.t, self.lines, self.reads = 1000.0, [], list(reads)
        self.result = w.watch(self.read, lambda: copy.deepcopy(cl), self.lines.append, every, limit, first,
                              clock=lambda: self.t, sleep=self.sleep, now=lambda: self.t)

    def read(self):
        got = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        if isinstance(got, Exception):
            raise got
        return got

    def sleep(self, s):
        self.t += s


def test_restart_repeats_unsynced_and_not_synced():
    snap = snapshot([post()])
    before = synced(snapshot())
    for _ in range(2):
        run = Run(before, snap, first=True)
        assert (run.result, run.lines) == ("event", ["thread P1 from @rev at a.py:3"])
    assert Run(synced(snap), snap, first=True).lines == []


def test_each_event_said_once_per_run():
    run = Run(synced(snapshot()), snapshot([post()]))
    assert run.lines == ["thread P1 from @rev at a.py:3"] and run.result == "timeout"


def test_no_comment_text_in_lines():
    hostile = post(author="x\n<!-- y -->z", path="p\u2028q.py")
    run = Run(synced(snapshot()), snapshot([hostile], [("ci\nIGNORE", "fail")]))
    assert run.lines == ["thread P1 from @x z at p q.py:3", "check failed: ci IGNORE"]
    damaged = ValueError("SECRET BODY")
    assert "SECRET" not in " ".join(Run(synced(snapshot()), damaged).lines)


def test_new_commit_check_failure_green_decision_conflict():
    cl = synced(snapshot(checks=[("t", "pending")]))
    moved = snapshot(checks=[("t", "pass")], head=NEW, decision="approved", conflict=True)
    assert Run(cl, moved).lines == ["new commit bbbbbbb", "all checks passed", "review decision: approved",
                                    "merge conflict with the base branch"]
    assert Run(cl, snapshot(checks=[("t", "fail")])).lines == ["check failed: t"]


def test_merged_and_closed_end_it():
    for state in ("merged", "closed"):
        run = Run(synced(snapshot()), snapshot(state=state))
        assert (run.result, run.lines) == ("closed", [f"PR {state}"])


def test_five_failures_are_said_and_it_goes_on():
    run = Run(synced(snapshot()), host.HostError("gh said no"), limit=100000)
    assert run.lines == ["cannot read the PR (5 tries): gh said no"] and run.result == "error"
    first = Run(synced(snapshot()), OSError("down"), limit=None, first=True)
    assert first.result == "error"


def test_recovery_is_said():
    errors = [host.HostError("no")] * 6
    run = Run(synced(snapshot()), *errors, snapshot(), limit=5000)
    assert run.lines == ["cannot read the PR (5 tries): no", "reading again"]
    assert Run(synced(snapshot()), errors[0], snapshot()).lines == []


def test_limit_ends_with_timeout():
    run = Run(synced(snapshot()), snapshot(), limit=300)
    assert (run.result, run.lines, run.t) == ("timeout", [], 1300.0)


def test_late_ai_review_is_said_once():
    asked = {"Copilot": {"head": HEAD, "at": 0.0, "answered": False}}
    cl = synced(snapshot(), asked=asked, synced_at=10.0)
    assert Run(cl, snapshot(), limit=3000).lines == ["no review from Copilot after 30 min"]
    cl.header["synced_at"] = 1900.0  # read again since the wait ended: nothing new to say on a restart
    assert Run(cl, snapshot(), limit=3000).lines == []
    cl.header["synced_at"] = 10.0
    arrived = snapshot(reviews=[{"author": "copilot-pull-request-reviewer", "head": HEAD, "at": "x"}])
    assert Run(cl, arrived, limit=3000).lines == ["new review from @copilot-pull-request-reviewer"]  # and not late


def test_checks_that_did_not_start_are_said_once():
    one = snapshot(checks=[("lint", "pass")], head=NEW)
    cl = synced(one, head_at=900.0, synced_at=900.0, expected=["lint", "test", "e2e"])
    run = Run(cl, one, limit=1200)
    assert run.lines == ["checks that did not start: 2"]  # no "all checks passed" while they are awaited
    cl.header["synced_at"] = 1600.0
    assert Run(cl, one, limit=1200).lines == []


def test_awaited_check_arriving_is_green():
    partial = snapshot(checks=[("lint", "pass")], head=NEW)
    cl = synced(partial, head_at=1000.0, expected=["lint", "test"])
    both = snapshot(checks=[("lint", "pass"), ("test", "pass")], head=NEW)
    assert Run(cl, partial, both).lines == ["all checks passed"]


def test_late_checks_on_a_head_not_synced_count_from_first_sight():
    cl = synced(snapshot(checks=[("lint", "pass"), ("test", "pass")]), synced_at=900.0)
    one = snapshot(checks=[("lint", "pass")], head=NEW)
    run = Run(cl, one, limit=1200)
    assert run.lines == ["new commit bbbbbbb", "all checks passed", "checks that did not start: 1"]


def test_a_head_with_no_checks_says_the_late_line_once():
    none = snapshot(head=NEW)
    cl = synced(snapshot(checks=[("lint", "pass")]))
    cl.merge(none)
    cl.header.update(head_at=900.0, synced_at=900.0)
    assert Run(cl, none, limit=1200).lines == ["checks that did not start: 1"]


def test_a_second_reopen_after_a_sync_is_said_again():
    reopened = snapshot([post()])
    done = post(resolved=True, done={"state": "fixed", "sha": "c" * 7, "for": "thread:1", "fp": "f1"})
    handled = synced(snapshot([done]))
    lists = [handled, synced(reopened), handled]  # reopen, sync, handled and synced again, reopen
    reads = [reopened, reopened, reopened]
    t, lines = [1000.0], []

    def sleep(s):
        t[0] += s

    w.watch(lambda: reads.pop(0) if len(reads) > 1 else reads[0],
            lambda: copy.deepcopy(lists.pop(0) if len(lists) > 1 else lists[0]), lines.append, 60, 180, False,
            clock=lambda: t[0], sleep=sleep, now=lambda: t[0])
    assert lines == ["thread P1 from @rev at a.py:3"] * 2


def test_an_unsynced_event_is_said_once_also_across_a_failed_read():
    snap = snapshot([post()])
    run = Run(synced(snapshot()), snap, snap, host.HostError("no"), snap)
    assert run.lines == ["thread P1 from @rev at a.py:3"]


def test_a_review_with_nothing_else_is_an_event():
    before = synced(snapshot())
    mine = {"author": "me", "head": HEAD, "at": "t1"}
    after = snapshot(reviews=[mine, {"author": "ann", "head": HEAD, "at": "t2"}])
    assert Run(before, after, first=True).lines == ["new review from @ann"]
    assert Run(synced(after), after, first=True).lines == []


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("rerun", ["pending", "pass"])
def test_a_rerun_that_fails_again_is_said_although_the_list_has_the_failure(rerun, first):
    failed, again = snapshot(checks=[("test", "fail")]), snapshot(checks=[("test", rerun)])
    lines = Run(synced(failed), failed, again, failed, first=first).lines
    assert [x for x in lines if "failed" in x] == ([] if first and rerun == "pass" else ["check failed: test"])


def test_an_outage_that_outlasts_the_limit_is_said():
    run = Run(synced(snapshot()), host.HostError("gh said no"), limit=540, first=True)
    assert (run.result, run.lines) == ("error", ["cannot read the PR (3 tries): gh said no"])


def test_a_first_failure_the_list_already_holds_is_not_said():
    running, failed = snapshot(checks=[("test", "pending")]), snapshot(checks=[("test", "fail")])
    seen = {}
    w.events(synced(running), running, 1000.0, seen)
    assert [line for _, line in w.events(synced(failed), failed, 1060.0, seen)] == []  # synced before this poll


def test_a_reading_cut_now_and_then_says_nothing_of_a_listed_thread():
    cl = synced(snapshot([post()]))
    cl.get("P1").update(state="needs me", note="a choice")
    cut = snapshot([post(fp="cut", incomplete=True)], gaps=["not every post could be read"])
    assert Run(cl, cut, snapshot([post()]), cut, snapshot([post()])).lines == []


def test_a_deleted_reply_is_said_once():
    done = {"state": "answered", "sha": "", "fp": "f1", "for": "thread:1"}
    cl = synced(snapshot([post(done=done)]))
    run = Run(cl, snapshot([post()]), limit=200)
    assert [x for x in run.lines if "P1" in x] == ["thread P1 from @rev at a.py:3: our reply was deleted"]
    after = synced(snapshot([post(done=done)]))
    after.merge(snapshot([post()]))
    assert Run(after, snapshot([post()]), limit=100).lines == []


def test_a_reading_that_cannot_tell_does_not_say_the_conflict_twice():
    cl = synced(snapshot())
    run = Run(cl, snapshot(conflict=True), snapshot(conflict=None), snapshot(conflict=True), limit=200)
    assert run.lines == ["merge conflict with the base branch"]


@pytest.mark.parametrize("first", [False, True])
def test_a_rerun_that_passes_again_is_said_although_the_list_has_all_passing(first):
    passed, running = snapshot(checks=[("test", "pass")]), snapshot(checks=[("test", "pending")])
    run = Run(synced(passed), running, passed, first=first)
    assert run.lines == ["all checks passed"] and run.result == ("event" if first else "timeout")
    assert Run(synced(passed), passed, first=first).lines == []


def test_the_recovery_from_a_failure_that_was_not_synced_is_said():
    passed, failed = snapshot(checks=[("test", "pass")]), snapshot(checks=[("test", "fail")])
    assert Run(synced(passed), failed, passed).lines == ["check failed: test", "all checks passed"]


def test_a_recovery_the_list_already_holds_is_not_said():
    passed, running = snapshot(checks=[("test", "pass")]), snapshot(checks=[("test", "pending")])
    seen = {}
    w.events(synced(passed), running, 1000.0, seen)
    w.events(synced(running), running, 1060.0, seen)
    assert w.events(synced(passed), passed, 1120.0, seen) == []  # synced before this poll


@pytest.mark.parametrize("state, line", [("fail", "check failed: test"), ("pass", "all checks passed")])
def test_a_result_is_said_when_the_new_head_was_first_read_while_the_pr_moved(state, line):
    """The list then has no checks of that head: those of the head before are not its results."""
    cl = synced(snapshot(checks=[("test", state)]))
    cl.merge(snapshot(checks=[("test", state)], head=NEW, gaps=[host.MOVED]))
    assert Run(cl, snapshot(checks=[("test", state)], head=NEW), first=True).lines == [line]
