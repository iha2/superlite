#!/usr/bin/env python3
"""superlite-cli agent_roles: agents by role slot (agent, model, effort, instructions), overridable globally or per project.

    agent_roles.py status|check|snapshot [--harness H]
    agent_roles.py set <slot> key=value... [--global]
    agent_roles.py unset <slot> [key...] [--global]
    agent_roles.py resolve <slot> [--harness H] [--json]
    agent_roles.py set provider name=<p> [base_url=] [api_key_env=] [recheck_days=] [--global]
    agent_roles.py unset provider [--global]
    agent_roles.py probe <slot> [--check <folder>]
    agent_roles.py recheck [--now] | recheck confirm <provider>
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
            parts.append(f"{f}={_shown(r, f)}" + (f" ({r['sources'][f]})" if with_sources else ""))
    if r["instructions"] and with_sources:
        parts.append(f"instructions=set ({r['sources']['instructions']})")
    return " ".join(parts)


def _shown(r: dict, f: str) -> str:
    """The field's value; a model whose concrete id differs from the size or alias reads `model=gpt-6.2-sol (mid)`."""
    mid = r.get("model_id") if f == "model" else ""
    if not mid or mid == r[f]:
        return r[f]
    import providers
    return f"{mid} ({providers.size_of(r[f]) or r[f]})"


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
    prov = roles.provider(cwd, harness)
    if any(v not in ("harness", "profile", "default") for v in prov["sources"].values()):
        print(_provider_line(prov))  # nothing set: the output stays as it was
    note = roles.key_note(prov)
    if note:
        print(note)
    for line in (_recheck_lines(prov, all_, prov["recheck_days"]) + _price_lines(prov, all_)
                 + _probe_lines(prov, all_, harness)):
        print(line)
    return 0


def _profile(prov: dict) -> dict:
    """The provider's profile; an api_key_env a settings file names goes with it (to any host only when
    base_url and api_key_env both come from the global or env settings)."""
    import prices
    import providers
    return prices.keyed_profile(providers.load(prov["name"]), prov)


def _provider_line(prov: dict) -> str:
    prof = _profile(prov)
    sent = roles.key_applies(prof, prov.get("base_url") or prof.get("models_url"), bool(prof.get("api_key_explicit")))
    keys = [k for k in ("name", "base_url", "api_key_env", "recheck_days")
            if prov.get(k) is not None and (sent or k != "api_key_env")]  # a key not sent to this host is not shown
    return "provider: " + " ".join(f"{k}={prov[k]} ({prov['sources'][k]})" for k in keys)


def _model_ids(prov: dict, all_: dict) -> dict:
    """{slot: model id} to recheck: the models somebody configured, and a non-Claude provider's default ids too."""
    import prices
    return prices.model_slots(prov["name"], all_)


def _price_lines(prov: dict, all_: dict) -> list:
    """PRICE CHANGED / PRICE RECHECK of the remembered prices of the resolved model ids, only when due."""
    import prices
    return prices.recheck_lines(_profile(prov), prov["base_url"], all_, prov["recheck_days"])


def _recheck_lines(prov: dict, all_: dict, days: int) -> list:
    import recheck
    out = recheck.findings(prov["name"], _profile(prov), _model_ids(prov, all_), prov["base_url"], days)
    entry = recheck.entry_for(prov["name"], _profile(prov), prov["base_url"])  # keyed by the effective list url
    if out or not entry.get("error") or not _model_ids(prov, all_):
        return out
    if not recheck._due(entry, days):
        return out
    # backoff after a failed check: keep showing the recorded failure, no new fetch
    return [f"RECHECK: {prov['name']} could not check models ({entry['error']}), "
            f"last confirmed {entry.get('confirmed') or 'never'}"]


def _probe_lines(prov: dict, all_: dict, harness: str = "claude-code") -> list:
    out = []
    for s, r in all_.items():
        default = r["sources"]["model"] == "default"
        if not r["model"] or (default and prov["name"] != "openai-compatible"):
            continue  # a model somebody chose needs a passing probe; so does a default open model
        import probe
        mid = r.get("model_id") or r["model"]
        done = probe.status(prov["name"], mid, r["agent"], harness, prov["base_url"])
        if not (done and done.get("result") == "pass"):
            why = " (default open model, tool calling unverified)" if default else ""
            out.append(f"PROBE NEEDED: {s} model {mid} has no passing probe{why}: superlite-cli agent_roles probe {s}")
    return out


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


def _env_harness() -> str:
    """The harness set/unset validate under (they take no --harness): $SUPERLITE_HOST when it names one, else claude-code."""
    h = os.environ.get("SUPERLITE_HOST", "").strip().lower()
    return h if h in roles.HARNESSES else "claude-code"


def _target(cwd: Path, is_global: bool):
    if is_global:
        return "global", agent_specs.preferences_path()
    return "project", roles.project_path(cwd)


