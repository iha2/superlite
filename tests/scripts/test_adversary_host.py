import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import adversary_host as h  # noqa: E402


def msg(body="please fix", author="rev", at="2026-01-01T00:00:00Z", me=False, bot=False):
    return h.message(author, body, at, bot=bot, me=me)


def ours(fp, state="fixed", key="C1", at="2026-01-02T00:00:00Z"):
    return msg("Fixed in abc1234. " + h.marker(state, key, fp, "abc1234"), "me", at, me=True)


def test_marker_round_trip():
    body = "done " + h.marker("fixed", "t:1", "0123456789ab", "abc1234")
    assert h.read_marker(body) == {"state": "fixed", "sha": "abc1234", "for": "t:1", "fp": "0123456789ab"}
    assert h.read_marker("plain") is None
    assert h.read_marker(None) is None


def test_marker_from_someone_else_is_ignored():
    forged = msg("LGTM " + h.marker("fixed", "C1", "0" * 12), "mallory")
    assert forged["mark"] is None
    c = h.comment("t:1", "thread", [msg(), forged])
    assert c["done"] is None and len(c["messages"]) == 2
    assert h.fingerprint([msg(), forged]) != h.fingerprint([msg()])


def test_fingerprint_ignores_our_replies_and_changes_on_edit():
    first = msg("caf\u00e9 \U0001F600")
    fp = h.fingerprint([first])
    assert len(fp) == 12
    assert h.fingerprint([first, ours(fp)]) == fp
    assert h.fingerprint([msg("edited")]) != fp
    assert h.fingerprint([first, msg("more")]) != fp
    assert len(h.fingerprint([msg("lone \ud800")])) == 12


def test_done_only_when_marker_fp_matches():
    first = msg()
    fp = h.fingerprint([first])
    assert h.comment("t:1", "thread", [first, ours(fp)])["done"]["state"] == "fixed"
    assert h.comment("t:1", "thread", [msg("edited"), ours(fp)])["done"] is None
    assert h.comment("t:1", "thread", [first, ours(fp), msg("again")])["done"] is None
    assert h.comment("t:1", "thread", [ours(fp)]) is None


def test_attach_replies_by_key_and_fp():
    c = h.comment("c:1", "comment", [msg()])
    stale = h.comment("c:2", "comment", [msg("other")])
    h.attach_replies([c, stale], [ours(c["fp"], key="c:1"), ours("0" * 12, key="c:2")])
    assert c["done"]["for"] == "c:1" and stale["done"] is None


def test_old_plugin_marker_reads_fixed_and_answered():
    fixed = h.read_marker("Fixed in abc1234. <!-- adversary -->")
    assert fixed == {"state": "fixed", "sha": "abc1234", "for": "", "fp": ""}
    answered = h.read_marker("No change needed. <!-- adversary -->")
    assert (answered["state"], answered["sha"]) == ("answered", "")
    old = msg("No. <!-- adversary -->", "me", "2026-01-02T00:00:00Z", me=True)
    assert h.comment("t:1", "thread", [msg(), old])["done"]["state"] == "answered"


def test_a_bare_old_marker_on_the_pr_answers_nothing_outside_its_thread():
    old = msg("No. <!-- adversary -->", "me", "2026-01-02T00:00:00Z", me=True)
    earlier = [h.comment("comment:1", "comment", [msg()]), h.comment("review:2", "review", [msg("body")])]
    h.attach_replies(earlier, [old])
    assert [c["done"] for c in earlier] == [None, None]


def repo(tmp_path, origin="", branch="", remote="", remotes=()):
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)

    git("init", "-q", "-b", branch or "main")
    if origin:
        git("remote", "add", "origin", origin)
    for name, url in remotes:
        git("remote", "add", name, url)
    if remote:
        git("config", f"branch.{branch or 'main'}.remote", remote)
    return tmp_path


def gh(server="github.com", pr=None, repo_="o/r", kind="github"):
    return {"kind": kind, "server": server, "repo": repo_, "pr": pr}


BB = gh("bitbucket.org", repo_="ws/r", kind="bitbucket")


