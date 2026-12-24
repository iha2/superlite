"""A second checkout of a PR's branch, for when the user's own is dirty or on another branch. Stdlib only.

It has a local branch of its own, `adversary-pr-<N>`, since git gives no second worktree for a branch that is checked
out; `push` and `git pull` in it go to the PR's branch. The PR's author chose that branch's name, so it is only ever
an argument of git, never text for a shell.
"""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_list as lst  # noqa: E402
import base  # noqa: E402
import state  # noqa: E402
import worktree_home  # noqa: E402
from adversary_actions import Pr, Refused, _scrub, current_branch, remote_of  # noqa: E402


def _ask(cwd: Path, *args: str) -> str:
    return base.git(*args, cwd=cwd, check=False).stdout.strip()


def _run(cwd: Path, *args: str) -> None:
    got = base.git(*args, cwd=cwd, check=False)
    if got.returncode:
        raise Refused(f"git {args[0]} failed: {_scrub(got.stderr)}")


def _fetch(cwd: Path, remote: str, ref: str) -> None:
    """The commits of the PR's branch; no branch of the user's moves."""
    _run(cwd, "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--refmap=", "--", remote, ref)


def _forget_missing(root: Path, path: Path) -> None:
    """Git still lists a worktree whose folder was deleted by hand, and gives its branch to no other."""
    if not path.exists():
        base.git("worktree", "remove", "--", str(path), cwd=root, check=False)  # fails when git does not list it


def _mark(pr: Pr, snap: dict) -> str:
    """What the branch's `adversaryPr` setting says: which PR this command made it for."""
    return f"{pr.target['server']}/{snap['repo']}/{pr.n}".lower()


def _ours(pr: Pr, snap: dict, root: Path, name: str) -> None:
    if _ask(root, "config", f"branch.{name}.adversaryPr") != _mark(pr, snap):
        raise Refused(f"the local branch {name} was not made by this command for this PR: rename it first")


def _common(cwd: Path) -> Path:
    return (cwd / _ask(cwd, "rev-parse", "--git-common-dir")).resolve()


def _check_folder(root: Path, path: Path, name: str) -> None:
    """What is at our path must be a worktree of this repository, on our branch: a clone can have a branch of that
    name too, and for a plain folder git answers with the checkout around it."""
    top = _ask(path, "rev-parse", "--show-toplevel")
    # samefile: a disk that ignores case has several spellings of one folder
    if not top or not os.path.samefile(top, path) or not os.path.samefile(_common(path), _common(root)):
        raise Refused(f"{path} is in the way: it is not a worktree of this repository")
    if current_branch(path) != name:
        raise Refused(f"{path} is in the way: it is not on the branch {name}")


def _forget_settings(root: Path, name: str) -> None:
    base.git("config", "--remove-section", f"branch.{name}", cwd=root, check=False)


def _add(pr: Pr, snap: dict, root: Path, path: Path, name: str) -> int:
    if snap["state"] != "open":
        raise Refused(f"PR is {snap['state']}: there is nothing to fix")
    if not snap.get("head_repo"):
        raise Refused("the repository holding the PR's branch cannot be told")
    ref = f"refs/heads/{snap['branch']}"
    if base.git("check-ref-format", ref, cwd=root, check=False).returncode:
        raise Refused("the PR branch name is not a valid ref")
    remote = remote_of(root, snap["head_repo"], pr.target["server"], "which holds the PR's branch")
    made = _ask(root, "rev-parse", "-q", "--verify", f"refs/heads/{name}")
    if made:
        _ours(pr, snap, root, name)
    if made and (_ask(root, "config", f"branch.{name}.merge"), _ask(root, "config", f"branch.{name}.remote")) != (ref, remote):
        raise Refused(f"the local branch {name} is not for this PR's branch: rename it first")
    if path.exists():
        _check_folder(root, path, name)
        if not made:  # on a branch without a commit
            raise Refused(f"{path} is in the way: the branch {name} was not made by this command")
        print(f"worktree: {path}\nit was there already: run git pull --no-rebase in it")
        return 0
    worktree_home.hide(root)
    _forget_missing(root, path)
    if made:
        _run(root, "worktree", "add", "-q", "--", str(path), name)
    else:
        _fetch(root, remote, ref)
        for key, value in (("remote", remote), ("pushRemote", remote), ("merge", ref), ("adversaryPr", _mark(pr, snap))):
            _run(root, "config", f"branch.{name}.{key}", value)
        try:
            _run(root, "worktree", "add", "-q", "--no-track", "-b", name, "--", str(path), snap["head"])
        except Refused:
            if not _ask(root, "rev-parse", "-q", "--verify", f"refs/heads/{name}"):
                _forget_settings(root, name)  # else a branch the user gives this name would count as ours
            raise
    print(f"worktree: {path}")
    return 0


