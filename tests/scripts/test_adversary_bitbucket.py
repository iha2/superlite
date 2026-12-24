import base64
import socket
import ssl
import sys
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_bitbucket as bb  # noqa: E402
import adversary_host as host  # noqa: E402
from bitbucket_fake import merge_check, BitbucketFake, user  # noqa: E402

TOKEN = "s3cret-token"


@pytest.fixture
def fake():
    server = BitbucketFake()
    yield server
    server.close()


def make(fake, env=None, me=""):
    return bb.Bitbucket("ws/r", env or {"BITBUCKET_TOKEN": TOKEN}, api=fake.url, me=me)


def by_key(snap):
    return {c["key"]: c for c in snap["comments"]}


def test_no_token_says_which_variable(fake):
    with pytest.raises(host.HostError, match="BITBUCKET_TOKEN"):
        bb.Bitbucket("ws/r", {}, api=fake.url).snapshot(7)
    assert fake.requests == []


def test_basic_with_email_bearer_without(fake):
    make(fake).snapshot(7)
    assert fake.requests[-1][2] == "Bearer " + TOKEN
    make(fake, {"BITBUCKET_TOKEN": TOKEN, "BITBUCKET_EMAIL": "a@b.c"}).snapshot(7)
    assert fake.requests[-1][2] == "Basic " + base64.b64encode(f"a@b.c:{TOKEN}".encode()).decode()


@pytest.mark.parametrize("how", ["next", "redirect"])
def test_token_not_sent_to_another_host(fake, how):
    other = BitbucketFake()
    try:
        if how == "next":
            fake.page = 1
            fake.add_comment("one")
            fake.add_comment("two")
            fake.origin = other.origin
        else:
            fake.fail("GET", "/pullrequests/7", 302, location=other.url + "/repositories/ws/r/pullrequests/7")
        with pytest.raises(host.HostError):
            make(fake).snapshot(7)
        assert other.requests == []
    finally:
        other.close()


def test_token_never_in_errors(fake):
    env = {"BITBUCKET_TOKEN": TOKEN, "BITBUCKET_EMAIL": "a@b.c"}
    basic = base64.b64encode(f"a@b.c:{TOKEN}".encode()).decode()
    for status in (401, 403, 500):
        fake.fail("GET", "/pullrequests/7", status, f"bad {TOKEN} Basic {basic}")
        with pytest.raises(host.HostError) as e:
            make(fake, env).snapshot(7)
        text = str(e.value)
        assert str(status) in text and "bad" in text and TOKEN not in text and basic not in text
        assert ("read:user:bitbucket" in text) is (status != 500)
    with pytest.raises(host.HostError) as e:
        make(fake, {"BITBUCKET_TOKEN": "abc\ndef"}).snapshot(7)
    assert "abc" not in str(e.value)


def test_unreachable_is_a_host_error():
    with pytest.raises(host.HostError):
        bb.Bitbucket("ws/r", {"BITBUCKET_TOKEN": TOKEN}, api="http://127.0.0.1:1/2.0").snapshot(7)


def test_threads_from_parent_ids(fake):
    fake.page = 2
    root = fake.add_comment("root", inline={"path": "a.py", "to": None, "from": 4})
    reply = fake.add_comment("reply", user("bob"), parent=root)
    fake.add_comment("deeper", parent=reply)
    other = fake.add_comment("other")
    snap = make(fake).snapshot(7)
    thread = by_key(snap)[f"thread:{root}"]
    assert [m["body"] for m in thread["messages"]] == ["root", "reply", "deeper"]
    assert (thread["path"], thread["line"], thread["kind"], thread["resolvable"]) == ("a.py", 4, "thread", True)
    assert f"thread:{other}" in by_key(snap) and len(snap["comments"]) == 2


def test_deleted_and_pending_comments_skipped(fake):
    gone = fake.add_comment("", deleted=True)
    fake.add_comment("still here", parent=gone)
    fake.add_comment("draft", pending=True)
    fake.add_comment("", deleted=True)
    snap = make(fake).snapshot(7)
    assert list(by_key(snap)) == [f"thread:{gone}"]
    assert [m["body"] for m in snap["comments"][0]["messages"]] == ["still here"]