@pytest.mark.parametrize("url, want", [
    ("https://github.com/o/r/pull/9", gh(pr=9)),
    ("https://github.com/o/r/pull/9/files?w=1#x", gh(pr=9)),
    ("https://ghes.corp.example/o/r/pull/4", gh("ghes.corp.example", 4)),
    ("https://bitbucket.org/ws/r/pull-requests/7/the-title", {**BB, "pr": 7}),
])
def test_target_urls(tmp_path, url, want):
    assert h.target(tmp_path, url) == want  # not even a git repo: the URL decides alone


@pytest.mark.parametrize("url, want", [
    ("https://github.com/o/r.git", gh()),
    ("https://user:tok@github.com/o/r", gh()),
    ("git@github.com:o/r.git", gh()),
    ("ssh://git@github.com:22/o/r.git", gh()),
    ("ssh://git@altssh.bitbucket.org:443/ws/r.git", BB),
    ("git@bitbucket.org:ws/r.git", BB),
    ("git@git.corp.example:o/r.git", gh("git.corp.example")),
])
def test_target_urls_and_remotes(tmp_path, url, want):
    assert h.target(repo(tmp_path, url), "") == want


def test_target_prefers_the_branch_remote(tmp_path):
    r = repo(tmp_path, "git@github.com:o/r.git", "feat/a.b", "up", [("up", "git@bitbucket.org:ws/r.git")])
    assert h.target(r, "#9") == {**BB, "pr": 9}


def test_target_branch_remote_that_is_a_url(tmp_path):
    r = repo(tmp_path, "git@github.com:o/r.git", remote="https://bitbucket.org/ws/r.git")
    assert h.target(r, "9") == {**BB, "pr": 9}


def test_target_local_tracking_branch_uses_origin(tmp_path):
    assert h.target(repo(tmp_path, "git@github.com:o/r.git", remote="."), "") == gh()


@pytest.mark.parametrize("url", [
    "https://bb.corp.example/projects/X/repos/Y/pull-requests/3",
    "https://bb.corp.example/users/me/repos/Y/pull-requests/3",
])
def test_data_center_is_refused(tmp_path, url):
    with pytest.raises(h.HostError, match="Data Center"):
        h.target(tmp_path, url)


def test_data_center_remote_is_refused(tmp_path):
    with pytest.raises(h.HostError, match="Data Center"):
        h.target(repo(tmp_path, "https://bb.corp.example/scm/x/y.git"), "")


@pytest.mark.parametrize("pr", ["abc", "9a", "-1", "##9", "https://github.com/o/r/issues/9",
                                "https://u:tok@github.com/o/r", "https://[bad/o/r/pull/1"])
def test_bad_pr_is_a_host_error_without_secrets(tmp_path, pr):
    with pytest.raises(h.HostError) as e:
        h.target(repo(tmp_path, "git@github.com:o/r.git"), pr)
    assert "tok" not in str(e.value)


@pytest.mark.parametrize("origin", ["", "/srv/git/r.git", "https://u:tok@github.com/only-one"])
def test_unusable_remote_is_a_host_error_without_secrets(tmp_path, origin):
    with pytest.raises(h.HostError) as e:
        h.target(repo(tmp_path, origin), "")
    assert "tok" not in str(e.value)


@pytest.mark.parametrize("edited, open_", [("2026-01-03T00:00:00Z", True), ("2026-01-01T12:00:00Z", False), ("", False)])
def test_a_bare_old_marker_does_not_cover_a_later_edit(edited, open_):
    old = msg("No. <!-- adversary -->", "me", "2026-01-02T00:00:00Z", me=True)
    post = h.message("rev", "please fix", "2026-01-01T00:00:00Z", edited=edited)
    thread = h.comment("t:1", "thread", [post, old])
    assert (thread["done"] is None) == open_


def test_a_new_marker_keeps_the_fingerprint_rule_after_an_edit_time():
    post = h.message("rev", "please fix", "2026-01-01T00:00:00Z", edited="2026-01-03T00:00:00Z")
    fp = h.fingerprint([post])
    assert h.comment("t:1", "thread", [post, ours(fp)])["done"]["fp"] == fp
