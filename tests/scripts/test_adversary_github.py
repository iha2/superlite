import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
COPILOT = "copilot-pull-request-reviewer"
sys.path.insert(0, str(HERE.parents[1] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(HERE))

import adversary_github as gh  # noqa: E402
import adversary_host as host  # noqa: E402
from gh_fake import HEAD, GhFake, check_run, new_pr, who  # noqa: E402


def make(fake=None, server="github.com"):
    fake = fake or GhFake(new_pr(server=server))
    return fake, gh.GitHub("o/r", server, run=fake)


def by_kind(snap, kind):
    return [c for c in snap["comments"] if c["kind"] == kind]


def test_snapshot_shape():
    fake, a = make()
    fake.add_thread("caf\u00e9 \U0001F600")
    fake.add_review("needs work")
    fake.add_comment("hello")
    fake.add_review("draft", state="PENDING")
    fake.pr["requests"] = [who("copilot-pull-request-reviewer", True), who("bob")]
    s = a.snapshot(9)
    assert (s["host"], s["repo"], s["pr"], s["state"], s["head"], s["me"]) == ("github", "o/r", 9, "open", HEAD, "me")
    assert (s["conflict"], s["decision"], s["gaps"]) == (False, "none", [])
    assert s["pending_ai"] == ["copilot-pull-request-reviewer"]
    assert [c["kind"] for c in s["comments"]] == ["thread", "review", "comment"]
    assert s["comments"][0]["body"] == "caf\u00e9 \U0001F600" and s["comments"][0]["resolvable"]
    assert [r["head"] for r in s["reviews"]] == [HEAD]


def test_pages_every_connection():
    fake, a = make()
    fake.page = 2
    for i in range(5):
        fake.add_thread(f"t{i}")
        fake.add_review(f"r{i}")
        fake.add_comment(f"c{i}")
        fake.set_check(f"job{i}")
    s = a.snapshot(9)
    assert [len(by_kind(s, k)) for k in ("thread", "review", "comment")] == [5, 5, 5]
    assert len(s["checks"]) == 5 and len(s["reviews"]) == 5


def test_latest_run_of_a_check_wins():
    fake, a = make()
    older = check_run("test", "FAILURE", at="2026-01-01T00:00:00Z")
    fake.pr["checks"] = [check_run("test", "SUCCESS", at="2026-01-02T00:00:00Z"), older,
                         check_run("lint", "", "IN_PROGRESS"),
                         {"__typename": "StatusContext", "context": "ext", "state": "ERROR",
                          "targetUrl": None, "createdAt": "2026-01-01T00:00:00Z"}]
    assert [(c["name"], c["state"]) for c in a.snapshot(9)["checks"]] == [
        ("CI / lint", "pending"), ("CI / test", "pass"), ("ext", "fail")]


def test_head_moved_is_a_gap():
    fake, a = make()
    fake.page, fake.checks_head = 1, "b" * 40
    fake.set_check("one")
    fake.set_check("two")
    assert a.snapshot(9)["gaps"] == ["the PR moved while it was read"]


def long_thread(posts=101):
    fake, a = make()
    t = fake.add_thread("first")
    for n in range(2, posts + 1):
        fake.add_reply(t["id"], f"post {n}")
    return fake, a, t


def test_a_thread_of_more_than_a_page_of_posts_is_read_whole():
    fake, a, t = long_thread(205)
    snap = a.snapshot(9)
    (comment,) = snap["comments"]
    assert snap["gaps"] == [] and not comment.get("incomplete")
    assert [m["body"] for m in comment["messages"]][-1] == "post 205" and len(comment["messages"]) == 205
    fake.add_reply(t["id"], "after the hundredth")
    assert a.snapshot(9)["comments"][0]["fp"] != comment["fp"]


def test_a_thread_that_cannot_be_read_whole_is_flagged():
    fake, a, t = long_thread()
    fake.fail("thread posts")
    snap = a.snapshot(9)
    (comment,) = snap["comments"]
    assert comment["incomplete"] and comment["done"] is None
    assert snap["gaps"] == [f"thread {t['posts'][0]['url']}: not every post could be read"]


def test_an_inline_post_carries_the_commit_its_review_was_for():
    fake, a = make()
    fake.add_thread("x")
    old = fake.pr["head"]
    fake.move_head("c" * 40)
    assert a.snapshot(9)["comments"][0]["review_head"] == old


def test_only_our_marker_counts():
    fake, a = make()
    t = fake.add_thread("fix it")
    fp = a.snapshot(9)["comments"][0]["fp"]
    fake.add_reply(t["id"], "no " + host.marker("answered", "thread:" + t["id"], fp), "mallory")
    assert a.snapshot(9)["comments"][0]["done"] is None


def test_reply_body_goes_by_stdin():
    fake, a = make()
    t = fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]
    body = 'Fixed $(rm -rf /) "x" \u2713 ' + host.marker("fixed", item["key"], item["fp"], "abc1234")
    url = a.reply(9, item, body)
    argv, stdin = fake.calls[-1]
    assert url == t["posts"][-1]["url"] and t["posts"][-1]["body"] == body
    assert json.loads(stdin)["variables"] == {"id": t["id"], "body": body}
    assert not any("rm -rf" in x for x in argv)
    assert a.snapshot(9)["comments"][0]["done"]["state"] == "fixed"


