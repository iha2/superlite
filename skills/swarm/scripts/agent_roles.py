#!/usr/bin/env python3
"""superlite-cli agent_roles: agents by role slot (agent, model, effort, instructions), overridable globally or per project.

    agent_roles.py status|check|snapshot [--harness H]
    agent_roles.py set <slot> key=value... [--global]
    agent_roles.py unset <slot> [key...] [--global]
    agent_roles.py resolve <slot> [--harness H] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_specs  # noqa: E402
import base  # noqa: E402
import roles  # noqa: E402
import state  # noqa: E402

RolesError = roles.RolesError


def _harness(args) -> str:
    h = (args.harness or os.environ.get("SUPERLITE_HOST", "") or "claude-code").strip().lower()
    if h not in roles.HARNESSES:
        raise RolesError(f"agent_roles: unknown harness \"{h}\". Allowed: {', '.join(roles.HARNESSES)}")
    return h


def _fields(r: dict, with_sources: bool) -> str:
    parts = []
    for f in ("agent", "model", "effort"):
        if r[f]:
            parts.append(f"{f}={r[f]}" + (f" ({r['sources'][f]})" if with_sources else ""))
    if r["instructions"] and with_sources:
        parts.append(f"instructions=set ({r['sources']['instructions']})")
    return " ".join(parts)


def _status(cwd: Path, harness: str) -> int:
    all_ = roles.resolve_all(cwd, harness)
    for s in roles.SLOTS:
        print(f"{s} {_fields(all_[s], True)}")
    files = []
    env = os.environ.get(roles.ENV, "").strip()
    if env:
        files.append(f"env {env} ({'present' if Path(env).is_file() else 'absent'})")
    g = agent_specs.preferences_path()
    files.append(f"global {g} ({'present' if g.is_file() else 'absent'})")
    p = roles.project_path(cwd)
    try:  # inside this checkout: the short form; a linked worktree shows the main checkout's path
        shown = p.resolve().relative_to(Path(cwd).resolve()).as_posix()
    except ValueError:
        shown = p.as_posix()
    files.append(f"project {shown} ({'present' if p.is_file() else 'absent'})")
    print("files: " + " · ".join(files))
    for s in roles.SLOTS:
        for w in all_[s]["warnings"]:
            print(f"warn: {s}: {w}")
    return 0


def _check(cwd: Path, harness: str) -> int:
    try:
        roles.layers(cwd)
    except RolesError as e:
        print(e, file=sys.stderr)
        return 2
    errs = []
    for s in roles.SLOTS:
        try:
            roles.resolve(s, cwd, harness)
        except RolesError as e:
            errs.append(str(e))
    if not errs:
        try:
            roles.resolve_all(cwd, harness)  # across slots: one agent shared by different roles
        except RolesError as e:
            errs.append(str(e))
    for e in errs:
        print(e, file=sys.stderr)
    if errs:
        return 2
    print("agent_roles: ok")
    return 0


def _target(cwd: Path, is_global: bool):
    if is_global:
        return "global", agent_specs.preferences_path()
    return "project", roles.project_path(cwd)


def _write_validated(cwd: Path, is_global: bool, agents: dict) -> None:
    """Validate the would-be layers by resolving every slot, then write; nothing is written on error.
    The rest of the target document (other preferences) is kept; it is read BOM-aware like the layers."""
    kind, path = _target(cwd, is_global)
    origin = f"global {path}" if is_global else f"project {state.DIR_NAME}/agents.json"
    new = roles.validate_agents(origin, agents)
    import agent_tools
    for slot, fields in new.items():  # checked even when a higher layer overrides it here
        agent = fields.get("agent")
        if agent and agent not in (roles.DEFAULTS[slot]["agent"], "main"):
            agent_tools.check(slot, agent, cwd)
    if is_global:  # the global file must hold in every repo: on its own over the defaults, too
        roles.resolve_all_with([("global", path, new)], cwd)
    roles.resolve_all_with(roles.layers_replacing(cwd, kind, new), cwd)
    _p, doc, _raw = roles.read_raw(kind, cwd)
    doc = dict(doc)
    if agents or not is_global:
        doc["agents"] = new
    else:
        doc.pop("agents", None)
    base.write_json(path, doc)
    roles.snapshot(cwd)


def _current(cwd: Path, is_global: bool) -> dict:
    """The target file's agents, unvalidated, so set/unset can repair a bad saved value. Malformed slots are kept
    as they are: only the slot being edited is replaced, the others still fail validation."""
    _p, _doc, raw = roles.read_raw(_target(cwd, is_global)[0], cwd)
    return {s: (dict(v) if isinstance(v, dict) else v) for s, v in raw.items()}


def _set(cwd: Path, args) -> int:
    slot = roles.normalise_slot(args.slot)
    cur = _current(cwd, args.is_global)
    if not isinstance(cur.get(slot), dict):
        cur[slot] = {}  # the slot being set: a malformed value here is replaced
    cfg = cur[slot]
    for kv in args.pairs:
        if "=" not in kv:
            raise RolesError(f'agent_roles: "{kv}" is not key=value; allowed keys: {", ".join(roles.FIELDS)}')
        k, v = kv.split("=", 1)
        cfg[k] = v  # an empty instructions value overrides (disables) inherited instructions; unset removes it
    if not cfg:
        cur.pop(slot)
    _write_validated(cwd, args.is_global, cur)
    print(f"set {slot} {' '.join(args.pairs)} ({_target(cwd, args.is_global)[0]})")
    if args.is_global:
        over = [k for k, _p, d in roles.layers(cwd) if k in ("env", "project")
                for f in d.get(slot, {}) if f in {x.split("=", 1)[0] for x in args.pairs}]
        if over:
            print(f"note: {slot} is also set in the {over[0]} config, which still wins for those keys")
    return 0


def _unset(cwd: Path, args) -> int:
    slot = roles.normalise_slot(args.slot)
    for k in args.keys:
        if k not in roles.FIELDS:
            raise RolesError(f'agent_roles: unknown key "{k}"; allowed: {", ".join(roles.FIELDS)}')
    cur = _current(cwd, args.is_global)
    if slot not in cur:
        print(f"nothing to unset for {slot}")
        return 0
    if args.keys and isinstance(cur[slot], dict):
        for k in args.keys:
            cur[slot].pop(k, None)
        if not cur[slot]:
            cur.pop(slot)
    else:
        cur.pop(slot)
    _write_validated(cwd, args.is_global, cur)
    print(f"unset {slot} {' '.join(args.keys)}".rstrip() + f" ({_target(cwd, args.is_global)[0]})")
    return 0


def _resolve(cwd: Path, args) -> int:
    harness = _harness(args)
    roles.snapshot(cwd)  # first: the hooks classify the launch from it, and invalid settings remove a stale one
    r = roles.resolve(args.slot, cwd, harness)
    if args.json:
        print(json.dumps(r, indent=1))
        return 0
    print(f"{r['slot']} {_fields(r, False)}")
    if r["instructions"]:
        print(f"instructions: {state.DIR_NAME}/agent-roles/{r['slot']}.md")
    for w in r["warnings"]:
        print(f"warn: {w}")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent_roles", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd")
    for name in ("status", "check", "snapshot"):
        sub.add_parser(name).add_argument("--harness")
    s = sub.add_parser("set")
    s.add_argument("slot")
    s.add_argument("pairs", nargs="+")
    s.add_argument("--global", dest="is_global", action="store_true")
    u = sub.add_parser("unset")
    u.add_argument("slot")
    u.add_argument("keys", nargs="*")
    u.add_argument("--global", dest="is_global", action="store_true")
    r = sub.add_parser("resolve")
    r.add_argument("slot")
    r.add_argument("--harness")
    r.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0].startswith("--"):
        argv = ["status", *argv]
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    cwd = Path.cwd()
    try:
        if args.cmd == "status":
            return _status(cwd, _harness(args))
        if args.cmd == "check":
            return _check(cwd, _harness(args))
        if args.cmd == "snapshot":
            print(roles.snapshot(cwd, _harness(args)))
            return 0
        if args.cmd == "set":
            return _set(cwd, args)
        if args.cmd == "unset":
            return _unset(cwd, args)
        return _resolve(cwd, args)
    except RolesError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
