import base64
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_bitbucket as bb  # noqa: E402
import adversary_host as host  # noqa: E402
from bitbucket_fake import BitbucketFake, user  # noqa: E402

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
    assert sum("review" in x.lower() for x in adapter.limits) == 1 and len(adapter.limits) == 3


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