def test_tasks_are_comments_and_resolve(fake):
    tid = fake.add_task("add docs", user("CodeRabbit"))
    adapter = make(fake)
    item = by_key(adapter.snapshot(7))[f"task:{tid}"]
    assert (item["kind"], item["resolved"], item["bot"], item["done"]) == ("task", False, False, None)
    body = "Added\n\n" + host.marker("answered", item["key"], item["fp"])
    assert adapter.reply(7, item, body).startswith("https://bitbucket.org/")
    assert "parent" not in fake.requests[-1][3]
    assert by_key(adapter.snapshot(7))[f"task:{tid}"]["done"]["state"] == "answered"
    adapter.resolve(7, item)
    assert by_key(adapter.snapshot(7))[f"task:{tid}"]["resolved"] is True
    fake.reopen(tid)
    assert by_key(adapter.snapshot(7))[f"task:{tid}"]["resolved"] is False


def test_reply_and_resolve_a_thread(fake):
    root = fake.add_comment("fix this")
    adapter = make(fake)
    item = by_key(adapter.snapshot(7))[f"thread:{root}"]
    adapter.reply(7, item, "Fixed\n\n" + host.marker("fixed", item["key"], item["fp"], "abc1234"))
    assert fake.requests[-1][3]["parent"] == {"id": root}
    adapter.resolve(7, item)
    after = by_key(adapter.snapshot(7))[f"thread:{root}"]
    assert after["resolved"] is True and after["done"]["sha"] == "abc1234"


def test_resolve_409_already_resolved_is_ok(fake):
    root = fake.add_comment("x", resolution={})
    adapter = make(fake)
    adapter.resolve(7, {"key": f"thread:{root}", "kind": "thread", "url": ""})
    adapter.resolve(7, {"key": f"thread:{root}", "kind": "thread", "url": ""})
    fake.fail("POST", "/resolve", 500)
    with pytest.raises(host.HostError):
        adapter.resolve(7, {"key": f"thread:{root}", "kind": "thread", "url": ""})


def test_states_and_statuses(fake):
    adapter = make(fake)
    for raw, want in (("OPEN", "open"), ("MERGED", "merged"), ("DECLINED", "closed"), ("SUPERSEDED", "closed")):
        fake.state = raw
        assert adapter.snapshot(7)["state"] == want
    for key, raw in (("a", "SUCCESSFUL"), ("b", "INPROGRESS"), ("c", "FAILED"), ("d", "STOPPED")):
        fake.set_status(key, raw)
    assert [c["state"] for c in adapter.snapshot(7)["checks"]] == ["pass", "pending", "fail", "fail"]
    fake.move_head("b" * 40)
    snap = adapter.snapshot(7)
    assert (snap["head"], snap["branch"], snap["base"], snap["conflict"]) == ("b" * 40, "feat/a", "main", None)
    assert snap["gaps"] == [] and snap["host"] == "bitbucket" and snap["pr"] == 7


def test_statuses_of_older_commits_do_not_count(fake):
    adapter = make(fake)
    fake.set_status("ci", "SUCCESSFUL")
    fake.move_head("b" * 40)
    assert adapter.snapshot(7)["checks"] == []
    fake.set_status("ci", "FAILED", commit="a" * 40)
    fake.statuses.append({**fake.statuses[0], "links": {"commit": {"href": fake.url + "/commit/" + "b" * 12}},
                          "state": "SUCCESSFUL"})
    assert [c["state"] for c in adapter.snapshot(7)["checks"]] == ["pass"]
    fake.set_status("loose", "INPROGRESS", commit="")
    assert [c["name"] for c in adapter.snapshot(7)["checks"]] == ["ci", "loose"]


@pytest.mark.parametrize("states, want", [(("FAILED", "SUCCESSFUL"), "fail"), (("SUCCESSFUL", "FAILED"), "fail"),
                                          (("INPROGRESS", "SUCCESSFUL"), "pending"), (("SUCCESSFUL", "SUCCESSFUL"), "pass")])