@pytest.mark.parametrize("add", ["add_comment", "add_review"])
def test_reply_without_a_thread_is_a_linked_pr_comment(add):
    fake, a = make()
    getattr(fake, add)("please")
    item = a.snapshot(9)["comments"][0]
    url = a.reply(9, item, "No. " + host.marker("answered", item["key"], item["fp"]))
    argv, stdin = fake.calls[-1]
    assert argv == ["gh", "pr", "comment", "9", "--repo", "o/r", "--body-file", "-"]
    assert stdin.startswith(f"Re: {item['url']}\n\nNo. ") and url == fake.pr["comments"][-1]["url"]
    assert a.snapshot(9)["comments"][0]["done"]["state"] == "answered"
    before = len(fake.calls)
    a.resolve(9, item)
    assert len(fake.calls) == before


def test_resolve_and_unresolve():
    fake, a = make()
    t = fake.add_thread("x")
    item = a.snapshot(9)["comments"][0]
    a.resolve(9, item)
    assert a.snapshot(9)["comments"][0]["resolved"]
    fake.unresolve(t["id"])
    assert not a.snapshot(9)["comments"][0]["resolved"]


@pytest.mark.parametrize("what, act", [
    ("resolveReviewThread", lambda a, c: a.resolve(9, c)),
    ("addPullRequestReviewThreadReply", lambda a, c: a.reply(9, c, "b")),
    ("pr comment", lambda a, c: a.post(9, "b")),
    ("pr edit", lambda a, c: a.ask_copilot(9)),
])
def test_a_failed_write_is_a_host_error_once(what, act):
    fake, a = make()
    fake.add_thread("x")
    item = a.snapshot(9)["comments"][0]
    fake.fail(what)
    with pytest.raises(host.HostError, match="failed"):
        act(a, item)
    act(a, item)


def test_ask_copilot_true_when_confirmed():
    fake, a = make()
    assert a.ask_copilot(9) is True
    assert ["gh", "pr", "edit", "9", "--repo", "o/r", "--add-reviewer", "@copilot"] in [c[0] for c in fake.calls]


def test_ask_copilot_false_when_not_confirmed():
    fake, a = make()
    fake.copilot = False
    fake.pr["requests"] = [who("bob")]
    assert a.ask_copilot(9) is False


def test_ghes_never_asks_copilot():
    fake, a = make(server="ghes.example")
    assert a.ask_copilot(9) is False and fake.calls == []
    assert any("review" in x.lower() and "Copilot" in x for x in a.limits)
    a.post(9, "hi")
    assert fake.calls[-1][0][4:6] == ["--repo", "ghes.example/o/r"]
    a.snapshot(9)
    assert fake.calls[-1][0][3:5] == ["--hostname", "ghes.example"]


