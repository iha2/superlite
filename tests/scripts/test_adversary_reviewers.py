import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
import adversary_host as host  # noqa: E402
import adversary_reviewers as reviewers  # noqa: E402

HEAD = "abc1234def"
NO_AI = "no AI reviewer is available on this PR; superlite's own audit covers it"


class Fake:
    def __init__(self, name="github", copilot=True, seen=(), limits=(), fail=(), unsure=()):
        self.name, self.copilot, self.seen = name, copilot, list(seen)
        self.limits, self.fail = list(limits), set(fail)
        self.posts, self.asks, self.unsure = [], 0, set(unsure)

    def ask_copilot(self, n):
        self.asks += 1
        if "copilot" in self.fail:
            raise host.HostError("boom")
        return self.copilot

    def seen_ai(self):
        if "seen" in self.fail:
            raise host.HostError("no list")
        return self.seen

    def post(self, n, body):
        if body in self.fail:
            raise host.HostError("denied")
        self.posts.append(body)
        if body in self.unsure:
            raise host.Unsure("no answer")
        return "url"


def snap(head=HEAD, reviews=(), comments=(), pending=(), state="open"):
    return {"pr": 7, "state": state, "head": head, "me": "me", "reviews": list(reviews),
            "comments": list(comments), "pending_ai": list(pending)}


def review(author, head=HEAD, at="2026-01-01T00:00:00Z"):
    return {"author": author, "head": head, "at": at}


def post(author, at, bot=True, kind="comment", path=""):
    return {"kind": kind, "path": path, "messages": [{"author": author, "at": at, "bot": bot, "mark": None}]}


def iso(epoch, suffix="Z"):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + suffix


def test_asks_once_per_head():
    adapter, header = Fake(seen=["coderabbitai"]), {}
    assert reviewers.request(adapter, header, snap(), 1000.0) == [
        "asked Copilot for a review of abc1234", "asked CodeRabbit for a review of abc1234"]
    assert header["asked"]["Copilot"] == {"head": HEAD, "at": 1000.0, "answered": False}
    assert reviewers.request(adapter, header, snap(), 2000.0) == []
    assert (adapter.asks, adapter.posts) == (1, ["@coderabbitai review"])


def test_asks_again_on_a_new_head():
    adapter, header = Fake(seen=["coderabbitai"]), {}
    reviewers.request(adapter, header, snap(), 1000.0)
    assert len(reviewers.request(adapter, header, snap(head="fff0000aaa"), 2000.0)) == 2
    assert header["asked"]["CodeRabbit"] == {"head": "fff0000aaa", "at": 2000.0, "answered": False}


def test_skips_a_reviewer_that_already_reviewed_this_head():
    adapter, header = Fake(), {}
    assert reviewers.request(adapter, header, snap(reviews=[review("copilot-pull-request-reviewer")]), 1.0) == []
    assert adapter.asks == 0


def test_pending_copilot_is_not_asked_twice_but_is_waited_for():
    adapter, header = Fake(), {}
    lines = reviewers.request(adapter, header, snap(pending=["copilot-pull-request-reviewer"]), 5.0)
    assert lines == ["Copilot already has a pending review of abc1234"]
    assert adapter.asks == 0 and header["asked"]["Copilot"]["answered"] is False


def test_unconfirmed_copilot_is_said_and_not_waited_for():
    header = {}
    assert reviewers.request(Fake(copilot=False), header, snap(), 1000.0) == [NO_AI]
    assert header["asked"] == {}
    lines = reviewers.request(Fake(copilot=False, seen=["coderabbitai"]), {}, snap(), 1000.0)
    assert "Copilot did not confirm the review request; not waiting for it" in lines


def test_one_failing_reviewer_does_not_stop_the_others():
    adapter = Fake(seen=["coderabbitai", "chatgpt-codex-connector"], fail={"copilot", "@coderabbitai review"})
    header = {}
    lines = reviewers.request(adapter, header, snap(), 1.0)
    assert lines == ["could not ask Copilot: boom", "could not ask CodeRabbit: denied",
                     "asked Codex for a review of abc1234"]
    assert list(header["asked"]) == ["Codex"]