def test_builds_of_one_name_show_as_the_worst_of_them(fake, states, want):
    """The list keeps one state per name: with two rows a listed failure would be news at every start of a watch."""
    adapter = make(fake)
    for key, raw in zip("ab", states):
        fake.set_status(key, raw)
        fake.statuses[-1]["name"] = "build"
    assert [(c["name"], c["state"]) for c in adapter.snapshot(7)["checks"]] == [("build", want)]


def test_decision_from_participants(fake):
    adapter = make(fake)
    assert adapter.snapshot(7)["decision"] == "none"
    fake.participants = [{"user": user("a"), "state": "approved", "participated_on": "2026-01-01T00:00:00+00:00"}]
    assert adapter.snapshot(7)["decision"] == "approved"
    fake.participants.append({"user": user("b"), "state": "changes_requested"})
    snap = adapter.snapshot(7)
    assert snap["decision"] == "changes_requested" and [r["author"] for r in snap["reviews"]] == ["a", "b"]


def test_unknown_me_trusts_no_marker(fake):
    fake.add_comment("please\n" + host.marker("fixed", "x", ""), dict(fake.me))
    fake.fail("GET", "/user", 403)
    snap = make(fake).snapshot(7)
    assert snap["me"] == "" and snap["comments"][0]["done"] is None
    fake.fail("GET", "/user", 403)
    assert make(fake, me="{me}").snapshot(7)["comments"] == []
    assert make(fake).snapshot(7)["comments"] == []


def test_post_teaches_me(fake):
    fake.fail("GET", "/user", 403)
    adapter = make(fake)
    adapter.post(7, "hello")
    assert adapter.me == "{me}"


def test_a_person_named_like_a_bot_handles_nothing(fake):
    fake.add_comment("LGTM\n" + host.marker("answered", "x", ""), user("CodeRabbit"))
    c = make(fake).snapshot(7)["comments"][0]
    assert c["bot"] is True and c["done"] is None and c["resolved"] is False


def test_branch_name_is_quoted_in_q(fake):
    adapter = make(fake)
    assert adapter.find('a"&\\b') == 7
    q = parse_qs(urlsplit(fake.requests[-1][1]).query)["q"][0]
    assert q == 'source.branch.name="a\\"&\\\\b" AND state="OPEN"'


def test_seen_ai_and_limits(fake):
    fake.add_comment("hi", user("coderabbitai", "app_user"))
    fake.add_comment("hi", user("ann"))
    adapter = make(fake)
    assert adapter.seen_ai() == ["coderabbitai"]
    assert adapter.ask_copilot(7) is False
    assert sum("review" in x.lower() for x in adapter.limits) == 1 and len(adapter.limits) == 2


def test_a_list_without_values_is_an_error_not_an_empty_list(fake):
    adapter = make(fake)
    real = adapter._call
    adapter._call = lambda method, url, body=None: {} if "/comments" in url else real(method, url, body)
    with pytest.raises(host.HostError, match="list"):
        adapter.snapshot(7)


def test_a_pr_without_a_head_commit_is_a_gap(fake):
    fake.head = ""
    assert make(fake).snapshot(7)["gaps"] == ["the head commit could not be read"]


def test_find_never_picks_among_several_prs(fake):
    adapter = make(fake)
    mine = {"id": 7, "source": {"repository": {"full_name": "ws/r"}}}
    fork = {"id": 8, "source": {"repository": {"full_name": "eve/r"}}}
    adapter._call = lambda *a, **k: {"values": [fork, mine]}
    assert adapter.find("feat/a") == 7
    adapter._call = lambda *a, **k: {"values": [mine, {**mine, "id": 9}]}
    with pytest.raises(host.HostError, match="several"):
        adapter.find("feat/a")


@pytest.mark.parametrize("user_fails", [False, True])
def test_our_own_trigger_comment_is_known_as_ours(fake, user_fails):
    fake.me = {"uuid": "{abc}", "nickname": "Iha", "type": "user"}
    adapter = make(fake, me="{abc}")
    adapter.post(7, "@coderabbitai review")
    if user_fails:
        fake.fail("GET", "/user", 403)
    snap = adapter.snapshot(7) if user_fails else make(fake).snapshot(7)
    assert snap["me"] == snap["comments"][0]["messages"][0]["author"] == "Iha"