def test_limits_on_github_com():
    _, a = make()
    assert len(a.limits) == 1 and "cannot be resolved" in a.limits[0]


def test_seen_ai_returns_bots_only():
    fake, a = make()
    fake.pr["history"] = [who("coderabbitai", True), who("alice"), who("coderabbitai", True), who("codex", True), None]
    assert a.seen_ai() == ["coderabbitai", "codex"]


def raiser(error):
    def run(*args, **kwargs):
        raise error
    return run


@pytest.mark.parametrize("error", [FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 60)])
def test_gh_missing_and_timeout_are_host_errors(error):
    with pytest.raises(host.HostError, match="gh did not run"):
        gh.GitHub("o/r", run=raiser(error)).snapshot(9)
    with pytest.raises(host.HostError, match="gh did not run"):
        gh.locate(Path("."), 9, run=raiser(error))


def answers(code, out, err=""):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, err)


@pytest.mark.parametrize("run", [
    answers(0, "<html>"), answers(0, "[]"), answers(0, '{"data": null}'),
    answers(0, '{"errors": [{"message": "bad ghp_SECRET123"}]}'),
    answers(1, "", "bad credentials ghp_SECRET123 github_pat_SECRET"),
])
def test_bad_answers_are_host_errors_without_tokens(run):
    with pytest.raises(host.HostError) as e:
        gh.GitHub("o/r", run=run).snapshot(9)
    assert "SECRET" not in str(e.value)


def test_unknown_pr_is_a_host_error():
    _, a = make()
    with pytest.raises(host.HostError, match="no pull request o/r#10"):
        a.snapshot(10)


def test_locate(tmp_path):
    fake = GhFake()
    seen = []

    def run(argv, **kw):
        seen.append((argv, kw["cwd"]))
        return fake(argv, **kw)

    assert gh.locate(tmp_path, 9, run=run) == "https://github.com/o/r/pull/9"
    assert gh.locate(tmp_path, 0, run=run) == "https://github.com/o/r/pull/9"
    assert [a for a, _ in seen] == [["gh", "pr", "view", "9", "--json", "url"], ["gh", "pr", "view", "--json", "url"]]
    assert seen[0][1] == tmp_path


@pytest.mark.parametrize("status", ["QUEUED", "IN_PROGRESS", "WAITING"])
def test_unfinished_run_without_a_start_wins(status):
    fake, a = make()
    done, queued = check_run("test"), check_run("test", None, status, at=None)
    for runs in ([done, queued], [queued, done]):
        fake.pr["checks"] = runs
        assert [c["state"] for c in a.snapshot(9)["checks"]] == ["pending"]


@pytest.mark.parametrize("states, want", [
    ([("ann", "CHANGES_REQUESTED")], "changes_requested"),
    ([("ann", "APPROVED")], "approved"),
    ([("ann", "CHANGES_REQUESTED"), ("bob", "APPROVED")], "changes_requested"),
    ([("ann", "CHANGES_REQUESTED"), ("ann", "APPROVED")], "approved"),
    ([("ann", "CHANGES_REQUESTED"), ("ann", "COMMENTED")], "changes_requested"),
    ([("ann", "CHANGES_REQUESTED"), ("ann", "DISMISSED")], "none"),
    ([("ann", "COMMENTED")], "none"),
])
def test_decision_is_computed_when_github_gives_none(states, want):
    fake, a = make()
    for i, (author, state) in enumerate(states):
        fake.add_review("x", author=author, state=state, at=f"2026-01-0{i + 1}T00:00:00Z")
    assert a.snapshot(9)["decision"] == want


def test_a_given_decision_stays():
    fake, a = make()
    fake.add_review("x", state="CHANGES_REQUESTED")
    fake.pr["reviewDecision"] = "REVIEW_REQUIRED"
    assert a.snapshot(9)["decision"] == "review_required"


