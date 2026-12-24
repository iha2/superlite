"""adversary worktree: a second checkout of the PR's branch, with the CLI, the fake host and the repo of the CLI tests."""
import shutil
import subprocess

import pytest
from test_adversary_cli import commit, fake, git, listed, repo, run, stand_in_ssh  # noqa: F401
from git_offline import offline  # noqa: F401  (applies itself)
import adversary_worktree  # noqa: E402  (test_adversary_cli sets the path)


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


def merged_elsewhere(fake, monkeypatch):  # noqa: F811
    """The PR got a commit this clone never saw, was merged, and its branch was deleted."""
    old, blob = fake.head(), git("rev-parse", "refs/heads/feat^{tree}", cwd=fake.bare)
    new = git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit-tree", blob, "-p", old,
              "-m", "elsewhere", cwd=fake.bare)
    snap = {**fake.snapshot(9), "head": new, "state": "merged"}
    git("update-ref", "-d", "refs/heads/feat", cwd=fake.bare)
    monkeypatch.setattr(fake, "snapshot", lambda n: snap)
    return new


def test_remove_after_a_merge_that_deleted_the_branch(run, repo, fake, tree, monkeypatch):  # noqa: F811
    run("worktree")
    git("update-ref", "refs/pull/9/head", merged_elsewhere(fake, monkeypatch), cwd=fake.bare)
    code, out = run("worktree", "--remove")
    assert code == 0 and not tree.exists(), out


def test_remove_says_when_the_last_commit_of_the_pr_cannot_be_read(run, repo, fake, tree, monkeypatch):  # noqa: F811
    run("worktree")
    merged_elsewhere(fake, monkeypatch)
    code, out = run("worktree", "--remove")
    assert code == 2 and "last commit cannot be read" in out and tree.exists()