def _write_validated(cwd: Path, is_global: bool, agents: dict) -> None:
    """Validate the would-be layers by resolving every slot, then write; nothing is written on error.
    The rest of the target document (other preferences) is kept; it is read BOM-aware like the layers."""
    kind, path = _target(cwd, is_global)
    origin = f"global {path}" if is_global else f"project {state.DIR_NAME}/agents.json"
    harness = _env_harness()
    import providers
    prov = roles.provider(cwd, harness)  # the provider this project resolves to (env > project > global > harness)
    new = roles.validate_agents(origin, agents, providers.load(prov["name"]), prov["base_url"], prov["sources"]["name"])
    import agent_tools
    for slot, fields in new.items():  # checked even when a higher layer overrides it here
        agent = fields.get("agent")
        if agent and agent not in (roles.DEFAULTS[slot]["agent"], "main"):
            agent_tools.check(slot, agent, cwd)
    if is_global:  # the global file must hold in every repo: on its own over the defaults, too, with its own provider
        gprov = roles.provider(cwd, harness, _skip=roles.GLOBAL_ONLY)  # a project provider must not mask a bad value
        roles.validate_agents(origin, agents, providers.load(gprov["name"]), gprov["base_url"], gprov["sources"]["name"])
        roles.resolve_all_with([("global", path, new)], cwd, harness, gprov)
    roles.resolve_all_with(roles.layers_replacing(cwd, kind, new), cwd, harness)
    _p, doc, _raw = roles.read_raw(kind, cwd)
    doc = dict(doc)
    if agents or not is_global:
        doc["agents"] = new
    else:
        doc.pop("agents", None)
    base.write_json(path, doc)
    roles.snapshot(cwd, harness)


def _current(cwd: Path, is_global: bool) -> dict:
    """The target file's agents, unvalidated, so set/unset can repair a bad saved value. Malformed slots are kept
    as they are: only the slot being edited is replaced, the others still fail validation."""
    _p, _doc, raw = roles.read_raw(_target(cwd, is_global)[0], cwd)
    return {s: (dict(v) if isinstance(v, dict) else v) for s, v in raw.items()}


PROVIDER_KEYS = ("name", "base_url", "api_key_env", "recheck_days")


def _provider_values(pairs: list) -> dict:
    import providers
    out: dict = {}
    for kv in pairs:
        k, _, v = kv.partition("=")
        if "=" not in kv and kv in providers.names() and "name" not in out:
            k, v = "name", kv  # the documented form: set provider <name> base_url=...
        elif k not in PROVIDER_KEYS or "=" not in kv:
            raise RolesError(f'agent_roles: "{kv}" is not key=value; provider keys: {", ".join(PROVIDER_KEYS)}')
        out[k] = v
    if "name" in out and out["name"] not in providers.names():
        raise RolesError(f'agent_roles: unknown provider "{out["name"]}". Providers: {", ".join(providers.names())}')
    if "recheck_days" in out:
        d = out["recheck_days"]
        if not (d.isascii() and d.isdigit()) or not 1 <= int(d) <= 365:
            raise RolesError("agent_roles: recheck_days must be a whole number of days from 1 to 365")
        out["recheck_days"] = int(out["recheck_days"])
    return {k: v for k, v in out.items() if v != ""}


def _check_provider_change(cwd: Path, kind: str, path: Path, new: dict, unsetting: bool) -> None:
    """Resolve every slot under the would-be provider (`new` replaces the target file's) before anything is written."""
    label = f"global {path}" if kind == "global" else f"project {state.DIR_NAME}/agents.json"
    obj = roles.check_provider(label, new)
    harness = _env_harness()
    prov = roles.provider_replacing(cwd, harness, (kind, obj))
    lays = roles.layers(cwd, _models=False)
    _refuse_bad(cwd, harness, lays, prov, unsetting)
    if kind == "global":  # the global file must also hold on its own: a project provider must not mask a bad value
        gprov = roles.provider_replacing(cwd, harness, (kind, obj), _skip=roles.GLOBAL_ONLY)
        _refuse_bad(cwd, harness, [lay for lay in lays if lay[0] == "global"], gprov, unsetting)


def _refuse_bad(cwd: Path, harness: str, lays: list, prov: dict, unsetting: bool) -> None:
    """Resolve every slot over `lays` under `prov`; RolesError for the first one that fails."""
    bad = []
    for s in roles.SLOTS:
        try:
            roles.resolve(s, cwd, harness, _lays=lays, _prov=prov)
        except RolesError as e:
            bad.append((s, e))
    if bad and unsetting:
        slots = [s for s, _e in bad]
        fixes = "; ".join(f"superlite-cli agent_roles set {s} model=<size>" for s in slots)
        raise RolesError(f"agent_roles: unset provider refused: {', '.join(slots)} hold a model id the fallback "
                         f"provider {prov['name']} refuses. First run: {fixes}; then unset the provider")
    if bad:
        raise bad[0][1]
    roles.resolve_all_with(lays, cwd, harness, prov)  # across slots: one agent shared by different roles