def test_failing_seen_ai_is_said_and_pr_reviewers_still_asked():
    adapter = Fake(copilot=False, fail={"seen"})
    lines = reviewers.request(adapter, {}, snap(comments=[post("greptile-apps", iso(0))]), 1.0)
    assert "could not list AI reviewers: no list" in lines
    assert adapter.posts == ["@greptileai review"]


def test_a_human_with_a_matching_login_is_not_a_reviewer():
    adapter = Fake(copilot=False)
    humans = snap(reviews=[review("claudia", head="old")], comments=[post("claudia", iso(0), bot=False)])
    assert reviewers.request(adapter, {}, humans, 1.0) == [NO_AI]
    assert adapter.posts == []


def test_bitbucket_prints_its_limit():
    limit = "no API to request Atlassian's Code Reviewer"
    adapter = Fake("bitbucket", seen=["coderabbit", "codex"], limits=[limit, "conflicts not reported"])
    assert reviewers.request(adapter, {}, snap(), 1.0) == [limit, "asked CodeRabbit for a review of abc1234"]
    assert adapter.asks == 0 and adapter.posts == ["@coderabbitai review"]


def test_closed_pr_is_not_asked():
    adapter = Fake()
    assert reviewers.request(adapter, {}, snap(state="merged"), 1.0) == []
    assert adapter.asks == 0


def asked(name="Copilot", at=1000.0):
    return {"asked": {name: {"head": HEAD, "at": at, "answered": False}}}


def test_settle_review_of_the_asked_head():
    header = asked()
    assert reviewers.settle(header, snap(reviews=[review("copilot-pull-request-reviewer")])) is None
    assert header["asked"]["Copilot"]["answered"] is True


def test_settle_ignores_a_review_of_another_head():
    header = asked()
    old = snap(reviews=[review("copilot-pull-request-reviewer", head="old", at=iso(5000))],
               comments=[post("copilot-pull-request-reviewer", iso(5000), kind="review")])
    reviewers.settle(header, old)
    assert header["asked"]["Copilot"]["answered"] is False


def test_settle_takes_a_plain_post_only_well_after_the_ask():
    for at, want in ((iso(950), False), (iso(1005), False), (iso(1119), False),
                     (iso(1120), True), (iso(1120, "+00:00"), True)):
        header = asked("CodeRabbit")
        reviewers.settle(header, snap(comments=[post("coderabbitai", at)]))
        assert header["asked"]["CodeRabbit"]["answered"] is want, at


def test_settle_takes_an_inline_post_after_the_ask_at_once():
    for at, want in ((iso(999), False), (iso(1030), True)):
        header = asked("CodeRabbit")
        reviewers.settle(header, snap(comments=[post("coderabbitai", at, kind="thread", path="a.py")]))
        assert header["asked"]["CodeRabbit"]["answered"] is want, at


def test_settle_a_thread_without_a_path_waits_like_a_plain_post():
    for at, want in ((iso(1030), False), (iso(1130, "+00:00"), True)):
        header = asked("CodeRabbit")
        reviewers.settle(header, snap(comments=[post("coderabbitai", at, kind="thread")]))
        assert header["asked"]["CodeRabbit"]["answered"] is want, at


def test_asks_again_once_an_adopted_pending_review_is_gone():
    adapter, header = Fake(), {}
    pending = snap(pending=["copilot-pull-request-reviewer"])
    reviewers.request(adapter, header, pending, 5.0)
    assert header["asked"]["Copilot"]["adopted"] is True
    assert reviewers.request(adapter, header, pending, 6.0) == []
    assert reviewers.request(adapter, header, snap(), 7.0) == ["asked Copilot for a review of abc1234"]
    assert header["asked"]["Copilot"] == {"head": HEAD, "at": 7.0, "answered": False}
    assert reviewers.request(adapter, header, snap(), 8.0) == []
    assert adapter.asks == 1


def test_is_trigger():
    assert reviewers.is_trigger("@coderabbitai review")
    assert reviewers.is_trigger("  bugbot run\n")
    assert not reviewers.is_trigger("please @codex review this")
    assert not reviewers.is_trigger("")