def test_a_worktree_folder_deleted_by_hand_is_made_again(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    tip = commit(tree, "not pushed yet")
    shutil.rmtree(tree)
    assert run("worktree")[0] == 0 and git("rev-parse", "HEAD", cwd=tree) == tip


def test_remove_after_the_folder_was_deleted_by_hand(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    shutil.rmtree(tree)
    assert run("worktree", "--remove")[0] == 0
    assert str(tree) not in git("worktree", "list", cwd=repo) and not git("branch", "--list", "adversary-pr-9", cwd=repo)


def test_the_users_checkout_does_not_show_the_worktree(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    assert tree.exists() and ".claude" not in git("status", "--porcelain", cwd=repo)


@pytest.mark.parametrize("with_tree", [False, True], ids=["branch", "branch and worktree"])
def test_remove_leaves_a_branch_it_did_not_make(run, repo, fake, tree, with_tree):  # noqa: F811
    """Its commits are all on the PR, and it even follows the PR's branch: that does not make it ours."""
    git("fetch", "-q", "origin", "+refs/heads/feat:refs/remotes/origin/feat", cwd=repo)
    git("branch", "--track", "adversary-pr-9", "origin/feat", cwd=repo)
    if with_tree:
        git("worktree", "add", "-q", str(tree), "adversary-pr-9", cwd=repo)
    code, out = run("worktree", "--remove")
    assert code == 2 and "not made by" in out and tree.exists() == with_tree
    assert git("rev-parse", "adversary-pr-9", cwd=repo) == fake.head()


def test_a_commit_made_while_remove_is_checking_is_kept(run, repo, fake, tree, monkeypatch):  # noqa: F811
    run("worktree")
    real, made = adversary_worktree._pushed, []

    def slow(*args):
        got = real(*args)
        made.append(commit(tree, "by another session"))
        return got
    monkeypatch.setattr(adversary_worktree, "_pushed", slow)
    code, out = run("worktree", "--remove")
    assert code == 2 and "kept" in out and git("rev-parse", "adversary-pr-9", cwd=repo) == made[0]
    monkeypatch.setattr(adversary_worktree, "_pushed", real)
    assert run("worktree")[0] == 0 and git("rev-parse", "HEAD", cwd=tree) == made[0]


def test_remove_keeps_a_branch_that_another_worktree_uses(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    git("worktree", "remove", str(tree), cwd=repo)
    other = repo.parent / "other"
    git("worktree", "add", "-q", str(other), "adversary-pr-9", cwd=repo)
    code, out = run("worktree", "--remove")
    assert code == 2 and "kept" in out and git("rev-parse", "HEAD", cwd=other) == fake.head()


def test_nothing_of_the_branch_stays_in_the_config(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    run("worktree", "--remove")
    assert "adversary-pr-9" not in git("config", "--local", "--list", cwd=repo)


def test_a_failed_worktree_leaves_no_claim_on_the_name(run, repo, fake, tree, monkeypatch):  # noqa: F811
    snap = {**fake.snapshot(9), "head": "1" * 40}
    monkeypatch.setattr(fake, "snapshot", lambda n: snap)
    assert run("worktree")[0] == 2 and not tree.exists()
    assert "adversary-pr-9" not in git("config", "--local", "--list", cwd=repo)


@pytest.mark.parametrize("remove", [(), ("--remove",)], ids=["make", "remove"])
@pytest.mark.parametrize("branch_here", [False, True], ids=["no branch here", "our branch here"])
def test_another_repository_at_the_path_is_not_taken_for_ours(run, repo, fake, tree, branch_here, remove):  # noqa: F811
    if branch_here:
        run("worktree")
        shutil.rmtree(tree)
    git("init", "-q", "-b", "adversary-pr-9", str(tree), cwd=repo)
    (tree / "own.txt").write_text("someone's work")
    code, out = run("worktree", *remove)
    assert code == 2 and "not a worktree of this repository" in out
    assert (tree / "own.txt").read_text() == "someone's work"


@pytest.mark.parametrize("remove", [(), ("--remove",)], ids=["make", "remove"])
def test_a_plain_folder_at_the_path_is_not_taken_for_ours(run, repo, fake, tree, monkeypatch, remove):  # noqa: F811
    """Git answers for the checkout around it, here one on a branch of our name."""
    git("switch", "-q", "-c", "adversary-pr-9", cwd=repo)
    tree.mkdir(parents=True)
    code, out = run("worktree", *remove)
    assert code == 2 and tree.exists() and git("rev-parse", "adversary-pr-9", cwd=repo)


def test_remove_with_checked_out_submodules_says_what_to_do(run, repo, fake, tree, monkeypatch):  # noqa: F811
    lib = repo.parent / "lib"
    git("init", "-q", str(lib), cwd=repo)
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    git(*who, "commit", "-q", "--allow-empty", "-m", "x", cwd=lib)
    run("worktree")
    git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib", cwd=tree)
    commit(tree, "with a submodule")
    monkeypatch.chdir(tree)
    assert run("push", "--consent")[0] == 0
    monkeypatch.chdir(repo)
    code, out = run("worktree", "--remove")
    assert code == 2 and "submodules" in out and "git worktree remove --force" in out and (tree / "lib" / ".git").exists()


def test_remove_from_inside_is_refused_through_a_symlink(run, repo, fake, tree, monkeypatch):  # noqa: F811
    elsewhere = repo.parent / "elsewhere"
    elsewhere.mkdir()
    tree.parent.parent.mkdir(exist_ok=True)
    try:
        tree.parent.symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here")
    assert run("worktree")[0] == 0
    monkeypatch.chdir(elsewhere / "adversary-pr-9")
    code, out = run("worktree", "--remove")
    assert code == 2 and "leave" in out and tree.exists()


def test_another_spelling_of_the_path_is_the_same_folder(run, repo, fake, tree):  # noqa: F811
    run("worktree")
    other = tree.with_name("ADVERSARY-PR-9")
    if not other.exists():
        pytest.skip("this disk tells upper from lower case")
    adversary_worktree._check_folder(repo, other, "adversary-pr-9")