@pytest.mark.parametrize("call", [
    ["gh", "pr", "merge", "9"], ["gh", "pr", "review", "9", "--approve"], ["gh", "api", "repos/o/r"],
])
def test_fake_raises_on_unknown_command(call):
    with pytest.raises(AssertionError):
        GhFake()(call)


@pytest.mark.parametrize("n", [9, 10, None])
def test_fake_raises_on_unknown_mutation(n):
    body = json.dumps({"query": "mutation{mergePullRequest{x}}", "variables": {"n": n}})
    with pytest.raises(AssertionError):
        GhFake()(["gh", "api", "graphql"], input=body)


def test_a_failed_run_of_another_event_is_not_hidden_by_a_later_pass():
    fake, a = make()
    fake.pr["checks"] = [check_run("test", "FAILURE", at="2026-01-01T00:00:00Z", event="push"),
                         check_run("test", "SUCCESS", at="2026-01-02T00:00:00Z")]
    assert [(c["name"], c["state"]) for c in a.snapshot(9)["checks"]] == [("CI / test", "fail")]
    fake.pr["checks"].append(check_run("test", "SUCCESS", at="2026-01-03T00:00:00Z", event="push"))
    assert [c["state"] for c in a.snapshot(9)["checks"]] == ["pass"]


@pytest.mark.parametrize("state, gap", [("OPEN", True), ("MERGED", False)])
def test_unknown_mergeability_of_an_open_pr_is_a_gap(state, gap):
    fake, a = make()
    fake.pr.update(state=state, mergeable="UNKNOWN")
    snap = a.snapshot(9)
    assert snap["conflict"] is None
    assert snap["gaps"] == (["GitHub has not worked out yet whether there are merge conflicts"] if gap else [])


BLOCKED_GAP = ("GitHub blocks the merge and does not say why: a required check may not have reported, "
               "or a branch rule is not met")


def blocked(**over):
    fake, a = make()
    fake.pr.update({"mergeStateStatus": "BLOCKED", **over})
    return fake, a


def test_blocked_without_a_visible_reason_is_a_gap():
    fake, a = blocked()
    fake.set_check("one")
    t = fake.add_thread("done")
    t["isResolved"] = True
    assert a.snapshot(9)["gaps"] == [BLOCKED_GAP]


@pytest.mark.parametrize("why", [
    lambda f: f.set_check("one", "", "IN_PROGRESS"), lambda f: f.set_check("one", "FAILURE"),
    lambda f: f.add_thread("open"), lambda f: f.add_thread("our own", "me"),
    lambda f: f.pr.update(reviewDecision="REVIEW_REQUIRED"),
    lambda f: f.pr.update(reviewDecision="CHANGES_REQUESTED"),
])
def test_blocked_with_a_visible_reason_adds_nothing(why):
    fake, a = blocked()
    why(fake)
    assert a.snapshot(9)["gaps"] == []


@pytest.mark.parametrize("over", [{"mergeStateStatus": "CLEAN"}, {"mergeStateStatus": "UNKNOWN"},
                                  {"mergeStateStatus": None}, {"state": "MERGED"}])
def test_no_blocked_gap_otherwise(over):
    _, a = blocked(**over)
    assert a.snapshot(9)["gaps"] == []


def test_a_server_without_merge_state_still_reads():
    fake = GhFake(new_pr(server="ghes.example"))

    def old(argv, input=None, **kw):
        if "mergeStateStatus" in (input or ""):
            return subprocess.CompletedProcess(argv, 1, "", "gh: Field 'mergeStateStatus' doesn't exist")
        return fake(argv, input=input, **kw)

    a = gh.GitHub("o/r", "ghes.example", run=old)
    assert a.snapshot(9)["gaps"] == []


@pytest.mark.parametrize("edited, done", [("2026-01-03T00:00:00Z", False), ("2026-01-01T12:00:00Z", True), (None, True)])
def test_old_marker_against_an_edited_post(edited, done):
    fake, a = make()
    thread = fake.add_thread("please fix")
    fake.add_reply(thread["id"], "No. <!-- adversary -->", "me", at="2026-01-02T00:00:00Z")
    if edited:
        fake.edit(thread["posts"][0], edited)
    assert bool(a.snapshot(9)["comments"][0]["done"]) is done


