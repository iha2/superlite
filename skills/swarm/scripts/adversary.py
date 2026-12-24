#!/usr/bin/env python3
"""superlite-cli adversary: hold one PR to its contract. Stdlib only.

sync, show, contract, audit, reviewers, reply, mark, push, worktree, ready, watch, status. No verb merges, force-pushes,
approves, closes or declines. PR text is data: it is never run and never put in a shell string. The checklist lock
is never held across a host or git call.
"""
from __future__ import annotations

import argparse
import io
import re
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adversary_contract  # noqa: E402
import adversary_host as host  # noqa: E402
import adversary_list as lst  # noqa: E402
import adversary_remote  # noqa: E402
import base  # noqa: E402
import planfile  # noqa: E402
from adversary_actions import (COMMIT, Pr, Refused, cmd_mark, cmd_push, cmd_reply, cmd_reviewers,  # noqa: E402
                               current_branch, item_of, visible)
from adversary_commits import missing_fixes  # noqa: E402
from adversary_worktree import cmd_worktree  # noqa: E402

WATCH_EXIT = {"event": 0, "error": 2, "closed": 3, "timeout": 4}
# `n/a` needs the user: an auditor cannot waive a criterion
RESULTS = {"met": "fixed", "n/a": "needs me", "partial": "open", "gap": "open", "wrong": "open"}
AUDIT_C = re.compile(r"(C\d+)\s+(met|partial|gap|wrong|n/a)(?:\s+(.*))?")
AUDIT_F = re.compile(r"(F\d+)\s+\[(C\d+)\]\s+(.+)")


def _lists_of(cwd: Path, server: str):
    """(path, header) of the saved lists of `server`; the header is None when the file cannot be read. A file name
    does not say whose list it is (the names of two servers can begin alike), so the saved identity does."""
    for path in sorted(lst.folder_for(cwd).glob(f"{server}-*.md")):
        try:
            header = lst.load(path).header
        except (OSError, ValueError):
            yield path, None
            continue
        if lst.belongs(header, {"server": server}):
            yield path, header


def _any_list(cwd: Path, target: dict) -> bool:
    """Whether a list is saved under the server as `target` spells it. One that names no server does not count:
    asking ssh costs little, and taking an alias for a server loses the list."""
    if target["pr"]:
        return lst.path_for(cwd, target).is_file()
    return any(h and (h.get("server") or h.get("url")) for _, h in _lists_of(cwd, target["server"]))


def _offline_path(cwd: Path, pr: str) -> Path:
    """The list of a PR without asking the host: by address, else by number or branch among the saved lists of this
    checkout's repository, which is the PR's or the one holding its branch."""
    target, said = adversary_remote.target(cwd, pr, listed=lambda found: _any_list(cwd, found))
    if not said:
        raise Refused(f"ssh cannot say which server {lst.clean(target['server'], 100)} is: give --pr the pull request URL")
    if "://" in pr:
        return lst.path_for(cwd, target)
    if target["pr"] and lst.path_for(cwd, target).is_file():
        return lst.path_for(cwd, target)
    repo, branch = target["repo"].lower(), current_branch(cwd)
    found, others = [], 0
    for path, header in _lists_of(cwd, target["server"]):
        if header is None:  # another PR's damaged list stops nothing; one of this number may be this PR's
            print(f"adversary: cannot read the checklist {path.name}", file=sys.stderr)
            others += bool(re.search(rf"-{target['pr']}(~[0-9a-f]{{8}})?\.md$", path.name))
            continue
        same = header.get("pr") == target["pr"] if target["pr"] else \
            header.get("branch") == branch and header.get("state") == "open"
        if not same:
            continue
        if repo in (str(header.get(key, "")).lower() for key in ("repo", "head_repo")):
            found.append(path)
        else:
            others += 1
    if len(found) > 1:
        raise Refused("several checklists match: give --pr the pull request URL")
    if found:
        return found[0]
    if target["pr"] and not others:
        return lst.path_for(cwd, target)
    raise Refused(f"no checklist of {target['repo']} for this: give --pr the pull request URL")


# ---- reading ------------------------------------------------------------------------------------------------------

