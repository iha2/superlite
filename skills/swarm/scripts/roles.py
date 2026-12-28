"""Agent roles registry: slots, defaults, layered settings, validation, resolve, snapshot. Stdlib only.

Layers per field, highest first: env SUPERLITE_AGENT_ROLES (json file) > project .superlite/agents.json >
global preferences.json key `agents` > default.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_specs  # noqa: E402
import base  # noqa: E402
import state  # noqa: E402

ENV = "SUPERLITE_AGENT_ROLES"
SLOTS = ("orchestrate", "implement.mechanical", "implement.standard", "fix.tier1", "fix.tier2", "fix.tier3",
         "review", "final_review", "research")
FIELDS = ("agent", "model", "effort", "instructions")
MODELS = ("haiku", "sonnet", "opus")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_INSTRUCTIONS = 2000
# Harness built-in agent types the hooks exempt or treat specially (hooks/_edits): never a role's agent
HOOK_EXEMPT = frozenset({"Explore", "explore", "Plan", "claude-code-guide", "cursor-guide", "general-purpose",
                         "generalPurpose"})
HARNESSES = ("claude-code", "codex", "cursor", "gemini", "hermes", "muse", "antigravity", "pi", "opencode", "kimi")
PROVIDER_KEYS = ("name", "base_url", "api_key_env", "recheck_days")
RECHECK_DAYS = 30
SUBAGENT_DEFAULTS = {"model": "sonnet", "effort": "medium"}


def _d(agent, model, effort):
    return {"agent": agent, "model": model, "effort": effort, "instructions": ""}


DEFAULTS = {
    "orchestrate": _d("main", "", ""),
    "implement.mechanical": _d("superlite:implementer-haiku", "haiku", "high"),
    "implement.standard": _d("superlite:implementer", "sonnet", "medium"),
    "fix.tier1": _d("superlite:fixer-sonnet", "sonnet", "medium"),
    "fix.tier2": _d("superlite:fixer-sonnet-high", "sonnet", "high"),
    "fix.tier3": _d("superlite:fixer-opus", "opus", "high"),
    "review": _d("superlite:package-reviewer", "sonnet", "medium"),
    "final_review": _d("superlite:final-reviewer", "opus", "high"),
    "research": _d("superlite:researcher", "sonnet", "medium"),
}
_IMPL = frozenset({"Read", "Edit", "Write", "Bash"})
REQUIRED_TOOLS = {
    "orchestrate": frozenset({"Agent", "SendMessage", "Skill", "Read", "Write", "Edit", "Bash"}),
    "implement.mechanical": _IMPL, "implement.standard": _IMPL,
    "fix.tier1": _IMPL, "fix.tier2": _IMPL, "fix.tier3": _IMPL, "review": _IMPL,
    "research": frozenset({"Read", "Bash", "WebSearch", "WebFetch"}),
    "final_review": frozenset({"Read"}),
}
ALLOWED_ONLY = {"final_review": frozenset({"Read", "Grep", "Glob"})}

_ALIASES = {"orchestrator": "orchestrate"}
for _s, _v in DEFAULTS.items():
    if _v["agent"] != "main":
        _ALIASES[_v["agent"].split(":")[-1]] = _s
        _ALIASES[_v["agent"]] = _s

# harness -> (model, effort levels or None, agent types, nested subagents); Claude Code launches agent types only
_TYPES_ONLY = {"claude-code"}
_CAPS = {
    "claude-code": (True, EFFORTS, True, True),
    "codex": (True, ("low", "medium", "high"), False, True),
    "cursor": (True, (), True, False),
    "opencode": (True, (), False, False),
    "pi": (True, ("low", "medium", "high"), False, False),
}


def project_path(cwd: Path) -> Path:
    """The project settings file: `.superlite/agents.json` of the main checkout (hub), so every session and
    linked worktree of the repo reads the same file; outside git, the cwd's run folder."""
    try:
        return state.run_dir(state.hub_root(Path(cwd))) / "agents.json"
    except (base.GitError, OSError, ValueError, IndexError):
        return state.path(Path(cwd), "agents.json")