def test_every_post_is_asked_for_its_edit_time():
    assert [q.count("lastEditedAt") for q in (gh.THREADS, gh.REVIEWS, gh.COMMENTS)] == [1, 1, 1]


def test_head_repo_is_the_one_that_holds_the_branch():
    fake, a = make()
    assert a.snapshot(9)["head_repo"] == "o/r"
    fake.pr["headRepository"] = {"nameWithOwner": "eve/r"}
    assert a.snapshot(9)["head_repo"] == "eve/r"
    fake.pr["headRepository"] = None
    assert a.snapshot(9)["head_repo"] == ""


@pytest.mark.parametrize("over, want", [
    ({}, []), ({"isDraft": True}, ["the PR is a draft"]),
    ({"mergeStateStatus": "BEHIND"}, ["the branch is behind its base and must be updated"]),
    ({"isDraft": True, "mergeStateStatus": "BLOCKED"}, ["the PR is a draft"]),
    ({"isDraft": True, "state": "MERGED"}, []),
])
def test_why_the_host_would_not_merge(over, want):
    fake, a = make()
    fake.pr.update(over)
    snap = a.snapshot(9)
    assert (snap["blocked"], snap["gaps"]) == (want, [])


def review_of(fake, comments, body="", state="COMMENTED"):
    node = fake.add_review(body, author=COPILOT, bot=True, state=state)
    node["comments"] = comments
    return node


def nodes(*replies, total=None):
    rows = [{"replyTo": {"id": "c"} if reply else None} for reply in replies]
    return {"totalCount": len(rows) if total is None else total, "nodes": rows}


@pytest.mark.parametrize("review, reply_only", [
    (dict(comments=nodes(True)), True),
    (dict(comments=nodes(True, True)), True),
    (dict(comments=nodes(True, total=2)), True),  # the rest could not be read
    (dict(comments=nodes(total=1)), True),
    (dict(comments=None), True),
    (dict(comments=nodes(True, False)), False),
    (dict(comments=nodes()), False),
    (dict(comments=nodes(True), body="looks good"), False),
    (dict(comments=nodes(True), state="APPROVED"), False),
])
def test_a_review_that_only_replies_is_flagged(review, reply_only):
    fake, a = make()
    review_of(fake, **review)
    assert a.snapshot(9)["reviews"][0]["reply_only"] is reply_only


def test_reviews_are_asked_for_their_replies():
    assert "replyTo" in gh.REVIEWS


def test_a_bot_reply_in_a_thread_is_a_reply_only_review():
    fake, a = make()
    thread = fake.add_thread("use a constant", author=COPILOT, bot=True)
    fake.add_reply(thread["id"], "thanks", author=COPILOT, bot=True)
    assert [r["reply_only"] for r in a.snapshot(9)["reviews"]] == [True]


@pytest.mark.parametrize("broken", [{"commits": {"nodes": []}}, {"other": 1}, {"commits": None}])
def test_an_answer_of_another_shape_is_a_host_error(broken):
    fake, a = make()
    real = fake._read
    fake._read = lambda q, c: broken if "statusCheckRollup" in q else real(q, c)
    with pytest.raises(host.HostError, match="expected shape"):
        a.snapshot(9)


OPEN_TALK = "GitHub blocks the merge: a conversation is still unresolved"


@pytest.mark.parametrize("why, want", [
    (lambda f: None, [OPEN_TALK]),
    (lambda f: f.set_check("one", "FAILURE"), []),
    (lambda f: f.pr.update(reviewDecision="REVIEW_REQUIRED"), []),
    (lambda f: f.pr.update(isDraft=True), ["the PR is a draft"]),
    (lambda f: f.pr.update(mergeStateStatus="CLEAN"), []),
    (lambda f: f.pr.update(state="CLOSED"), []),
])
def test_an_unresolved_thread_that_alone_explains_a_block_is_named(why, want):
    fake, a = blocked()
    fake.add_thread("I disagree")
    why(fake)
    snap = a.snapshot(9)
    assert (snap["blocked"], snap["gaps"]) == (want, [])


