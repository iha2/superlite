"""The PR's commits in the local repository: get them, and see whether the recorded fixes are among them. Stdlib only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversary_list as lst  # noqa: E402
import base  # noqa: E402
from adversary_actions import COMMIT, Pr, Refused, _scrub, remote_of  # noqa: E402


def ask(cwd: Path, *args: str) -> str:
    return base.git(*args, cwd=cwd, check=False).stdout.strip()


def run(cwd: Path, *args: str) -> None:
    got = base.git(*args, cwd=cwd, check=False)
    if got.returncode:
        raise Refused(f"git {args[0]} failed: {_scrub(got.stderr)}")


def fetch(cwd: Path, remote: str, ref: str) -> None:
    """The commits of the PR's branch; no branch of the user's moves."""
    run(cwd, "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--refmap=", "--", remote, ref)


def _have(cwd: Path, commit: str) -> bool:
    return base.git("cat-file", "-e", f"{commit}^{{commit}}", cwd=cwd, check=False).returncode == 0


def get_head(pr: Pr, snap: dict, cwd: Path, branch: tuple = ()) -> None:
    """The PR's last commit, from its `branch` (remote, ref) or, when a merge deleted that, from the ref GitHub keeps
    for the PR."""
    server, why = pr.target["server"], "it is on neither the PR's branch nor a ref of the PR"
    for of_pr in (False, True):
        if _have(cwd, snap["head"]):
            return
        try:
            if of_pr:
                remote = remote_of(cwd, snap["repo"], server, "the PR's base repository")
                ref = f"refs/pull/{pr.n}/head"
            else:
                remote, ref = branch or (remote_of(cwd, snap.get("head_repo") or snap["repo"], server, "which holds the PR's branch"),
                                         f"refs/heads/{snap['branch']}")
            fetch(cwd, remote, ref)
        except Refused as e:
            why = str(e)
    if not _have(cwd, snap["head"]):
        raise Refused(f"the PR's last commit cannot be read ({why})")


def _on_pr(cwd: Path, sha: str, head: str) -> bool:
    """Whether the commit, or after a rebase one with the same change, is on the PR."""
    if not COMMIT.fullmatch(sha):  # it was read from a post
        return False
    if base.git("merge-base", "--is-ancestor", sha, head, cwd=cwd, check=False).returncode == 0:
        return True
    if ask(cwd, "rev-parse", "-q", "--verify", f"{sha}^2"):
        return False  # of a merge, git cherry lists only the commits it brought in
    return ask(cwd, "cherry", head, sha, f"{sha}^").startswith("-")


def missing_fixes(pr: Pr, snap: dict, cl: lst.Checklist) -> list:
    """What `ready` says of fixes that a force-push took off the PR after they were recorded."""
    fixed = [i for i in cl.comments if cl.state(i) == "fixed" and i.get("sha") and not i.get("gone")]
    if not fixed or snap["state"] != "open":
        return []
    try:
        get_head(pr, snap, pr.cwd)
    except Refused as e:
        return [lst.line(f"it cannot be told whether the fixes are on the PR: {e}")]
    there = {sha: _on_pr(pr.cwd, sha, snap["head"]) for sha in {i["sha"] for i in fixed}}
    out = [f"{i['id']}: its fix {lst.clean(i['sha'], 40)[:7]} is not on the PR: reply again with the commit that is, or fix it again"
           for i in fixed if not there[i["sha"]]]
    if out and ask(pr.cwd, "rev-parse", "--is-shallow-repository") == "true":
        out.append("this clone is shallow, so older fixes cannot be seen: run git fetch --unshallow")
    return out