class RolesError(ValueError):
    """Invalid agent-role setting. The message starts with `agent_roles: ` and names the origin, slot.field, bad value and allowed values."""


def normalise_slot(name: str) -> str:
    n = str(name).strip()
    if n in SLOTS:
        return n
    if n in _ALIASES:
        return _ALIASES[n]
    raise RolesError(f"agent_roles: unknown slot \"{name}\". Slots: {', '.join(SLOTS)}. Aliases: {', '.join(sorted(_ALIASES))}")


def _read(path: Path, label: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise
    except (OSError, ValueError) as e:
        raise RolesError(f"agent_roles: {label} is not readable json ({e})") from None
    if not isinstance(data, dict):
        raise RolesError(f"agent_roles: {label} must be a json object")
    return data


def _validate(label: str, raw, profile: dict | None = None, base_url: str | None = None, source: str = "") -> dict:
    """Normalised {slot: {field: value}} from one file's `agents` value, or RolesError. With a provider `profile`
    each model must also be one that profile accepts; `source` is where that provider came from (for the error)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RolesError(f"agent_roles: {label} key \"agents\" must be an object of slots")
    out: dict = {}
    for key, fields in raw.items():
        try:
            slot = normalise_slot(key)
        except RolesError:
            raise RolesError(f"agent_roles: {label} unknown slot \"{key}\". Allowed: {', '.join(SLOTS)}") from None
        if not isinstance(fields, dict):
            raise RolesError(f"agent_roles: {label} {slot} must be an object of fields ({', '.join(FIELDS)})")
        for f, v in fields.items():
            if f == "tools":
                raise RolesError(f"agent_roles: {label} {slot}.tools: there is no tools setting; "
                                 "the agent definition owns its tools")
            if f not in FIELDS:
                raise RolesError(f"agent_roles: {label} {slot}.{f} is not a setting. Allowed: {', '.join(FIELDS)}")
            _check_value(label, slot, f, v)
            if f == "model" and profile is not None:
                note = f" ({_prov_note(profile['name'], source)})" if source else ""
                _model_for(profile, v, base_url, f"agent_roles: {label} {slot}.model = {v!r}{note}", slot)
            out.setdefault(slot, {})[f] = v
    return out


def _check_value(label: str, slot: str, f: str, v) -> None:
    where = f"agent_roles: {label} {slot}.{f}"
    if f == "model" and (not isinstance(v, str) or not v or not v.isascii() or not v.isprintable()
                         or any(c.isspace() for c in v)):
        raise RolesError(f"{where} = {v!r} is not allowed. Allowed: a size (small, mid, large), an alias "
                         f"({', '.join(MODELS)}) or a model id (printable ASCII, no spaces)")
    if f == "effort" and v not in EFFORTS:
        raise RolesError(f"{where} = {v!r} is not allowed. Allowed: {', '.join(EFFORTS)}")
    if f == "agent":
        if not isinstance(v, str) or not v.strip():
            raise RolesError(f"{where} = {v!r} must be an agent type or a path ending .md")
        if not v.isascii() or any(c in v for c in '"\\') or not v.isprintable() or any(c.isspace() for c in v):
            raise RolesError(f"{where} = {v!r} must be printable ASCII without spaces, quotes or backslashes "
                             "(the hook guards match agent types byte for byte)")
        if v in HOOK_EXEMPT:
            raise RolesError(f"{where} = {v!r} is a harness built-in the hook guards exempt; use a superlite agent "
                             "or your own agent type")
        if v == "main" and slot != "orchestrate":
            raise RolesError(f"{where} = \"main\" is for orchestrate only")
    if f == "instructions":
        if not isinstance(v, str):
            raise RolesError(f"{where} must be a string")
        if len(v) > MAX_INSTRUCTIONS:
            raise RolesError(f"{where} has {len(v)} chars; the maximum is {MAX_INSTRUCTIONS}")
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            raise RolesError(f"{where} is not valid UTF-8 text (a lone surrogate such as \\ud800)") from None


def _prov_note(name: str, source: str) -> str:
    return f"provider {name} is the harness default" if source == "harness" else f"provider {name} ({source} config)"


def _model_for(profile: dict, value: str, base_url: str | None, where: str, slot: str) -> str:
    import providers  # lazy
    try:
        return providers.model_id(profile, value, base_url)
    except providers.ProviderError as e:
        raise RolesError(f"{where}: {e}: superlite-cli agent_roles set {slot} model=<size> or unset {slot} model") from None


def _host(url) -> str:
    try:
        return (urlparse(url).hostname or "").lower() if isinstance(url, str) else ""
    except ValueError:
        return ""


def key_applies(profile: dict, url: str | None, explicit: bool = False) -> bool:
    """Whether the profile's api key may be sent to `url`: only to the profile's own hosts (its shipped models_url,
    base_url and price_list_url), or to any host when `explicit` (see `key_explicit`: base_url and api_key_env both
    came from the user's own global or env settings, never from a project file). Never to localhost or other hosts."""
    own = {_host(profile.get(k)) for k in ("models_url", "base_url", "price_list_url")} - {""}
    return explicit or _host(url) in own


KEY_TRUSTED = ("env", "global")  # the user's own machine settings; a project file is never trusted with a key


def key_explicit(prov: dict) -> bool:
    """True when base_url AND api_key_env both come from the env layer or the global preferences: only then may
    the key go to a host that is not the profile's own."""
    src = prov.get("sources") or {}
    return bool(prov.get("api_key_env")) and src.get("api_key_env") in KEY_TRUSTED and src.get("base_url") in KEY_TRUSTED


def key_note(prov: dict) -> str:
    """The status line saying a settings file's api_key_env is not sent to the effective host, else ''."""
    import prices  # lazy
    import providers
    if (prov.get("sources") or {}).get("api_key_env", "profile") in ("profile", "default") or not prov.get("api_key_env"):
        return ""
    prof = prices.keyed_profile(providers.load(prov["name"]), prov)
    url = prov.get("base_url") or prof.get("models_url")
    if not _host(url) or key_applies(prof, url, bool(prof.get("api_key_explicit"))):
        return ""
    return (f"api_key_env ignored for {_host(url)}: set base_url and api_key_env in your global settings "
            "to send a key there")


def _check_provider(label: str, raw) -> dict:
    """The validated `provider` object of one file ({} when absent), or RolesError."""
    import providers  # lazy
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RolesError(f"agent_roles: {label} key \"provider\" must be an object ({', '.join(PROVIDER_KEYS)})")
    out = {}
    for k, v in raw.items():
        where = f"agent_roles: {label} provider.{k}"
        if k not in PROVIDER_KEYS:
            raise RolesError(f"{where} is not a setting. Allowed: {', '.join(PROVIDER_KEYS)}")
        if v is None:
            continue
        if k == "name" and v not in providers.names():
            raise RolesError(f"{where} = {v!r} is not allowed. Allowed: {', '.join(providers.names())}")
        if k == "recheck_days" and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 365):
            raise RolesError(f"{where} = {v!r} must be a whole number of days from 1 to 365")
        if k == "base_url" and (not isinstance(v, str) or not re.fullmatch(r"https?://\S+", v)):
            raise RolesError(f"{where} = {v!r} must be an http(s) url without spaces")
        if k == "api_key_env" and (not isinstance(v, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v)):
            raise RolesError(f"{where} = {v!r} must be an environment variable name")
        out[k] = v
    return out


def _provider_layers(cwd: Path, skip: str | None = None, replace: tuple | None = None) -> list[tuple[str, dict]]:
    """[(origin, provider object)] highest priority first (env, project, global); absent files give {}.
    `replace` = (origin, object) stands in for that file's provider (a would-be setting, already validated)."""
    spots = []
    env = os.environ.get(ENV, "").strip()
    if env:
        spots.append(("env", Path(env), f"env {env}"))
    spots.append(("project", project_path(Path(cwd)), f"project {state.DIR_NAME}/agents.json"))
    g = agent_specs.preferences_path()
    spots.append(("global", g, f"global {g}"))
    out = []
    for origin, p, label in spots:
        if origin == skip or (replace and origin == replace[0]):
            out.append((origin, {} if origin == skip else replace[1]))
            continue
        try:
            out.append((origin, _check_provider(label, _read(p, label).get("provider"))))
        except FileNotFoundError:
            out.append((origin, {}))
    return out


def provider(cwd: Path, harness: str = "claude-code", *, _skip: str | None = None) -> dict:
    return provider_replacing(cwd, harness, _skip=_skip)


def provider_replacing(cwd: Path, harness: str = "claude-code", replace: tuple | None = None, *,
                       _skip: str | None = None) -> dict:
    """The effective provider setting {name, base_url, api_key_env, recheck_days, sources}, per field env >
    project > global > default (name: the harness profile; base_url, api_key_env: the profile's; recheck_days 30).
    `sources` names each field's origin: env, project, global, harness (name), profile or default.
    `replace` = (origin, provider object) stands in for that file's provider (a would-be setting)."""
    import providers  # lazy
    vals = {}
    src = {}
    for origin, obj in _provider_layers(Path(cwd), _skip, replace):
        for k, v in obj.items():
            if k not in vals:
                vals[k], src[k] = v, origin
    if "name" not in vals:
        vals["name"], src["name"] = providers.for_harness(harness), "harness"
    prof = providers.load(vals["name"])
    for k in ("base_url", "api_key_env"):
        if k not in vals:
            vals[k], src[k] = prof.get(k), "profile" if prof.get(k) else "default"
    if "recheck_days" not in vals:
        vals["recheck_days"], src["recheck_days"] = RECHECK_DAYS, "default"
    return {"name": vals["name"], "base_url": vals["base_url"], "api_key_env": vals["api_key_env"],
            "recheck_days": vals["recheck_days"], "sources": src}


def _explicit_profile(cwd: Path) -> tuple[dict | None, str | None, str]:
    """(profile, base_url, source) of a provider a settings file names, else (None, None, "")."""
    import providers  # lazy
    p = provider(cwd)
    if p["sources"]["name"] == "harness":
        return None, None, ""
    return providers.load(p["name"]), p["base_url"], p["sources"]["name"]


def layers(cwd: Path, *, _skip: str | None = None, _models: bool = True) -> list[tuple[str, Path, dict]]:
    """[(origin, path, {slot: {field: value}})] highest priority first: env (only when set), project, global.
    An absent file gives {}; a corrupt or invalid one raises RolesError. Origin is `env`, `project` or `global`.
    `_skip` names an origin that is neither read nor validated (its agents are {}): the CLI replaces it.
    `_models=False` skips the check of each model against the provider on disk (a would-be provider checks it)."""
    cwd = Path(cwd)
    out = []
    prof, burl, psrc = _explicit_profile(cwd) if _skip is None and _models else (None, None, "")
    env = os.environ.get(ENV, "").strip()
    if env:
        p = Path(env)
        label = f"env {p}"
        try:
            data = _read(p, label)
        except FileNotFoundError:
            raise RolesError(f"agent_roles: {label} does not exist") from None
        out.append(("env", p, _validate(label, data.get("agents"), prof, burl, psrc)))
    out.append(_file_layer("project", project_path(cwd), f"project {state.DIR_NAME}/agents.json", _skip, prof, burl, psrc))
    p = agent_specs.preferences_path()
    out.append(_file_layer("global", p, f"global {p}", _skip, prof, burl, psrc))
    return out


def _file_layer(origin: str, p: Path, label: str, skip: str | None, prof=None, burl=None,
                psrc: str = "") -> tuple[str, Path, dict]:
    if origin == skip:
        return origin, p, {}
    try:
        return origin, p, _validate(label, _read(p, label).get("agents"), prof, burl, psrc)
    except FileNotFoundError:
        return origin, p, {}


def read_raw(origin: str, cwd: Path) -> tuple[Path, dict, dict]:
    """(path, whole json document, its `agents` value unvalidated) of the project or global file; ({}, {}) when
    absent. Slot keys are normalised where they name a slot. A corrupt file raises RolesError (it is never
    overwritten)."""
    p = project_path(Path(cwd)) if origin == "project" else agent_specs.preferences_path()
    label = f"project {state.DIR_NAME}/agents.json" if origin == "project" else f"global {p}"
    try:
        doc = _read(p, label)
    except FileNotFoundError:
        return p, {}, {}
    raw = doc.get("agents")
    if not isinstance(raw, dict):
        return p, doc, {}
    agents: dict = {}
    for k, v in raw.items():
        try:
            k = normalise_slot(k)
        except RolesError:
            pass
        if isinstance(v, dict) and isinstance(agents.get(k), dict):
            agents[k].update(v)  # aliases of one slot merge, the later key winning per field, as in _validate
        else:
            agents[k] = dict(v) if isinstance(v, dict) else v
    return p, doc, agents


def _check_orchestrate(vals: dict, src: dict) -> None:
    """The orchestrate slot with agent main may not set model or effort; a subagent gets the subagent defaults."""
    if vals["agent"] != "main":
        for f, d in SUBAGENT_DEFAULTS.items():
            if src[f] == "default":
                vals[f] = d
        return
    bad = [f for f in ("model", "effort") if src[f] != "default"]
    if bad:
        raise RolesError(f"agent_roles: {src[bad[0]]} config orchestrate.{bad[0]} = {vals[bad[0]]!r} with agent main: "
                         "the main session uses your session model and effort. "
                         "Set orchestrate.agent to a subagent type or unset it")


def _merge(slot: str, cwd: Path, lays=None) -> tuple[dict, dict]:
    vals, src = dict(DEFAULTS[slot]), {f: "default" for f in FIELDS}
    for origin, _p, agents in (layers(cwd) if lays is None else lays):
        for f, v in agents.get(slot, {}).items():
            if src[f] == "default":  # highest layer first: first hit wins per field
                vals[f], src[f] = v, origin
    if slot == "orchestrate":
        _check_orchestrate(vals, src)
    return vals, src


def _warnings(slot: str, vals: dict, src: dict, harness: str) -> list[str]:
    model_ok, efforts, types_ok, nested = _CAPS.get(harness, (False, (), False, False))
    w = []
    if src["model"] != "default" and not model_ok:
        w.append(f"{slot}.model is ignored on {harness} (it cannot set a model per agent)")
    if src["effort"] != "default":
        if harness in ("codex", "pi") and vals["effort"] in ("xhigh", "max"):
            w.append(f"{harness} maps {vals['effort']} to high ({slot}.effort)")
        elif not efforts:
            w.append(f"{slot}.effort is ignored on {harness} (it cannot set effort per agent)")
    agent = vals["agent"]
    if src["agent"] != "default" and agent != "main" and not agent.endswith(".md") and not types_ok:
        w.append(f"{slot}.agent \"{agent}\" is a type name; {harness} only supports agent files, use a path ending .md")
    if src["agent"] != "default" and agent.endswith(".md") and harness in _TYPES_ONLY:
        w.append(f"{slot}.agent \"{agent}\" is a file; {harness} launches agent types only: put it in .claude/agents "
                 "and use its name")
    if slot == "orchestrate" and agent != "main" and not nested:
        w.append(f"orchestrate.agent falls back to the main session on {harness} (no nested subagents)")
    return w


def validate_agents(label: str, raw, profile: dict | None = None, base_url: str | None = None,
                    source: str = "") -> dict:
    """Public: normalised {slot: {field: value}} from an `agents` value, or RolesError. Models are checked
    against `profile` (default: the anthropic profile); `source` is where that provider came from."""
    if profile is None:
        import providers  # lazy
        profile, source = providers.load("anthropic"), "harness"
    return _validate(label, raw, profile, base_url, source)

check_provider = _check_provider  # public: the validated `provider` object of one settings file


def resolve(slot: str, cwd: Path, harness: str = "claude-code", *, _lays=None, _prov: dict | None = None) -> dict:
    slot = normalise_slot(slot)
    cwd = Path(cwd)
    vals, src = _merge(slot, cwd, _lays)
    if vals["agent"] not in (DEFAULTS[slot]["agent"], "main"):
        import agent_tools  # lazy: agent_tools imports roles
        try:
            agent_tools.check(slot, vals["agent"], cwd)
        except RolesError as e:
            raise RolesError(f"{e} [{slot}.agent set in the {src['agent']} config]") from None
    prov = _prov or provider(cwd, harness)
    ids = _ids(slot, vals, src, prov, cwd)
    return {"slot": slot, **vals, "sources": src, "warnings": _warnings(slot, vals, src, harness),
            "provider": prov["name"], **ids}


def _ids(slot: str, vals: dict, src: dict, prov: dict, cwd: Path) -> dict:
    """{model_id, effort_value} of a slot under the provider; a model the profile refuses raises RolesError."""
    import providers  # lazy
    prof = providers.load(prov["name"])
    mid = ""
    if vals.get("model"):
        what = f"{src['model']} config" if src["model"] != "default" else "default model"
        note = _prov_note(prov["name"], prov["sources"]["name"])
        mid = _model_for(prof, vals.get("model"), prov["base_url"],
                         f"agent_roles: {slot}.model = {vals['model']!r} ({what}, {note})", slot)
    ev = providers.effort_value(prof, vals.get("effort")) if vals.get("effort") else None
    return {"model_id": mid, "effort_value": ev}


def resolve_all(cwd: Path, harness: str = "claude-code") -> dict[str, dict]:
    return resolve_all_with(layers(Path(cwd)), cwd, harness)


def resolve_all_with(lays, cwd: Path, harness: str = "claude-code", prov: dict | None = None) -> dict[str, dict]:
    """resolve_all over the given layers [(origin, path, agents)] highest priority first, instead of the files
    on disk (and the would-be provider `prov`, if given). Raises RolesError like resolve_all (also for one agent
    shared by different roles); touches no module state."""
    slots = {s: resolve(s, cwd, harness, _lays=lays, _prov=prov) for s in SLOTS}
    _check_shared(slots, Path(cwd))
    return slots


def _role(slot: str) -> str:
    return slot.split(".")[0]


def canonical(agent: str, cwd: Path | None = None) -> str:
    """A built-in agent's short name (`fixer-sonnet`) as its full type (`superlite:fixer-sonnet`), unless a project
    or user agent of that name exists (Claude Code launches that one); others as given."""
    if ":" in agent or agent.endswith(".md"):
        return agent
    full = f"superlite:{agent}"
    if not any(d["agent"] == full for d in DEFAULTS.values()):
        return agent
    import agent_tools  # lazy: agent_tools imports roles
    has_own = getattr(agent_tools, "has_own", None)
    own = cwd is not None and has_own is not None and has_own(agent, Path(cwd))
    return agent if own else full


def _check_shared(slots: dict, cwd: Path | None = None) -> None:
    """One agent may fill several slots of one role (implement tiers, fix tiers) but not different roles: the
    hook guards classify a launch by its agent type, so a fixer shared with review would lose its tier guard.
    Built-in short names count as their full type."""
    seen: dict[str, str] = {}
    for s, r in slots.items():
        agent = canonical(r["agent"], cwd)
        if agent == "main":
            continue
        first = seen.setdefault(agent, s)
        if _role(first) != _role(s):
            src = r["sources"]["agent"] if r["sources"]["agent"] != "default" else slots[first]["sources"]["agent"]
            raise RolesError(f'agent_roles: {src} config: agent "{agent}" fills both {first} and {s}; one agent may '
                             "serve several tiers of one role, not different roles. Give one of them another agent")


def layers_replacing(cwd: Path, origin: str, agents: dict) -> list[tuple[str, Path, dict]]:
    """The current layers with the `origin` layer's agents replaced by `agents` (already validated)."""
    return [(k, p, agents if k == origin else d) for k, p, d in layers(cwd, _skip=origin)]


def _names(agent: str) -> list[str]:
    short = Path(agent).stem if agent.endswith(".md") else agent.split(":")[-1]
    return [agent] if short == agent else [agent, short]


def _types(cwd: Path, agents: dict | None = None) -> dict[str, str]:
    """{agent type and short name: slot} from each slot's resolved agent (`agents`: {slot: agent}, else merged
    from the files once). Several slots of one role sharing an agent map to the later one (fix.tier3 over
    fix.tier1), so a shared fixer is never ranked low; different roles never share one (`_check_shared`).
    Default agents no slot resolves to any more still map to their default slot."""
    if agents is None:
        lays = layers(Path(cwd))
        agents = {s: _merge(s, cwd, lays)[0]["agent"] for s in SLOTS}
    out: dict[str, str] = {}
    for s in SLOTS:  # exact configured types (and the full form of a built-in short name) first
        a = agents[s]
        for n in ([] if a == "main" else {a, canonical(a, cwd)}):
            out[n] = s
    exact = set(out)
    for s in SLOTS:  # generated short aliases never overwrite an exact type; a later tier wins among themselves
        for n in ([] if agents[s] == "main" else _names(canonical(agents[s], cwd))):
            if n not in exact:
                out[n] = s
    for s in SLOTS:
        for n in ([] if DEFAULTS[s]["agent"] == "main" else _names(DEFAULTS[s]["agent"])):
            out.setdefault(n, s)
    for full, s in list(out.items()):  # a built-in's short name launches the built-in: it keeps that slot
        short = full.split(":")[-1]
        if full.startswith("superlite:") and short not in exact and canonical(short, cwd) == full:
            out[short] = s
    return out


def slot_for_type(agent_type: str, cwd: Path) -> str | None:
    t = _types(Path(cwd))
    return t.get(agent_type) if agent_type else None  # exact: the map already holds the supported short names


def dispatch_suffix(slot: str, cwd: Path, harness: str = "claude-code") -> str:
    """` model=M effort=E` when agent, model or effort is configured, then ` instructions=<file>`; never agent=
    (the caller already writes the resolved agent). Skips the tools check."""
    slot = normalise_slot(slot)
    vals, src = _merge(slot, Path(cwd))
    out = ""
    prov = provider(Path(cwd), harness)
    # a non-Claude harness with no settings still names its profile's model id, so the harness gets the provider defaults
    if (prov["sources"]["name"] != "harness" or prov["name"] != "anthropic"
            or any(src[f] != "default" for f in ("agent", "model", "effort"))):
        ids = _ids(slot, vals, src, prov, Path(cwd))
        out += (f" model={ids['model_id']}" if ids["model_id"] else "") + (f" effort={vals['effort']}" if vals["effort"] else "")
    if vals["instructions"]:
        out += f" instructions={instructions_path(slot, cwd)}"
    return out


def instructions_path(slot: str, cwd: Path) -> str:
    """The slot's instructions file as the snapshot writes it, relative to cwd (posix), so it opens from any
    folder of the checkout, not only its root."""
    import os
    p = state.path(Path(cwd), "agent-roles") / f"{slot}.md"
    return Path(os.path.relpath(p, Path(cwd))).as_posix()


def snapshot(cwd: Path, harness: str = "claude-code") -> Path:
    """Write .superlite/agent-roles.resolved.json and one agent-roles/<slot>.md per slot with instructions
    (stale ones removed). Raises RolesError on invalid settings before writing anything."""
    cwd = Path(cwd)
    out = state.path(cwd, "agent-roles.resolved.json")
    try:
        slots = resolve_all(cwd, harness)
    except RolesError:
        out.unlink(missing_ok=True)  # a stale snapshot would keep the hooks on the old settings
        raise
    folder = state.path(cwd, "agent-roles")
    base.write_json(out, {"slots": slots, "types": _types(cwd, {s: r["agent"] for s, r in slots.items()})})
    want = {s: r["instructions"] for s, r in slots.items() if r["instructions"]}
    if want:
        folder.mkdir(parents=True, exist_ok=True)
    if folder.is_dir():
        for f in folder.glob("*.md"):
            if f.stem not in want:
                f.unlink(missing_ok=True)
    for s, text in want.items():
        with open(folder / f"{s}.md", "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    return out