def test_one_thread_is_read_as_the_snapshot_reads_it():
    fake, a = make()
    t = fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]
    assert a.thread(9, item) == item
    fake.add_reply(t["id"], "still wrong", "mallory")
    before = len(fake.calls)
    assert a.thread(9, item)["fp"] != item["fp"] and len(fake.calls) == before + 1  # one request, not a snapshot


@pytest.mark.parametrize("error", [KeyError, IndexError, TypeError, AttributeError])
@pytest.mark.parametrize("read", [lambda a, c: a.thread(9, c), lambda a, c: a.snapshot(9)], ids=["thread", "snapshot"])
def test_a_read_that_fails_on_an_odd_answer_is_a_host_error(monkeypatch, read, error):
    fake, a = make()
    fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]

    def odd(*args, **kwargs):
        raise error("x")
    monkeypatch.setattr(a, "graphql", odd)
    with pytest.raises(host.HostError, match="shape"):
        read(a, item)


def states(fake, a, runs):
    """The states shown for these runs, which must not depend on the order GitHub lists them in."""
    seen = []
    for order in (runs, runs[::-1]):
        fake.pr["checks"] = order
        seen.append([c["state"] for c in a.snapshot(9)["checks"]])
    assert seen[0] == seen[1]
    return seen[0]


def test_a_run_cancelled_before_it_started_beats_an_older_success():
    fake, a = make()
    older = check_run("test", "SUCCESS", at="2026-01-01T00:00:00Z")
    cancelled = check_run("test", "CANCELLED", at=None)
    assert states(fake, a, [older, cancelled]) == ["fail"]
    assert states(fake, a, [older, cancelled, check_run("test", "SUCCESS", at="2026-01-02T00:00:00Z")]) == ["pass"]


def test_of_two_runs_started_at_once_the_newer_one_wins():
    fake, a = make()
    assert states(fake, a, [check_run("test", "FAILURE"), check_run("test", "SUCCESS")]) == ["pass"]
    assert states(fake, a, [check_run("test", "SUCCESS"), check_run("test", "FAILURE")]) == ["fail"]


def test_a_run_without_an_id_is_replaced_by_none():
    fake, a = make()
    runs = [check_run("test", "FAILURE", at="2026-01-01T00:00:00Z"),
            check_run("test", "SUCCESS", at="2026-01-02T00:00:00Z")]
    for run in runs:
        run["databaseId"] = None
    assert states(fake, a, runs) == ["fail"]


def test_runs_without_an_id_that_look_alike_keep_the_worst_result():
    fake, a = make()
    runs = [check_run("test", "FAILURE"), check_run("test", "SUCCESS")]  # same link, same start
    for run in runs:
        run["databaseId"] = None
    assert states(fake, a, runs) == ["fail"]


@pytest.mark.parametrize("act", [
    lambda a, c: a.reply(9, c, "done"), lambda a, c: a.resolve(9, c), lambda a, c: a.ask_copilot(9),
    lambda a, c: a.seen_ai()], ids=["reply", "resolve", "ask_copilot", "seen_ai"])
def test_every_adapter_method_reports_an_odd_answer(monkeypatch, act):
    fake, a = make()
    fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]

    def odd(*args, **kwargs):
        raise TypeError("x")
    monkeypatch.setattr(a, "graphql", odd)
    with pytest.raises(host.HostError, match="shape"):
        act(a, item)


def test_a_reply_answered_without_a_comment_is_a_host_error(monkeypatch):
    fake, a = make()
    fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]
    monkeypatch.setattr(a, "graphql", lambda *_, **__: {"addPullRequestReviewThreadReply": {"comment": None}})
    with pytest.raises(host.HostError, match="shape"):
        a.reply(9, item, "done")


