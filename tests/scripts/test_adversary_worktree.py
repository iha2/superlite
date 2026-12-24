"""adversary worktree: a second checkout of the PR's branch, with the CLI, the fake host and the repo of the CLI tests."""
import subprocess

import pytest
from test_adversary_cli import commit, fake, git, listed, repo, run, stand_in_ssh  # noqa: F401
from git_offline import offline  # noqa: F401  (applies itself)


@pytest.fixture
def tree(repo):  # noqa: F811
    return repo / ".claude" / "worktrees" / "adversary-pr-9"


def test_it_leaves_a_dirty_checkout_of_the_pr_branch_alone_and_can_push(run, repo, fake, tree, monkeypatch):  # noqa: F811
    (repo / "one").write_text("the user's own work")
    before = git("rev-parse", "HEAD", cwd=repo)
    code, out = run("worktree")
    assert code == 0 and f"worktree: {tree.resolve()}" in out
    monkeypatch.chdir(tree)
    tip = commit(tree, "fix")
    assert run("push", "--consent")[0] == 0 and fake.head() == tip
    assert git("rev-parse", "HEAD", cwd=repo) == before and (repo / "one").read_text() == "the user's own work"
    assert listed(repo).header["consent"] is True


@pytest.mark.parametrize("branch", ["x;touch pwned", "x$(touch pwned)", "x`touch pwned`", "x'y"])
def test_a_branch_name_is_never_run(run, repo, fake, tree, monkeypatch, branch):  # noqa: F811
    branch = branch.replace(" ", "${IFS}")
    git("update-ref", f"refs/heads/{branch}", "refs/heads/feat", cwd=fake.bare)
    real = fake.snapshot
    monkeypatch.setattr(fake, "snapshot", lambda n: {**real(n), "branch": branch})
    assert run("worktree")[0] == 0 and git("rev-parse", "HEAD", cwd=tree) == fake.head()
    assert git("config", "branch.adversary-pr-9.merge", cwd=repo) == f"refs/heads/{branch}"
    assert not list(repo.rglob("pwned*"))


def test_a_new_session_gets_the_same_worktree_back(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    tip = commit(tree, "not pushed yet")
    code, out = run("worktree")
    assert code == 0 and "already" in out and git("rev-parse", "HEAD", cwd=tree) == tip


def test_a_branch_whose_worktree_is_gone_is_used_again(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    tip = commit(tree, "not pushed yet")
    git("worktree", "remove", str(tree), cwd=repo)
    assert run("worktree")[0] == 0 and git("rev-parse", "HEAD", cwd=tree) == tip


def test_a_branch_of_that_name_for_something_else_is_left_alone(run, repo, fake, tree):  # noqa: F811
    git("branch", "adversary-pr-9", "main", cwd=repo)
    code, out = run("worktree")
    assert code == 2 and "adversary-pr-9" in out and not tree.exists()


def test_it_works_in_a_single_branch_clone(run, repo, fake, monkeypatch):  # noqa: F811
    clone = repo.parent / "clone"
    git("clone", "-q", "-c", f"core.sshCommand={stand_in_ssh(repo.parent)}", "-c", "ssh.variant=simple",
        "-c", "user.name=t", "-c", "user.email=t@example.invalid",
        "--single-branch", "-b", "main", "git@github.com:o/r.git", str(clone), cwd=repo.parent)
    monkeypatch.chdir(clone)
    assert run("worktree")[0] == 0
    there = clone / ".claude" / "worktrees" / "adversary-pr-9"
    monkeypatch.chdir(there)
    git("pull", "-q", "--no-rebase", cwd=there)
    tip = commit(there, "fix")
    assert run("push", "--consent")[0] == 0 and fake.head() == tip


def test_a_fork_without_a_remote_says_how_to_add_one(run, repo, fake, tree, monkeypatch):  # noqa: F811
    real = fake.snapshot
    monkeypatch.setattr(fake, "snapshot", lambda n: {**real(n), "head_repo": "ann/r"})
    code, out = run("worktree")
    assert code == 2 and "git remote add upstream https://github.com/ann/r.git" in out and not tree.exists()


def test_remove_takes_the_worktree_and_its_branch(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    assert run("worktree", "--remove")[0] == 0 and not tree.exists()
    assert subprocess.run(["git", "show-ref", "-q", "refs/heads/adversary-pr-9"], cwd=repo).returncode == 1
    assert run("worktree", "--remove")[0] == 0  # nothing left to do


@pytest.mark.parametrize("left", ["commit", "change", "file"])
def test_remove_refuses_to_lose_work(run, repo, fake, tree, left):  # noqa: F811
    run("worktree")
    if left == "commit":
        commit(tree, "fix")
    else:
        (tree / ("one" if left == "change" else "new")).write_text("mine")
    assert run("worktree", "--remove")[0] == 2 and tree.exists()


def test_remove_from_inside_is_refused(run, repo, fake, tree, monkeypatch):  # noqa: F811
    run("worktree")
    monkeypatch.chdir(tree)
    code, out = run("worktree", "--remove")
    assert code == 2 and "leave" in out and tree.exists()
