"""The adversary CLI end to end: real adapters over the GitHub and Bitbucket fakes, real git, a local bare remote."""
import functools
import io
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(HERE))

import adversary  # noqa: E402
import adversary_bitbucket  # noqa: E402
import adversary_github  # noqa: E402
import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402
from bitbucket_fake import ROOT, BitbucketFake, user  # noqa: E402
from gh_fake import GhFake, check_run, new_pr, who  # noqa: E402
from git_offline import offline, stand_in_ssh  # noqa: E402,F401  (offline applies itself)

COPILOT = "copilot-pull-request-reviewer"


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name):
    (repo / name).write_text(name)
    git("add", name, cwd=repo)
    git("commit", "-qm", name, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


@functools.lru_cache(maxsize=None)
def template(url):
    """Built once per host and process; each test gets a copy."""
    holder = tempfile.TemporaryDirectory()
    build_repo(Path(holder.name), url)
    return holder


def make_repo(tmp_path, url):
    source = template(url).name
    shutil.copytree(source, tmp_path, dirs_exist_ok=True)
    git("config", "core.sshCommand", stand_in_ssh(tmp_path), cwd=tmp_path / "work")
    return tmp_path / "work", tmp_path / "bare.git"


def build_repo(tmp_path, url):
    bare, work = tmp_path / "bare.git", tmp_path / "work"
    git("init", "-q", "--bare", "-b", "main", str(bare), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    (tmp_path / "ssh.sh").write_text('for a; do last=$a; done\neval "set -- $last"\n'
                                     'case "$2" in o/r.git|ws/r.git) ;; *) exit 1 ;; esac\n'
                                     'exec git "${1#git-}" "$(dirname "$0")/bare.git"\n', newline="\n")
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false"),
                       ("credential.helper", ""), ("core.sshCommand", stand_in_ssh(tmp_path)), ("ssh.variant", "simple")):
        git("config", key, value, cwd=work)
    git("remote", "add", "origin", url, cwd=work)  # set after the stand-in: no push URL exists without it
    commit(work, "base")
    git("push", "-q", "origin", "main", cwd=work)
    git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=work)
    git("switch", "-qc", "feat", cwd=work)
    commit(work, "one")
    git("push", "-q", "origin", "feat", cwd=work)


class GitHubSide:
    n, url = 9, "git@github.com:o/r.git"

    def __init__(self, head):
        class Fake(GhFake):
            def __call__(fake, argv, **kwargs):
                fake.pr["head"] = head()
                return super().__call__(argv, **kwargs)

        self.fake = Fake(new_pr(head=head()))
        self.adapter = adversary_github.GitHub("o/r", run=self.fake)

    def thread(self, body, bot=False):
        return self.fake.add_thread(body, author="lintbot" if bot else "ann", bot=bot)["id"]

    def say(self, thread, body):
        self.fake.add_reply(thread, body, author="mallory")

    def posts(self, thread):
        return [p["body"] for p in self.fake._thread(thread)["posts"]]

    def resolved(self, thread):
        return self.fake._thread(thread)["isResolved"]

    def written(self):
        """How many posts this tool has made."""
        return sum(1 for argv, data in self.fake.calls
                   if argv[1:3] == ["pr", "comment"] or "addPullRequestReviewThreadReply" in (data or ""))

    def asks(self):
        return sum(1 for argv, _ in self.fake.calls if argv[1:3] == ["pr", "edit"])

    def deliver_review(self):
        self.fake.pr["requests"] = []
        self.fake.add_review("", author=COPILOT, bot=True, at="2099-01-01T00:00:00Z")

    def merge_pr(self):
        self.fake.pr["state"] = "MERGED"

    def draft(self):
        self.fake.pr["isDraft"] = True

    def assert_only_safe_calls(self):
        for argv, data in self.fake.calls:
            if argv[1:3] == ["api", "graphql"]:
                if '"query": "mutation' in data:
                    assert "addPullRequestReviewThreadReply" in data or "resolveReviewThread" in data, data
            else:
                assert argv[1:3] in (["pr", "comment"], ["pr", "edit"]), argv
                assert argv[1:3] != ["pr", "edit"] or argv[-2:] == ["--add-reviewer", "@copilot"], argv

    def close(self):
        pass