@pytest.mark.parametrize("said, unsure", [
    ("HTTP 502: Bad Gateway", True), ("unexpected EOF", True), ("read tcp 1.2.3.4: i/o timeout", True),
    ("HTTP 403: Forbidden", False), ("dial tcp 1.2.3.4: i/o timeout", False), ("could not resolve to a PullRequest", False)])
def test_a_failed_post_says_whether_it_may_have_arrived(said, unsure):
    def run(cmd, **_):
        return subprocess.CompletedProcess(cmd, 1, "", said)
    with pytest.raises(host.HostError) as e:
        gh.GitHub("o/r", run=run).post(9, "hi")
    assert isinstance(e.value, host.Unsure) is unsure


@pytest.mark.parametrize("error, unsure", [(subprocess.TimeoutExpired("gh", 60), True), (FileNotFoundError("gh"), False)])
def test_a_gh_that_was_stopped_may_have_posted(error, unsure):
    def run(*_, **__):
        raise error
    with pytest.raises(host.HostError) as e:
        gh.GitHub("o/r", run=run).post(9, "hi")
    assert isinstance(e.value, host.Unsure) is unsure


@pytest.mark.parametrize("out, unsure", [
    ("<html>502</html>", True), ("", True), ('{"data": null}', True), ("{}", True),
    ('{"errors": [{"message": "Something went wrong while executing your query"}]}', True),
    ('{"errors": [{"message": "Resource not accessible by integration"}]}', False)],
    ids=["not json", "empty", "null data", "no data", "failed midway", "refused"])
def test_a_reply_with_an_unusable_answer_may_have_arrived(out, unsure):
    fake, a = make()
    fake.add_thread("fix it")
    item = a.snapshot(9)["comments"][0]
    broken = gh.GitHub("o/r", run=lambda cmd, **_: subprocess.CompletedProcess(cmd, 0, out, ""))
    with pytest.raises(host.HostError) as e:
        broken.reply(9, item, "done")
    assert isinstance(e.value, host.Unsure) is unsure


@pytest.mark.parametrize("said", [
    "stream error: stream ID 1; INTERNAL_ERROR", "http2: server sent GOAWAY", "write: broken pipe", "a text nobody knows", "",
    "wsarecv: An existing connection was forcibly closed by the remote host.", "invalid character '<' looking for a value",
    "GraphQL: Something went wrong while executing your query", "gh: Bad gateway (HTTP 502)"])