def _write_provider(cwd: Path, is_global: bool, change: dict | None) -> None:
    """Merge `change` into the target file's provider key (None removes it); the rest of the file is kept."""
    kind, path = _target(cwd, is_global)
    _p, doc, _raw = roles.read_raw(kind, cwd)
    doc = dict(doc)
    cur = doc.get("provider") if isinstance(doc.get("provider"), dict) else {}
    new = {**cur, **change} if change is not None else {}
    _check_provider_change(cwd, kind, path, new, change is None)
    if new:
        doc["provider"] = new
    else:
        doc.pop("provider", None)
    base.write_json(path, doc)
    roles.snapshot(cwd, _env_harness())


def _set_provider(cwd: Path, args) -> int:
    values = _provider_values(args.pairs)
    if not values:
        raise RolesError("agent_roles: set provider needs name=<p> and/or base_url=, api_key_env=, recheck_days=")
    _write_provider(cwd, args.is_global, values)
    print(f"set provider {' '.join(args.pairs)} ({_target(cwd, args.is_global)[0]})")
    return 0


def _probe(cwd: Path, args) -> int:
    import probe
    slot = roles.normalise_slot(args.slot)
    if args.check:
        res = probe.check(Path(args.check))
        print(f"probe {slot}: {res['result']}" + (f" ({res['step']})" if res.get("step") else ""))
        return 0 if res["result"] == "pass" else 1
    harness = _harness(args)
    out = probe.prepare(slot, roles.resolve(slot, cwd, harness), cwd, harness, roles.provider(cwd, harness)["base_url"])
    print(out["line"])
    if out.get("reply"):  # a read-only agent cannot write: the coordinator saves its reply for --check
        print(f"then: save the agent's reply to {out['reply']}, then: superlite-cli agent_roles probe {slot} --check {out['folder']}")
        return 0
    print(f"then: superlite-cli agent_roles probe {slot} --check {out['folder']}")
    return 0


def _recheck(cwd: Path, args) -> int:
    import recheck
    if args.words[:1] == ["confirm"]:
        if len(args.words) != 2:
            raise RolesError("agent_roles: recheck confirm <provider>")
        import providers
        if args.words[1] not in providers.names():
            raise RolesError(f'agent_roles: unknown provider "{args.words[1]}". Providers: {", ".join(providers.names())}')
        prov = roles.provider(cwd, _harness(args))
        if prov["name"] == args.words[1]:  # the effective list (a gateway's own, say); another provider: its shipped one
            recheck.confirm(args.words[1], profile=_profile(prov), base_url=prov["base_url"])
        else:
            recheck.confirm(args.words[1])
        print(f"confirmed {args.words[1]}")
        return 0
    if args.words:
        raise RolesError("agent_roles: recheck takes --now, or: recheck confirm <provider>")
    harness = _harness(args)
    prov = roles.provider(cwd, harness)
    lines = _recheck_lines(prov, roles.resolve_all(cwd, harness), 0 if args.now else prov["recheck_days"])
    print("\n".join(lines) if lines else f"recheck {prov['name']}: nothing to report")
    return 0


def _set(cwd: Path, args) -> int:
    if args.slot.strip().lower() == "provider":
        return _set_provider(cwd, args)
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
    if args.slot.strip().lower() == "provider":
        if args.keys:
            raise RolesError("agent_roles: unset provider takes no keys")
        _write_provider(cwd, args.is_global, None)
        print(f"unset provider ({_target(cwd, args.is_global)[0]})")
        return 0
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
    roles.snapshot(cwd, harness)  # first: the hooks classify the launch from it, and invalid settings remove a stale one
    r = roles.resolve(args.slot, cwd, harness)
    if args.json:
        print(json.dumps(r, indent=1))
        return 0
    print(f"{r['slot']} {_fields(r, False)}")
    if r["instructions"]:
        print(f"instructions: {roles.instructions_path(r['slot'], cwd)}")
    for w in r["warnings"]:
        print(f"warn: {w}")
    prov = roles.provider(cwd, harness)
    every = roles.resolve_all(cwd, harness)
    for line in _recheck_lines(prov, every, prov["recheck_days"]) + _price_lines(prov, every):
        print(line)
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
    pr = sub.add_parser("probe")
    pr.add_argument("slot")
    pr.add_argument("--check")
    pr.add_argument("--harness")
    rc = sub.add_parser("recheck")
    rc.add_argument("words", nargs="*")
    rc.add_argument("--now", action="store_true")
    rc.add_argument("--harness")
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
        if args.cmd == "probe":
            return _probe(cwd, args)
        if args.cmd == "recheck":
            return _recheck(cwd, args)
        return _resolve(cwd, args)
    except RolesError as e:
        print(e, file=sys.stderr)
        return 2
    except ValueError as e:  # providers.ProviderError is a ValueError
        if type(e).__name__ != "ProviderError":
            raise
        print(f"agent_roles: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