def test_a_passing_failure_to_say_who_we_are_is_an_error(fake):
    fake.fail("GET", "/user", 429)
    with pytest.raises(host.HostError, match="429"):
        make(fake).snapshot(7)


@pytest.mark.parametrize("edited, done", [("2026-01-03T00", False), ("2026-01-01T12", True), (None, True)])
def test_old_marker_against_an_edited_post(fake, edited, done):
    stamp = "2026-01-02T00:00:00.000000+00:00"
    root = fake.add_comment("please fix")
    fake.add_comment("No. <!-- adversary -->", dict(fake.me), root, created_on=stamp, updated_on=stamp)
    if edited:
        fake.comment(root)["updated_on"] = edited + ":00:00.000000+00:00"
    assert bool(make(fake).snapshot(7)["comments"][0]["done"]) is done


def test_head_repo_and_draft(fake):
    adapter = make(fake)
    snap = adapter.snapshot(7)
    assert (snap["head_repo"], snap["blocked"]) == ("ws/r", [])
    fake.draft, fake.source_repo = True, {"full_name": "eve/r"}
    snap = adapter.snapshot(7)
    assert (snap["head_repo"], snap["blocked"]) == ("eve/r", ["the PR is a draft"])
    fake.source_repo, fake.state = None, "MERGED"
    snap = adapter.snapshot(7)
    assert (snap["head_repo"], snap["blocked"]) == ("", [])


def test_a_reply_to_our_standalone_answer_keeps_the_task_done(fake):
    tid = fake.add_task("add docs")
    adapter = make(fake)
    task = by_key(adapter.snapshot(7))[f"task:{tid}"]
    adapter.reply(7, task, "Added\n\n" + host.marker("answered", task["key"], task["fp"]))
    answer = fake.comments[-1]["id"]
    asked = fake.add_comment("and the changelog?", parent=answer)
    snap = by_key(adapter.snapshot(7))
    assert snap[task["key"]]["done"]["state"] == "answered"
    thread = snap[f"thread:{answer}"]
    assert (thread["body"], thread["done"], thread["resolved"]) == ("and the changelog?", None, False)
    assert fake.comment(asked)["content"]["raw"] == thread["messages"][-1]["body"]


def test_our_marker_inside_someone_elses_thread_answers_no_task(fake):
    tid = fake.add_task("add docs")
    adapter = make(fake)
    task = by_key(adapter.snapshot(7))[f"task:{tid}"]
    root = fake.add_comment("unrelated")
    fake.add_comment("Added\n\n" + host.marker("answered", task["key"], task["fp"]), dict(fake.me), root)
    assert by_key(adapter.snapshot(7))[task["key"]]["done"] is None


def test_find_never_takes_a_forks_pr_even_when_it_is_the_only_one(fake):
    fake.source_repo = {"full_name": "eve/r"}
    with pytest.raises(host.HostError, match="number or URL"):
        make(fake).find("feat/a")
    fake.source_repo = {"full_name": "WS/R"}
    assert make(fake).find("feat/a") == 7


def test_find_reads_every_page(fake):
    adapter = make(fake)
    fork = {"id": 8, "source": {"repository": {"full_name": "eve/r"}}}
    pages = [{"values": [fork], "next": "second"}, {"values": [{"id": 7, "source": {"repository": {"full_name": "ws/r"}}}]}]
    adapter._call = lambda *a, **k: pages.pop(0)
    assert adapter.find("feat/a") == 7


@pytest.mark.parametrize("add, kind", [("add_comment", "thread"), ("add_task", "task")])
def test_one_thread_or_task_is_read_as_the_snapshot_reads_it(fake, add, kind):
    cid = getattr(fake, add)("fix this")
    adapter = make(fake)
    item = by_key(adapter.snapshot(7))[f"{kind}:{cid}"]
    assert adapter.thread(7, item) == item
    adapter.resolve(7, item)
    assert adapter.thread(7, item)["resolved"] is True