def _have(root: Path, commit: str) -> bool:
    return base.git("cat-file", "-e", f"{commit}^{{commit}}", cwd=root, check=False).returncode == 0


def _get_head(pr: Pr, snap: dict, root: Path, name: str) -> None:
    """The PR's last commit, from its branch or, when a merge deleted that, from the ref GitHub keeps for the PR."""
    why = "it is on neither the PR's branch nor a ref of the PR"
    for of_pr in (False, True):
        if _have(root, snap["head"]):
            return
        try:
            remote, ref = (_ask(root, "config", f"branch.{name}.{key}") for key in ("remote", "merge"))
            if of_pr:
                remote = remote_of(root, snap["repo"], pr.target["server"], "the PR's base repository")
                ref = f"refs/pull/{pr.n}/head"
            _fetch(root, remote, ref)
        except Refused as e:
            why = str(e)
    if not _have(root, snap["head"]):
        raise Refused(f"the PR's last commit cannot be read, so nothing is removed: ask the user ({why})")


def _pushed(pr: Pr, snap: dict, root: Path, name: str, tip: str) -> bool:
    """Whether every commit of the local branch is on the PR."""
    _get_head(pr, snap, root, name)
    return base.git("merge-base", "--is-ancestor", tip, snap["head"], cwd=root, check=False).returncode == 0


def _delete(root: Path, name: str, tip: str) -> None:
    """The branch goes only while it is at `tip`, the commit found on the PR, and no worktree is on it."""
    ref = f"refs/heads/{name}"
    if f"branch {ref}" in _ask(root, "worktree", "list", "--porcelain").splitlines():
        raise Refused(f"the branch {name} is kept: another worktree is on it")
    if base.git("update-ref", "-d", ref, tip, cwd=root, check=False).returncode:
        raise Refused(f"the branch {name} is kept: it got new commits meanwhile, run worktree to have them checked out")
    _forget_settings(root, name)


def _remove(pr: Pr, snap: dict, root: Path, path: Path, name: str) -> int:
    if pr.cwd.resolve().is_relative_to(path.resolve()):
        raise Refused("leave the worktree first, then remove it")
    tip = _ask(root, "rev-parse", "-q", "--verify", f"refs/heads/{name}")
    if tip:
        _ours(pr, snap, root, name)
    if tip and not _pushed(pr, snap, root, name, tip):
        raise Refused(f"{name} holds commits that are not on the PR: push them, or ask the user")
    if path.exists():
        _check_folder(root, path, name)
        if (path / _ask(path, "rev-parse", "--git-dir") / "modules").is_dir():
            raise Refused("git removes no worktree with checked-out submodules: the user must look for work in it, then run "
                          f"git worktree remove --force {shlex.quote(str(path))} and this command again")
    if path.exists():
        _run(root, "worktree", "remove", "--", str(path))  # refuses when it holds changes
    _forget_missing(root, path)
    if tip:
        _delete(root, name, tip)
    print(f"removed {lst.line(str(path))}" if tip else "no worktree of this PR here")
    return 0


def cmd_worktree(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    snap = pr.snapshot()
    root = state.hub_root(pr.cwd).resolve()
    name = f"adversary-pr-{pr.n}"
    return (_remove if args.remove else _add)(pr, snap, root, root / ".claude" / "worktrees" / name, name)