def test_a_person_who_only_approved_is_not_asked_as_a_bot():
    adapter, header = Fake(copilot=False), {}
    approved = {**review("claude-dupont"), "bot": False}
    assert reviewers.request(adapter, header, snap(reviews=[approved]), 1.0) == [NO_AI]
    assert adapter.posts == []
    header = asked("Claude")
    reviewers.settle(header, snap(reviews=[approved]))
    assert header["asked"]["Claude"]["answered"] is False


def test_an_unconfirmed_second_ask_is_not_waited_for_after_the_lists_are_joined():
    adapter, saved = Fake(), {}
    reviewers.request(adapter, saved, snap(pending=["copilot-pull-request-reviewer"]), 5.0)
    adapter.copilot, header = False, {"asked": dict(saved["asked"])}
    reviewers.request(adapter, header, snap(), 6.0)
    joined = {**saved["asked"], **header["asked"]}  # how the caller saves it
    assert joined["Copilot"]["head"] != HEAD


def said(at, bot=True, author="coderabbitai"):
    return {"author": author, "at": at, "bot": bot, "mark": None}


def test_a_bot_reply_in_an_older_thread_settles_nothing():
    for kind, path in (("thread", "a.py"), ("thread", "")):
        header = asked("CodeRabbit")
        old = {"kind": kind, "path": path, "messages": [said(iso(10), False, "ann"), said(iso(5000))]}
        older = {"kind": kind, "path": path, "messages": [said(iso(10)), said(iso(5000))]}
        reviewers.settle(header, snap(comments=[old, older]))
        assert header["asked"]["CodeRabbit"]["answered"] is False


def test_only_the_bot_account_settles():
    header = asked("CodeRabbit")
    reviewers.settle(header, snap(comments=[post("coderabbit-fan", iso(5000), bot=False, path="a.py")]))
    assert header["asked"]["CodeRabbit"]["answered"] is False


def test_a_reply_only_review_is_not_an_answer():
    talk = {**review("copilot-pull-request-reviewer"), "bot": True, "reply_only": True}
    header = asked()
    reviewers.settle(header, snap(reviews=[talk]))
    assert header["asked"]["Copilot"]["answered"] is False
    adapter = Fake()
    reviewers.request(adapter, {}, snap(reviews=[talk]), 1.0)
    assert adapter.asks == 1


@pytest.mark.parametrize("review_head, answered", [("0000old", False), (HEAD, True), ("", True), (None, True)])
def test_an_inline_post_settles_only_the_commit_its_review_was_for(review_head, answered):
    comment = post("coderabbitai", iso(2000), kind="thread", path="a.py")
    if review_head is not None:
        comment["review_head"] = review_head
    header = {"asked": {"CodeRabbit": {"head": HEAD, "at": 1000.0, "answered": False}}}
    reviewers.settle(header, snap(comments=[comment]))
    assert header["asked"]["CodeRabbit"]["answered"] is answered


def test_a_trigger_that_may_have_arrived_is_not_posted_again_for_that_head():
    adapter, header = Fake(copilot=False, seen=["coderabbitai"], unsure={"@coderabbitai review"}), {}
    lines = reviewers.request(adapter, header, snap(), 1000.0)
    assert "asked CodeRabbit for a review of abc1234, but cannot tell whether it arrived: no answer" in lines
    assert header["asked"]["CodeRabbit"] == {"head": HEAD, "at": 1000.0, "answered": False}
    reviewers.request(adapter, header, snap(), 2000.0)
    assert adapter.posts == ["@coderabbitai review"]
    reviewers.request(adapter, header, snap(head="fff0000aaa"), 3000.0)
    assert len(adapter.posts) == 2


def test_a_refused_trigger_is_tried_again():
    adapter, header = Fake(copilot=False, seen=["coderabbitai"], fail={"@coderabbitai review"}), {}
    reviewers.request(adapter, header, snap(), 1000.0)
    assert header["asked"] == {}
    adapter.fail.clear()
    reviewers.request(adapter, header, snap(), 2000.0)
    assert adapter.posts == ["@coderabbitai review"]