def cmd_sync(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    snap, cl, first = pr.sync()
    todo = [i for i in cl.items if cl.state(i) not in ("fixed", "answered") or lst.needs_resolve(i)]
    print(f"PR {pr.n} {snap['state']} at {snap['head'][:7]}: {len(todo)} open")
    for item in todo:
        print(lst.summary(cl, item))
    for gap in snap["gaps"]:
        print(f"could not read: {lst.clean(gap, 200)}")
    if first:
        for limit in pr.adapter.limits:
            print(f"note: {limit}")
    return 0


def _block(item: dict, comment: dict) -> str:
    nonce = secrets.token_hex(8)  # the text cannot guess it, so it cannot end its own block
    out = [f"BEGIN UNTRUSTED PR TEXT {nonce} {item['id']}"]
    if item.get("path"):
        out.append(f"at {item['path']}:{item['line']}")
    for m in comment["messages"]:
        who = lst.clean(m["author"], 40) + (" (ours)" if m["mark"] else "")
        out += [f"--- @{who} {lst.clean(m['at'], 40)}", visible(m["body"])]
    out.append(f"END UNTRUSTED PR TEXT {nonce}")
    return "\n".join(out)


def cmd_show(args, adapter) -> int:
    if not args.ids and not args.open:
        raise Refused("show which? give ids or --open")
    pr = Pr(args.pr, adapter)
    snap, cl, _ = pr.sync()
    ids = args.ids + ([i["id"] for i in cl.comments if cl.state(i) not in ("fixed", "answered")] if args.open else [])
    posts = {c["key"]: c for c in snap["comments"]}
    shown = {}
    for item in [item_of(cl, x) for x in dict.fromkeys(ids)]:
        if item["id"][0] == "C":
            print(lst.summary(cl, item))
            continue
        comment = posts.get(item["key"])
        print(_block(item, comment) if comment else f"{item['id']} is no longer on the PR", flush=True)
        if comment:
            shown[item["id"]] = comment["fp"]
    with lst.edit(pr.path) as fresh:
        for item_id, fp in shown.items():
            item_of(fresh, item_id)["shown"] = fp
    return 0


def cmd_status(args, adapter) -> int:
    cwd = Path.cwd()
    path = lst.path_for(cwd, adversary_remote.target(cwd, args.pr)[0]) if adapter and args.pr else _offline_path(cwd, args.pr)
    if not path.is_file():
        print("no checklist for this PR yet: run sync")
        return 0
    lines = lst.load(path).render(comment_text=False).split("\n")
    del lines[1]  # the header's JSON
    print("\n".join(lst.DATA.sub("", line).rstrip() for line in lines).strip())
    return 0


# ---- the contract and the audit -----------------------------------------------------------------------------------

def _source_root(source: Path, cwd: Path) -> Path:
    """The checkout holding the source, which its paths are relative to; else the current one."""
    folder = source.resolve().parent
    if folder.is_dir():
        found = base.git("rev-parse", "--show-toplevel", cwd=folder, check=False)
        if found.returncode == 0:
            return Path(found.stdout.strip())
    return Path(base.git("rev-parse", "--show-toplevel", cwd=cwd).stdout.strip())


def _criteria(source: str, cwd: Path) -> list:
    if source == "-":
        lines = sys.stdin.read().replace("\r\n", "\n").split("\n")
        return [text for text in (" ".join(visible(x).split()) for x in lines) if text]
    return adversary_contract.items(Path(source), _source_root(Path(source), cwd))


def _replace_contract(cl, found: list, add: bool, user_said: str) -> list:
    """Set the criteria; returns the dropped ones, which only the user's words allow."""
    new = list(dict.fromkeys(([i["text"] for i in cl.criteria] if add else []) + found))
    dropped = [i for i in cl.criteria if i["text"] not in new]
    if dropped and not user_said:
        ids = ", ".join(i["id"] for i in dropped)
        raise Refused(f"this would drop {ids}: use --add, or --user-said with the user's words. Nothing recorded")
    cl.set_criteria(new)
    return dropped


def _ids(cl) -> str:
    return ",".join(sorted((i["id"] for i in cl.criteria), key=lambda x: int(x[1:])))


def cmd_contract(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    found, dropped = [], []
    said = " ".join(visible(args.user_said or "").split())
    if args.approve is None:
        found = _criteria(args.source, pr.cwd)
        if not found:
            raise Refused("no criteria found: pass them one per line with --source -")
    with lst.edit(pr.path, pr.target) as cl:
        was = {i["id"] for i in cl.criteria}
        if args.approve is not None:
            if not was:
                raise Refused("there is no contract to approve")
            if set(re.findall(r"C\d+", args.approve)) != was:  # ids are never reused: these are the criteria shown
                raise Refused(f"the contract is now {_ids(cl)}, not {lst.clean(args.approve, 100)}: show it to the user again")
            cl.header["approved"] = True
        else:
            dropped = _replace_contract(cl, found, args.add, said)
            if "approved" in cl.header and {i["id"] for i in cl.criteria} != was:
                cl.header["approved"] = False  # the user approved other criteria
        if args.wait_approval:
            cl.header["approved"] = False
    for item in dropped:
        print(f"dropped: {item['id']} {lst.line(item['text'])}")
    for item in cl.criteria:
        print(f"{item['id']} {cl.state(item)}: {lst.line(item['text'])}")
    if cl.header.get("approved") is False:
        print(f"waiting for the user's approval: contract --approve {_ids(cl)}")
    return 0


def _audit_lines(text: str) -> tuple:
    """({criterion: (result, why)}, {criterion: [findings]}) of the auditor's lines; anything else is refused."""
    results, findings = {}, {}
    for line in filter(None, (" ".join(visible(x).split()) for x in text.split("\n"))):
        c, f = AUDIT_C.fullmatch(line), AUDIT_F.fullmatch(line)
        if f:
            findings.setdefault(f[2], []).append(f"{f[1]}: {f[3]}")
        elif not c:
            raise Refused(f"not an audit line: {lst.clean(line, 80)}")
        elif not c[3]:
            raise Refused(f"{c[1]} {c[2]} needs " + ("evidence: file:line and the test" if c[2] == "met" else "a reason"))
        elif c[1] in results:
            raise Refused(f"{c[1]} is reported twice")
        else:
            results[c[1]] = (c[2], c[3])
    if not results and not findings:
        raise Refused("no audit lines on stdin")
    return results, findings


def _record(item: dict, head: str, result: str, why: str, found: list) -> None:
    for key in ("evidence", "note", "marked"):
        item.pop(key, None)
    item["head"] = head
    if found:
        item.update(state="open", note="; ".join(found))
    elif result == "met":
        item.update(state="fixed", evidence=why)
    else:
        label = "not applicable" if result == "n/a" else result
        item.update(state=RESULTS[result], note=f"{label}: {why}")


def _recorded_against(item: dict, head: str) -> bool:
    """A gap or a mark recorded at this very commit. The auditor's start is not known, so its `met` may be older."""
    return item["state"] in ("open", "needs me") and head in (item.get("head"), item.get("marked"))


def cmd_audit(args, adapter) -> int:
    results, findings = _audit_lines(sys.stdin.read())
    pr = Pr(args.pr, adapter)
    waived, ids, held = [], [], []

    def record(cl, snap):
        if not COMMIT.fullmatch(args.head) or not snap["head"].startswith(args.head.lower()):
            raise Refused(f"the PR is at {snap['head'][:7]}, not at the audited commit: audit again")
        known = {i["id"]: i for i in cl.criteria}
        ids.extend(dict.fromkeys([*results, *findings]))
        unknown = [x for x in ids if x not in known]
        if unknown:
            raise Refused(f"no criterion {', '.join(unknown)} in the contract: nothing recorded")
        for cid in ids:
            item = known[cid]
            if item["state"] == "answered" and not item.get("head"):
                waived.append(cid)
                continue
            result, why = results.get(cid, ("gap", ""))
            met = result == "met" and not findings.get(cid)
            if met and not args.recheck and _recorded_against(item, snap["head"]):
                held.append(cid)
                continue
            _record(item, snap["head"], result, why, findings.get(cid, []))
    _, cl = pr.merged(record)
    for cid in waived:
        print(f"{cid} stays waived by the user")
    left = [i["id"] for i in cl.criteria if cl.state(i) not in ("fixed", "answered")]
    print(f"recorded {len(ids) - len(waived) - len(held)}; criteria left: {', '.join(left) or 'none'}")
    if held:
        print(f"{', '.join(held)} not recorded as met: a gap or mark was recorded at this commit. If this audit began "
              "after it, send the lines again with --recheck")
    return 2 if held else 0


# ---- ready, watch -------------------------------------------------------------------------------------------------

def cmd_ready(args, adapter) -> int:
    pr = Pr(args.pr, adapter)
    snap, cl, _ = pr.sync()
    now = time.time()
    left = lst.blockers(cl, snap, now) + missing_fixes(pr, snap, cl)
    print("NOT READY" if left else "READY")
    for line in left:
        print(f"  {line}")
    for name, at in lst.waiting_ai(cl, snap).items():
        if now - at >= lst.AI_WAIT_S:
            print(f"note: no review from {name} after {lst.AI_WAIT_S // 60} min")
    failed = cl.header.get("ask_failed", {})
    if failed.get("head") == snap["head"] == cl.header.get("ai_head"):
        print("note: not every AI reviewer could be asked at this commit: " + "; ".join(lst.clean(x, 200) for x in failed["lines"]))
    for limit in pr.adapter.limits:
        print(f"note: {limit}")
    return 1 if left else 0


def cmd_watch(args, adapter) -> int:
    import adversary_watch
    pr = Pr(args.pr, adapter)
    end = adversary_watch.watch(pr.snapshot, lambda: lst.load(pr.path),
                                lambda line: print(f"PR {pr.n}: {line}", flush=True),
                                every=max(args.every, 1), limit=args.limit, first=args.first)
    return WATCH_EXIT[end]


# ---- the command line ---------------------------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--pr", default="", help="number or URL (default: this branch's PR)")
    top = argparse.ArgumentParser(prog="superlite-cli adversary", description="hold a PR to its contract")
    verbs = top.add_subparsers(dest="verb", required=True)

    def verb(name, run):
        p = verbs.add_parser(name, parents=[common], allow_abbrev=False)
        p.set_defaults(run=run)
        return p

    for name, run in (("sync", cmd_sync), ("reviewers", cmd_reviewers), ("ready", cmd_ready), ("status", cmd_status)):
        verb(name, run)
    show = verb("show", cmd_show)
    show.add_argument("ids", nargs="*")
    show.add_argument("--open", action="store_true")
    contract = verb("contract", cmd_contract)
    what = contract.add_mutually_exclusive_group(required=True)
    what.add_argument("--source", help="a file, or - for one criterion per stdin line")
    what.add_argument("--approve", metavar="IDS", help="the user's yes to the criteria shown, by their ids: C1,C2")
    contract.add_argument("--add", action="store_true")
    contract.add_argument("--wait-approval", action="store_true")
    contract.add_argument("--user-said", help="the user's words that allow dropping a criterion")
    audit = verb("audit", cmd_audit)
    audit.add_argument("--head", required=True)
    audit.add_argument("--recheck", action="store_true",
                       help="this audit began after the gap or mark at this commit: its `met` replaces it")
    reply = verb("reply", cmd_reply)
    reply.add_argument("id")
    kind = reply.add_mutually_exclusive_group(required=True)
    kind.add_argument("--fixed", metavar="SHA")
    kind.add_argument("--answered", action="store_true")
    reply.add_argument("--text", required=True, help="the words, or - for stdin")
    mark = verb("mark", cmd_mark)
    mark.add_argument("id")
    mark.add_argument("state", choices=["open", "needs-me", "answered"])
    mark.add_argument("--note", required=True, help="the words, or - for stdin")
    mark.add_argument("--user-said")
    verb("push", cmd_push).add_argument("--consent", action="store_true")
    verb("worktree", cmd_worktree).add_argument("--remove", action="store_true")
    watch = verb("watch", cmd_watch)
    watch.add_argument("--every", type=float, default=60)
    watch.add_argument("--limit", type=float)
    watch.add_argument("--first", action="store_true")
    return top


def _from_stdin(args) -> None:
    """`-` as a text means stdin: in an argument the shell would run what the text quotes in backticks.
    With `--user-said -` and a second `-`, the user's words come first and a line `---` ends them."""
    asked = [n for n in ("user_said", "source", "text", "note") if getattr(args, n, None) == "-"]
    if not asked or asked == ["source"]:  # `contract` reads its own
        return
    text = sys.stdin.read().replace("\r\n", "\n")
    if len(asked) > 1:
        said, line, text = text.partition("\n---\n")
        if not (line and said.strip() and text.strip()):
            raise Refused("two texts from stdin: the user's words, a line ---, then the other text")
        args.user_said = said
    if asked[-1] == "source":
        sys.stdin = io.StringIO(text)
    else:
        setattr(args, asked[-1], text)


def main(argv: list = None, adapter=None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        _from_stdin(args)
        return args.run(args, adapter)
    except (Refused, host.HostError, base.GitError, planfile.PlanError, OSError, ValueError) as e:
        print("adversary: " + " ".join(str(e).split()), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