@pytest.mark.parametrize("error", [KeyError, IndexError, TypeError, AttributeError])
@pytest.mark.parametrize("key", ["thread:1", "task:1", None], ids=["thread", "task", "snapshot"])
def test_an_answer_of_another_shape_is_a_host_error(fake, monkeypatch, key, error):
    adapter = make(fake)

    def odd(*args, **kwargs):
        raise error("x")
    monkeypatch.setattr(adapter, "_call", odd)
    with pytest.raises(host.HostError, match="shape"):
        if key:
            adapter.thread(7, {"key": key, "kind": key.split(":")[0], "url": ""})
        else:
            adapter.snapshot(7)


def merge_blockers(fake, *rows):
    """(conflict, blocked, gaps) of a PR whose Git check passes, unless `rows` brings its own."""
    own = any(r["type"] == "git_mergeability_check" for r in rows)
    fake.merge_checks[:] = [] if own else [merge_check("git_mergeability_check")]
    fake.merge_checks.extend(rows)
    snap = make(fake).snapshot(7)
    return snap["conflict"], snap["blocked"], snap["gaps"]


@pytest.mark.parametrize("status, conflict, gaps", [("PASSED", False, 0), ("FAILED", True, 0), ("UNKNOWN", None, 1),
                                                    ("PENDING", None, 1), ("SKIPPED", None, 1)])
def test_the_git_check_says_whether_there_are_conflicts(fake, status, conflict, gaps):
    got = merge_blockers(fake, merge_check("git_mergeability_check", status, status != "PASSED"))
    assert (got[0], got[1], len(got[2])) == (conflict, [], gaps)


def test_no_git_check_is_a_gap(fake):
    fake.merge_checks.clear()
    snap = make(fake).snapshot(7)
    assert snap["conflict"] is None and "merge conflicts" in snap["gaps"][0]


def standard(kind, status="FAILED", blocking=True, **more):
    return merge_check("standard_merge_check", status, blocking, check={"kind": kind}, **more)


@pytest.mark.parametrize("row, words", [
    (standard("minimum_approvals"), "minimum approvals"),
    (standard("require_all_comments_resolved", "UNKNOWN", False), "unknown: require all comments resolved"),
    (merge_check("custom_pre_merge_check", "FAILED", True, check={"name": "licence\nscan"}), "licence scan"),
    (merge_check("custom_on_merge_check", "PENDING", True, check={"name": "deploy"}), "pending: deploy"),
    (merge_check("merge_queue_check", "FAILED", True, queued=False, merge_queue={"name": "q", "state": "DRAINING"}),
     "merge queue q"),
    (merge_check("merge_queue_check", "FAILED", True, queued=True, merge_queue={"name": "q", "state": "ACTIVE"}),
     "queued"),
    (merge_check("pullrequest_state_check", "FAILED", True, state="UNKNOWN"), "current state"),
    (merge_check("something_new_check", "FAILED", True), "something new check"),
])
def test_each_check_that_blocks_the_merge_is_named(fake, row, words):
    conflict, blocked, gaps = merge_blockers(fake, row)
    assert conflict is False and gaps == [] and len(blocked) == 1 and words in blocked[0]


@pytest.mark.parametrize("row", [
    standard("minimum_approvals", "FAILED", False),
    standard("minimum_approvals", "PENDING", False, required=False),
    merge_check("current_user_permission_check", "FAILED", True),
    # these run or are decided only as part of the merge: nothing before it can clear them
    merge_check("custom_on_merge_check", "PENDING", False, check={"name": "deploy"}),
    merge_check("custom_on_merge_check", "UNKNOWN", False, check={"name": "deploy"}),
    merge_check("merge_queue_check", "PENDING", False, queued=False, merge_queue={"name": "q", "state": "ACTIVE"}),
])
def test_what_does_not_stop_the_user_from_merging_is_not_a_blocker(fake, row):
    assert merge_blockers(fake, row) == (False, [], [])


def test_what_is_already_a_blocker_is_not_said_again(fake):
    fake.draft = True
    fake.set_status("ci", "FAILED")
    fake.participants.append({"user": user("ann"), "state": "changes_requested"})
    conflict, blocked, gaps = merge_blockers(
        fake, merge_check("pullrequest_state_check", "FAILED", True, state="DRAFT"),
        standard("require_passing_builds_to_merge"), standard("require_no_changes_requested"))
    assert blocked == ["the PR is a draft"] and gaps == []