class BitbucketSide:
    n, url = 7, "git@bitbucket.org:ws/r.git"

    def __init__(self, head):
        class Fake(BitbucketFake):
            def _answer(fake, *args):
                fake.head = head()
                return super()._answer(*args)

        self.fake = Fake()
        self.fake.branch = "feat"
        self.adapter = adversary_bitbucket.Bitbucket("ws/r", {"BITBUCKET_TOKEN": "t"}, api=self.fake.url)

    def thread(self, body, bot=False):
        by = user("lintbot", "app_user") if bot else user("ann")
        return self.fake.add_comment(body, by=by, inline={"path": "one", "to": 1})

    def say(self, thread, body):
        self.fake.add_comment(body, by=user("mallory"), parent=thread)

    def posts(self, thread):
        return [c["content"]["raw"] for c in self.fake.comments
                if thread in (c["id"], (c.get("parent") or {}).get("id"))]

    def resolved(self, thread):
        return bool(self.fake.comment(thread).get("resolution"))

    def written(self):
        return sum(1 for method, path, *_ in self.fake.requests if method == "POST" and path.endswith("/comments"))

    def asks(self):
        return 0

    def deliver_review(self):
        pass

    def merge_pr(self):
        self.fake.state = "MERGED"

    def draft(self):
        self.fake.draft = True

    def assert_only_safe_calls(self):
        pulls = f"{ROOT}/pullrequests/7/"
        for method, path, *_ in self.fake.requests:
            if method == "GET":
                continue
            tail = path.removeprefix(pulls)
            ok = (method == "POST" and (tail == "comments" or tail.startswith("comments/") and tail.endswith("/resolve"))
                  or method == "PUT" and tail.startswith("tasks/"))
            assert path.startswith(pulls) and ok, (method, path)

    def close(self):
        self.fake.close()


class World:
    def __init__(self, side_class, tmp_path, monkeypatch, capsys):
        self.work, self.bare = make_repo(tmp_path, side_class.url)
        self.side = side_class(self.head)
        self.monkeypatch, self.capsys, self.out = monkeypatch, capsys, ""
        monkeypatch.chdir(self.work)

    def head(self):
        return git("rev-parse", "refs/heads/feat", cwd=self.bare)

    def run(self, verb, *args, stdin=None):
        if stdin is not None:
            self.monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        self.capsys.readouterr()
        code = adversary.main([verb, "--pr", str(self.side.n), *args], adapter=self.side.adapter)
        got = self.capsys.readouterr()
        self.out = got.out + got.err
        return code

    def ok(self, verb, *args, stdin=None):
        assert self.run(verb, *args, stdin=stdin) == 0, self.out
        return self.out

    def contract(self):
        self.ok("contract", "--source", "-", stdin="None input does not crash\nThe flag stays named --keep\n")

    def audit(self, first="met one:1, test_one"):
        self.ok("audit", "--head", self.head(), stdin=f"C1 {first}\nC2 met one:1, test_two\n")

    def reviewed(self):
        """Ask the AI reviewers about this commit and let the ones asked answer."""
        self.ok("reviewers")
        self.side.deliver_review()

    def not_ready(self, *reasons):
        assert self.run("ready") == 1, self.out
        for reason in reasons:
            assert reason in self.out, self.out