def test_a_failure_that_proves_no_refusal_may_have_posted(said):
    with pytest.raises(host.Unsure):
        gh.GitHub("o/r", run=lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", said)).post(9, "hi")


@pytest.mark.parametrize("said", [
    "HTTP 401: Bad credentials", "gh: Not Found (HTTP 404)", "non-200 OK status code: 403 Forbidden", "GraphQL: was submitted too quickly",
    "gh: Resource not accessible by integration", "To get started with GitHub CLI, please run:  gh auth login",
    "error connecting to api.github.com", "tls: failed to verify certificate: x509: unknown authority",
    "dial tcp: lookup api.github.com: no such host", "API rate limit exceeded for user"])
def test_a_proven_refusal_can_be_tried_again_at_once(said):
    with pytest.raises(host.HostError) as e:
        gh.GitHub("o/r", run=lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", said)).post(9, "hi")
    assert not isinstance(e.value, host.Unsure)


def test_a_gh_killed_by_a_signal_may_have_posted():
    with pytest.raises(host.Unsure):
        gh.GitHub("o/r", run=lambda cmd, **_: subprocess.CompletedProcess(cmd, -9, "", "gh: Not Found (HTTP 404)")).post(9, "hi")


def in_suite(suite, *runs):
    for r in runs:
        r["checkSuite"]["databaseId"] = suite
    return list(runs)


def test_two_jobs_of_one_name_in_one_run_show_as_the_worst():
    """GitHub lists only the newest attempt of a workflow run, so these are two jobs and not a rerun."""
    fake, a = make()
    for one, two, want in (("FAILURE", "SUCCESS", "fail"), ("SUCCESS", "FAILURE", "fail"), ("SUCCESS", "SUCCESS", "pass")):
        assert states(fake, a, in_suite(5, check_run("test", one), check_run("test", two))) == [want]


def test_a_newer_run_of_the_workflow_replaces_all_jobs_of_that_name():
    fake, a = make()
    old = in_suite(5, check_run("test", "FAILURE"), check_run("test", "SUCCESS"))
    new = in_suite(6, check_run("test", "SUCCESS"), check_run("test", "SUCCESS"))
    assert states(fake, a, new + old) == ["pass"]
    new[0]["conclusion"] = "FAILURE"
    assert states(fake, a, old + new) == ["fail"]


def test_a_check_an_app_posts_again_replaces_its_last_one():
    fake, a = make()
    runs = in_suite(5, check_run("scan", "FAILURE"), check_run("scan", "SUCCESS"))
    for r in runs:
        r["checkSuite"]["workflowRun"] = None  # not GitHub Actions: an app keeps one suite per commit
    assert states(fake, a, runs) == ["pass"]


def test_a_run_that_skips_the_job_does_not_replace_its_failure():
    """A label starts the workflow again on the same commit, and its `if` skips the test that failed."""
    fake, a = make()
    failed, skipped = in_suite(5, check_run("test", "FAILURE")), in_suite(6, check_run("test", "SKIPPED"))
    assert states(fake, a, failed + skipped) == ["fail"]
    assert states(fake, a, skipped) == ["pass"]
    assert states(fake, a, failed + skipped + in_suite(7, check_run("test", "SUCCESS"))) == ["pass"]


def test_a_report_that_a_step_posts_again_replaces_its_last_one():
    """It shares the suite of the workflow but is no job, so nothing says GitHub drops the one before a rerun."""
    fake, a = make()
    runs = in_suite(5, check_run("report", "FAILURE"), check_run("report", "SUCCESS"))
    for r in runs:
        r["detailsUrl"] = f"https://github.com/o/r/runs/{r['databaseId']}"
    assert states(fake, a, runs) == ["pass"]


@pytest.mark.parametrize("job, report, want", [("FAILURE", "SUCCESS", "fail"), ("SUCCESS", "FAILURE", "fail"),
                                               ("SUCCESS", "SUCCESS", "pass")])
def test_a_posted_report_never_hides_a_job_of_its_name(job, report, want):
    fake, a = make()
    runs = in_suite(5, check_run("test", job), check_run("test", report))
    runs[1]["detailsUrl"] = "https://github.com/o/r/runs/1"
    assert states(fake, a, runs) == [want]


def test_jobs_whose_run_is_not_named_show_as_the_worst():
    fake, a = make()
    unnamed = in_suite(None, check_run("test", "FAILURE"), check_run("test", "SUCCESS"))
    assert states(fake, a, unnamed) == ["fail"]
    assert states(fake, a, unnamed[:1] + in_suite(5, check_run("test", "SUCCESS"))) == ["fail"]
    assert states(fake, a, unnamed[1:]) == ["pass"]


@pytest.mark.parametrize("newer, older, want", [("FAILURE", "SUCCESS", "fail"), ("SUCCESS", "FAILURE", "fail"),
                                                ("SUCCESS", "SUCCESS", "pass"), ("FAILURE", "SKIPPED", "fail")])
def test_a_late_job_of_an_older_run_does_not_hide_the_newer_run(newer, older, want):
    """GitHub makes a job once those it needs are done, so an older run can make its job after a newer run did."""
    fake, a = make()
    runs = in_suite(6, check_run("test", newer)) + in_suite(5, check_run("test", older))
    assert states(fake, a, runs) == [want]


def test_a_run_is_replaced_only_by_one_newer_in_both_ways():
    fake, a = make()
    newest_run, failed, latest_job = (in_suite(n, check_run("test", c)) for n, c in ((7, "SUCCESS"), (6, "FAILURE"), (5, "SUCCESS")))
    assert states(fake, a, newest_run + failed + latest_job) == ["fail"]
    assert states(fake, a, newest_run + failed + latest_job + in_suite(8, check_run("test", "SUCCESS"))) == ["pass"]