@pytest.mark.parametrize("kind", ["require_passing_builds_to_merge", "require_tasks_to_be_completed",
                                  "require_no_changes_requested"])
def test_a_restriction_nothing_else_shows_is_said(fake, kind):
    assert len(merge_blockers(fake, standard(kind))[1]) == 1


@pytest.mark.parametrize("kind", ["require_tasks_to_be_completed", "resolved_tasks"])
def test_an_open_task_never_hides_the_check_that_needs_it_done(fake, kind):
    """Our list may have the task as answered while Bitbucket still waits for it."""
    fake.add_task("add docs")
    assert len(merge_blockers(fake, standard(kind))[1]) == 1


@pytest.mark.parametrize("status", [429, 500, 403])
def test_merge_checks_that_cannot_be_read_hold_ready(fake, status):
    fake.fail("GET", "/mergeability/checks", status, "slow down SECRET")
    snap = make(fake).snapshot(7)
    assert snap["conflict"] is None and snap["gaps"] == [f"the merge checks could not be read ({status})"]


def test_an_odd_merge_check_is_a_gap(fake):
    fake.merge_checks[:] = [{"status": "PASSED"}]
    assert make(fake).snapshot(7)["gaps"] == ["the merge checks could not be read"]


def test_a_merged_pr_is_not_asked_for_merge_checks(fake):
    fake.state = "MERGED"
    snap = make(fake).snapshot(7)
    assert (snap["conflict"], snap["gaps"]) == (None, [])
    assert not any("mergeability" in r[1] for r in fake.requests)


@pytest.mark.parametrize("act", [
    lambda a: a.find("feat"), lambda a: a.seen_ai(), lambda a: a.post(9, "hi"),
    lambda a: a.reply(9, {"kind": "thread", "key": "thread:1", "url": "u"}, "hi")],
    ids=["find", "seen_ai", "post", "reply"])
def test_every_adapter_method_reports_a_list_for_an_object(fake, monkeypatch, act):
    adapter = make(fake)
    monkeypatch.setattr(adapter, "_call", lambda *_, **__: [])
    with pytest.raises(host.HostError, match="shape"):
        act(adapter)


@pytest.mark.parametrize("error, unsure", [
    (TimeoutError(), True), (ConnectionResetError(), True), (urllib.error.HTTPError("u", 502, "", {}, None), True),
    (urllib.error.URLError(ConnectionResetError()), True), (urllib.error.URLError(TimeoutError()), True),
    (urllib.error.URLError(ConnectionRefusedError()), False), (urllib.error.URLError(socket.gaierror()), False),
    (urllib.error.URLError(ssl.SSLCertVerificationError()), False), (urllib.error.HTTPError("u", 403, "", {}, None), False)],
    ids=["timeout", "reset", "502", "reset while sending", "timeout while sending", "not connected", "no such host",
         "certificate", "403"])
def test_a_failed_post_says_whether_it_may_have_arrived(fake, monkeypatch, error, unsure):
    adapter = make(fake)

    def fail(*_, **__):
        raise error
    monkeypatch.setattr(adapter, "_open", fail)
    with pytest.raises(host.HostError) as e:
        adapter.post(7, "hi")
    assert isinstance(e.value, host.Unsure) is unsure


def test_an_odd_answer_to_a_post_may_have_arrived(fake, monkeypatch):
    adapter = make(fake)
    monkeypatch.setattr(adapter, "_call", lambda *_, **__: [])
    with pytest.raises(host.Unsure):
        adapter.post(7, "hi")


@pytest.mark.parametrize("status, gap", [(403, True), (404, True), (429, False), (500, False), (503, False)])
def test_a_head_that_cannot_be_read_just_now_is_not_another_head(fake, status, gap):
    """With the short id as head, the next reading would look like a new commit, and reviewers would be asked again."""
    adapter = make(fake)
    fake.fail("GET", "/commit/" + "a" * 12, status)
    if gap:
        assert "the head commit could not be read" in adapter.snapshot(7)["gaps"]
    else:
        with pytest.raises(host.HostError):
            adapter.snapshot(7)
    assert adapter.snapshot(7)["head"] == "a" * 40