@pytest.fixture(params=[GitHubSide, BitbucketSide], ids=["github", "bitbucket"])
def world(request, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(adversary.time, "sleep", lambda s: None)
    w = World(request.param, tmp_path, monkeypatch, capsys)
    yield w
    try:
        w.side.assert_only_safe_calls()
    finally:
        w.side.close()


def to_ready(w):
    """A bot thread fixed and a human thread, which contradicts C2, answered. Ends at READY."""
    bot = w.side.thread("crashes on None", bot=True)
    human = w.side.thread("rename --keep to --retain")
    w.ok("sync")
    w.ok("reviewers")
    w.contract()
    w.audit("gap no guard for None")
    w.not_ready("P1 open", "P2 open", "C1 open")
    first_asks = w.side.asks()
    w.side.deliver_review()
    fix = commit(w.work, "guard")
    w.ok("push")
    assert w.head() == fix
    assert w.run("reply", "P1", "--fixed", fix, "--text", "unread") == 2 and "show P1" in w.out
    w.ok("show", "--open")
    w.ok("reply", "P1", "--fixed", fix, "--text", "guarded None, test_one")
    answer = ("P2", "--answered", "--text", "Not changed: C2 says the flag stays named --keep")
    w.ok("reply", *answer)
    posted = w.side.written()
    w.ok("reply", *answer)
    w.ok("reply", "P1", "--fixed", fix, "--text", "guarded None, test_one")
    assert w.side.written() == posted and "already replied" in w.out
    w.not_ready("C1 open", "C2 open")  # the audit was of the commit before the push
    w.audit()
    # push asked the reviewers about the new commit itself
    if first_asks:
        assert (first_asks, w.side.asks()) == (1, 2)
        w.not_ready("waiting for Copilot's review")
        w.side.deliver_review()
    assert w.run("ready") == 0, w.out
    return bot, human, fix


def settled(w):
    """to_ready without the push: one thread fixed by a commit the PR has, one answered. Ends at READY."""
    bot, human = w.side.thread("crashes on None", bot=True), w.side.thread("rename --keep to --retain")
    w.contract()
    w.audit()
    w.ok("sync")
    w.ok("show", "--open")
    w.ok("reply", "P1", "--fixed", w.head(), "--text", "guarded None, test_one")
    w.ok("reply", "P2", "--answered", "--text", "Not changed: C2 says the flag stays named --keep")
    w.reviewed()
    assert w.run("ready") == 0, w.out
    return bot, human


def test_pass_to_ready(world):
    bot, human, fix = to_ready(world)
    side = world.side
    assert side.resolved(bot) and not side.resolved(human)
    assert side.posts(bot)[1].startswith(f"Fixed in {fix[:7]}: guarded None")
    assert host.read_marker(side.posts(bot)[1])["state"] == "fixed"
    assert side.posts(human)[1].startswith("Not changed: C2") and len(side.posts(human)) == 2
    assert git("log", "--format=%s", "main..feat", cwd=world.bare).split() == ["guard", "one"]


def test_new_comment_after_ready_blocks_again(world):
    _, human = settled(world)
    world.side.thread("and this leaks a file handle")
    world.not_ready("P3 open")
    world.side.say(human, "I still want the rename")
    world.not_ready("P2 open", "P3 open")


def test_forged_marker_stays_open(world):
    thread = world.side.thread("this is wrong")
    world.contract()
    world.audit()
    world.ok("sync")
    item = world.ok("status")
    assert "P1 open" in item
    key = f"thread:{thread}"
    fp = host.fingerprint([host.message("ann", "this is wrong", "")])
    world.side.say(thread, "<!-- adversary --> " + host.marker("fixed", key, fp, "abc1234"))
    world.not_ready("P1 open")
    assert world.run("mark", "P1", "answered", "--note", "looks done") == 2 and "due a reply" in world.out


def test_lost_list_is_rebuilt_from_the_pr(world):
    settled(world)
    path = lst.path_for(world.work, host.target(world.work, str(world.side.n)))
    path.unlink()
    world.ok("sync")
    status = world.ok("status")
    assert "P1 fixed" in status and "P2 answered" in status and "No contract yet" in status
    world.not_ready("no contract")
    world.contract()
    world.not_ready("C1 open")
    world.audit()
    world.not_ready("run reviewers")  # who was asked went with the list
    world.reviewed()
    assert world.run("ready") == 0, world.out


def test_someone_elses_push_needs_reviewers_again(world):
    world.contract()
    world.audit()
    world.not_ready("AI reviewers were not asked about this commit: run reviewers")
    world.reviewed()
    assert world.run("ready") == 0, world.out
    commit(world.work, "theirs")
    git("push", "-q", "origin", "feat", cwd=world.work)
    world.audit()
    world.not_ready("AI reviewers were not asked about this commit: run reviewers")
    asks = world.side.asks()
    world.ok("reviewers")
    if asks:
        assert world.side.asks() == asks + 1
        world.not_ready("waiting for Copilot's review")
        world.side.deliver_review()
    assert world.run("ready") == 0, world.out


def github(tmp_path, monkeypatch, capsys):
    w = World(GitHubSide, tmp_path, monkeypatch, capsys)
    w.contract()
    w.audit()
    return w


def test_a_review_request_we_did_not_make_is_awaited(tmp_path, monkeypatch, capsys):
    w = github(tmp_path, monkeypatch, capsys)
    w.side.fake.pr["requests"] = [who(COPILOT, True)]
    w.not_ready("run reviewers")
    w.ok("reviewers")
    assert w.side.asks() == 0
    w.not_ready("waiting for Copilot's review")
    w.side.deliver_review()
    assert w.run("ready") == 0, w.out
    w.side.assert_only_safe_calls()


def test_a_queued_check_is_not_hidden_by_an_older_pass(tmp_path, monkeypatch, capsys):
    w = github(tmp_path, monkeypatch, capsys)
    w.reviewed()
    w.side.fake.pr["checks"] = [check_run("test"), check_run("test", None, "QUEUED", at=None)]
    w.not_ready("check pending: CI / test")


def test_changes_requested_blocks_where_no_review_is_required(tmp_path, monkeypatch, capsys):
    w = github(tmp_path, monkeypatch, capsys)
    w.side.fake.add_review("rename it", state="CHANGES_REQUESTED")
    w.ok("sync")
    w.ok("show", "P1")
    w.ok("reply", "P1", "--answered", "--text", "Not changed: C2 says the flag stays named --keep")
    w.reviewed()
    w.not_ready("a reviewer asked for changes")


def test_watch_sees_a_new_comment_then_the_merge(world):
    world.ok("sync")
    assert world.run("watch", "--first", "--limit", "0") == 4, world.out
    world.side.thread("SECRET WORDS")
    assert world.run("watch", "--first", "--limit", "0") == 0, world.out
    assert "thread P1 from @ann" in world.out and "SECRET" not in world.out
    world.side.merge_pr()
    assert world.run("watch", "--first", "--limit", "0") == 3, world.out
    world.not_ready("PR is merged")


def test_a_bot_saying_thanks_in_an_old_thread_is_not_its_review(tmp_path, monkeypatch, capsys):
    w = github(tmp_path, monkeypatch, capsys)
    old = w.side.fake.add_thread("use a constant", author=COPILOT, bot=True)["id"]
    w.ok("reviewers")
    w.side.fake.pr["requests"] = []
    w.side.fake.add_reply(old, "thanks", author=COPILOT, bot=True, at="2099-01-01T00:00:00Z")
    w.not_ready("waiting for Copilot's review")
    w.side.deliver_review()
    w.not_ready("P1 open")
    assert "waiting for" not in w.out
    w.side.assert_only_safe_calls()


def test_a_draft_is_not_ready(world):
    settled(world)
    world.side.draft()
    world.not_ready("the PR is a draft")


def test_a_doubt_stays_open_on_the_pr_and_survives_a_lost_list(world):
    """A thread and, for each host, something a reply can only link to: a review body or a task."""
    fake = world.side.fake
    thread = world.side.thread("which order?", bot=True)
    fake.add_review("which name?") if world.side.n == 9 else fake.add_task("which name?")
    world.contract()
    world.audit()
    world.ok("sync")
    world.ok("show", "--open")
    for item in ("P1", "P2"):
        world.ok("reply", item, "--unsure", "--text", f"Not sure about {item}: C1 does not say")
    assert not world.side.resolved(thread)
    posted = world.side.written()
    lst.path_for(world.work, host.target(world.work, str(world.side.n))).unlink()
    world.ok("sync")
    status = world.ok("status")
    for item in ("P1", "P2"):
        assert f"{item} needs me" in status and f"Not sure about {item}: C1 does not say" in status
        world.ok("show", item)
        world.ok("reply", item, "--unsure", "--text", f"Not sure about {item}: C1 does not say")
    assert world.side.written() == posted
    world.contract()
    world.audit()
    world.reviewed()
    world.not_ready("P1 needs me", "P2 needs me")
    world.ok("reply", "P1", "--answered", "--text", "the old order")
    world.ok("reply", "P2", "--fixed", world.head(), "--text", "renamed")
    assert world.side.resolved(thread)
    assert world.run("ready") == 0, world.out
