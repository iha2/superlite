#!/usr/bin/env python3
"""Required-tools guard for agent roles: does a custom agent definition carry the tools its slot needs?

    agent_tools.check(slot, agent, cwd)   raises roles.RolesError, or returns None when the agent is fit

An agent definition is a Markdown file with `---` frontmatter. `tools:` is a comma list, an inline [list]
or a YAML list; no `tools:` line means all tools minus `disallowedTools:`. Native names of other harnesses (Pi's lowercase
`read`, `edit`, `bash`, `grep`, `find`, `ls`; `Task`) map to the canonical Claude names before any check.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

REPO_AGENTS = Path(__file__).resolve().parents[3] / "agents"
ALL_HINT = "all tools"


def _config_dir() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".claude"


def _checkout_root(cwd: Path) -> Path:
    """The checkout holding cwd (Claude Code reads project agents from its root), else cwd itself."""
    import base
    import state
    try:
        return state.run_dir(Path(cwd)).parent
    except (base.GitError, OSError):  # outside git or without git: the cwd
        return Path(cwd)


def _dirs(cwd: Path) -> list[Path]:
    return [_checkout_root(cwd) / ".claude" / "agents", _config_dir() / "agents"]


def user_dirs(cwd: Path) -> list[Path]:
    """The project and user agent folders, which Claude Code searches for an unqualified agent name."""
    return _dirs(cwd)


def _declared_name(f: Path) -> str | None:
    """The frontmatter `name:` of an agent file (Claude Code dispatches by it), None when it has none."""
    for ln in _frontmatter(f):
        kv = _key_line(ln)
        if kv and kv[0] == "name":
            return _uncomment(kv[1]).strip().strip("'\"")
    return None


def _is_named(f: Path, name: str) -> bool:
    """Whether f declares `name`. An unreadable file (a dangling symlink, no permission) matches by its file name
    only, so an unrelated broken file never breaks a lookup; the agent being checked still reports it."""
    try:
        declared = _declared_name(f)
    except ValueError:  # roles.RolesError: unreadable
        return f.stem == name
    return declared == name if declared is not None else f.stem == name


def _md_files(d: Path, max_depth: int = 4, max_files: int = 2000) -> list[Path]:
    """`*.md` under d, subfolders included (Claude Code reads them), bounded and without following symlinks."""
    out: list[Path] = []
    base = len(d.parts)
    for dirpath, dirnames, files in os.walk(d, followlinks=False):
        dirnames.sort()
        if len(Path(dirpath).parts) - base >= max_depth:
            dirnames[:] = []
        out += [Path(dirpath) / f for f in sorted(files) if f.endswith(".md")]
        if len(out) >= max_files:
            break
    return out


def named_in(d: Path, name: str) -> list[Path]:
    """The agent files in folder d that declare `name` (by frontmatter name:, else file stem)."""
    return [f for f in _md_files(d) if _is_named(f, name)] if d.is_dir() else []


def has_own(name: str, cwd: Path) -> bool:
    """A project or user agent declares `name` (it then wins over a built-in of the same short name)."""
    return any(named_in(d, name) for d in _dirs(cwd))


def _plugin_hits(root: Path, name: str, max_dirs: int = 20000, max_depth: int = 8) -> list[Path]:
    """Sorted agent files in `**/agents/` under root that declare `name`; symlinks are not followed and the walk is
    bounded."""
    hits: list[Path] = []
    seen = 0
    base = len(root.parts)
    for dirpath, dirnames, files in os.walk(root, followlinks=False):
        seen += 1
        d = Path(dirpath)
        if seen > max_dirs or len(d.parts) - base >= max_depth:
            dirnames[:] = []
        if d.name == "agents":
            hits += [d / f for f in files if f.endswith(".md") and _is_named(d / f, name)]
        dirnames.sort()
        if seen > max_dirs:
            break
    return sorted(hits)


def _is_default_short(name: str) -> bool:
    import roles  # lazy: roles imports this module
    return any(d["agent"] == f"superlite:{name}" for d in roles.DEFAULTS.values())


def find_definition(agent: str, cwd: Path) -> tuple[Path | None, list[Path]]:
    """The definition file of `agent` and the places searched. A name ending .md is a path from cwd."""
    cwd = Path(cwd)
    if agent.endswith(".md"):
        p = Path(agent).expanduser()
        p = p if p.is_absolute() else cwd / p
        return (p if p.is_file() else None), [p]
    plugin, _, name = agent.rpartition(":")
    own = not plugin and has_own(name, cwd)
    if not plugin and not own and (REPO_AGENTS / f"{name}.md").is_file() and _is_default_short(name):
        plugin = "superlite"  # a default agent's short name, with no project/user agent of that name
    searched: list[Path] = []
    if plugin == "superlite":
        searched.append(REPO_AGENTS)
        if (REPO_AGENTS / f"{name}.md").is_file():
            return REPO_AGENTS / f"{name}.md", searched
    if not plugin:  # project and user agents are unqualified; a plugin:name never resolves to them
        for d in _dirs(cwd):  # project beats user, as in Claude Code
            searched.append(d)
            hits = named_in(d, name)
            if len(hits) > 1:
                import roles  # lazy: roles imports this module
                raise roles.RolesError(f'agent_roles: agent "{name}" is ambiguous: {", ".join(map(str, hits))} all '
                                       "declare that name. Keep one or rename the others")
            if hits:
                return hits[0], searched
    plugins = _config_dir() / "plugins"
    installed = _installed_paths(plugin, cwd) if plugin else []
    if installed:  # the installation Claude Code launches, not whichever version the cache holds first
        searched += [p / "agents" for p in installed]
        hits = [f for p in installed for f in named_in(p / "agents", name)]
        return (hits[0] if hits else None), searched
    searched.append(plugins)
    hits = _plugin_hits(plugins, name) if plugins.is_dir() else []
    if plugin:  # only definitions inside the named plugin
        hits = [p for p in hits if plugin in p.parts]
    return (hits[0] if hits else None), searched


def _installed_paths(plugin: str, cwd: Path) -> list[Path]:
    """installPath of each installation of `plugin` in scope for cwd (installed_plugins.json, key `plugin@market`):
    project-scoped ones containing cwd first, then user-wide; [] when the file is missing or unreadable."""
    import json
    try:
        data = json.loads((_config_dir() / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    plugins = data.get("plugins", data) if isinstance(data, dict) else {}
    here = _checkout_root(cwd).resolve()
    project, user = [], []
    for key, val in (plugins.items() if isinstance(plugins, dict) else []):
        if str(key).split("@")[0] != plugin:
            continue
        for e in (val if isinstance(val, list) else [val]):
            if not isinstance(e, dict) or not e.get("installPath"):
                continue
            pp = e.get("projectPath")
            if e.get("scope", "user") == "user":
                user.append(Path(e["installPath"]))
            elif pp and (here == Path(pp).resolve() or Path(pp).resolve() in here.parents):
                project.append(Path(e["installPath"]))
    return project + user


def _frontmatter(path: Path) -> list[str]:
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as e:
        import roles  # lazy: roles imports this module
        raise roles.RolesError(f"agent_roles: cannot read the agent definition {path} ({e.strerror or e})") from None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    out = []
    for ln in lines[1:]:
        if ln.rstrip() == "---":  # only an unindented delimiter closes it; an indented one is block content
            break
        out.append(ln)
    return out


def _unsupported(path: Path) -> str:
    """The first frontmatter construct this guard cannot read for sure, "" when none: a top-level line that is not
    a plain `key: value` (an escaped key, say), or a tools/disallowedTools value that is an unfinished `[` list, a
    block scalar, an anchor or an alias. The guard refuses those rather than guess."""
    fm = _frontmatter(path)
    first = next((ln for ln in fm if ln.strip() and not ln.lstrip().startswith("#")), "")
    if first[:1].isspace():
        return first.strip()[:60]  # indented root keys: not read as top-level here
    seen: set = set()
    for i, ln in enumerate(fm):
        if not ln.strip() or ln[0].isspace() or ln.lstrip().startswith(("#", "- ")):
            continue
        kv = _key_line(ln)
        if not kv:
            return ln.strip()[:60]
        if kv[0] in seen:
            return f"{kv[0]}: (declared twice)"  # which declaration a loader keeps is not ours to guess
        seen.add(kv[0])
        key, val = kv[0], _uncomment(kv[1]).strip()
        if key in ("tools", "disallowedTools") and _odd_tools_value(val, fm[i + 1:]):
            return f"{key}: {val}"[:60]
    return ""


def _odd_tools_value(val: str, rest: list[str]) -> bool:
    """A tools value read from its first line alone would be wrong: an unfinished `[` list or quote, a block
    scalar, anchor, alias or mapping, or an inline value continued on an indented next line."""
    if (val.startswith("[") and not val.endswith("]")) or val[:1] in ("|", ">", "&", "*", "{"):
        return True
    if val[:1] in ("'", '"') and (len(val) < 2 or val[-1] != val[0]):
        return True
    nxt = next((r for r in rest if r.strip()), "")
    return bool(val) and nxt[:1].isspace() and not nxt.lstrip().startswith("#")


def _uncomment(text: str) -> str:
    """`text` without a YAML comment: a `#` at the start or after whitespace, outside quotes."""
    quote = ""
    for i, ch in enumerate(text):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1].isspace()):
            return text[:i].rstrip()
    return text


def _list_items(fm: list[str], start: int) -> list[str]:
    """The `- item` lines of a YAML list after frontmatter line `start`; a comment or blank line is skipped."""
    items: list[str] = []
    for nxt in fm[start:]:
        s = _uncomment(nxt).strip()
        if s.startswith("- "):
            items.append(s[2:].strip())
        elif s and not s.startswith("#"):
            break
    return items


def _inline_items(val: str) -> list[str]:
    val = _uncomment(val).strip().strip("'\"").strip("[]")
    return re.findall(r"[^,\s(]+(?:\([^)]*\))?", val)


_KEY = re.compile(r"""^(["']?)([A-Za-z_][\w-]*)\1\s*:\s*(.*?)\s*$""")  # a top-level key, bare or quoted


def _key_line(ln: str) -> tuple[str, str] | None:
    """(key, value) of a top-level frontmatter line (`key:` or `"key":`; keys are case-sensitive), else None."""
    m = _KEY.match(ln)
    return (m.group(2), m.group(3)) if m else None


def _field(path: Path, key: str) -> list[str] | None:
    """Raw tool names of a frontmatter key, or None when the key is absent."""
    fm = _frontmatter(path)
    for i, ln in enumerate(fm):
        kv = _key_line(ln)
        if not kv or kv[0] != key:
            continue
        val = _uncomment(kv[1])
        items = _inline_items(val) if val else _list_items(fm, i + 1)
        return [_norm(x) for x in items if _norm(x)]
    return None


# Native tool names of other harnesses (Pi's lowercase read/edit/write/bash and read-only grep/find/ls, among
# them), by lower-case spelling, to the canonical Claude name every capability check uses. Unknown names stay.
CANONICAL_TOOLS = {
    "read": "Read", "edit": "Edit", "write": "Write", "bash": "Bash", "grep": "Grep", "glob": "Glob",
    "find": "Glob", "ls": "Glob", "websearch": "WebSearch", "web_search": "WebSearch",
    "webfetch": "WebFetch", "web_fetch": "WebFetch", "task": "Agent", "agent": "Agent",
    "sendmessage": "SendMessage", "send_message": "SendMessage", "skill": "Skill",
    # Gemini CLI (gemini-tools.md)
    "read_file": "Read", "read_many_files": "Read", "write_file": "Write", "replace": "Edit",
    "run_shell_command": "Bash", "grep_search": "Grep", "list_directory": "Glob",
    "google_web_search": "WebSearch", "activate_skill": "Skill", "invoke_agent": "Agent",
    # Kimi Code (.kimi-plugin/plugin.json): FetchURL; Hermes and Muse (hermes-tools.md, muse-tools.md)
    "fetchurl": "WebFetch", "edit_file": "Edit", "patch": "Edit", "terminal": "Bash",
    "search_files": "Grep", "web_extract": "WebFetch", "skill_view": "Skill",
}


def _norm(tool: str) -> str:
    """A tool name as the file wrote it, without quotes or an argument pattern: `Bash(git *)` -> `Bash`."""
    return re.sub(r"\(.*$", "", tool.strip().strip("'\""))


def canonical(tool: str) -> str:
    """The canonical name of a native tool name (`read` -> `Read`, `find` -> `Glob`, `Task` -> `Agent`)."""
    return CANONICAL_TOOLS.get(tool.lower(), tool)


def _named(tools: list[str]) -> str:
    """Tool names as written, each followed by its canonical name where that differs: `read (Read), Bash`."""
    return ", ".join(t if canonical(t) == t else f"{t} ({canonical(t)})" for t in sorted(set(tools)))


def _write_capable_keys(path: Path) -> str:
    """The first frontmatter key, bare or quoted, that is not proven harmless for a read-only agent: anything outside
    READ_ONLY_KEYS, such as `memory:` other than none (it adds Write and Edit), `mcpServers:` or `hooks:` (its
    commands run whatever the tools allow); "" when none."""
    for ln in _frontmatter(path):
        kv = _key_line(ln)
        if not kv:
            if ln.strip() and not ln[0].isspace() and not ln.lstrip().startswith(("#", "- ")):
                return ln.strip()[:60]  # a top-level line this guard cannot read (e.g. an escaped key): refused
            continue
        key, val = kv[0], _uncomment(kv[1]).strip().strip("'\"")
        if key not in READ_ONLY_KEYS and not (key == "memory" and val == "none"):  # only an explicit none
            return f"{key}: {val}".rstrip(": ")  # unknown keys cannot be proven harmless
    return ""


# Frontmatter keys a read-only (final_review) definition may carry; any other key is refused there.
READ_ONLY_KEYS = frozenset({"name", "description", "tools", "disallowedTools", "model", "effort", "color"})


def parse_tools(path: Path) -> frozenset | None:
    """The `tools:` of a definition as a frozenset of canonical names, None when it has no tools line."""
    t = _field(path, "tools")
    return None if t is None else frozenset(map(canonical, t))


def check(slot: str, agent: str, cwd: Path) -> None:
    import roles  # lazy: roles imports this module

    err = roles.RolesError
    found, searched = find_definition(agent, cwd)
    if found is None:
        where = ", ".join(str(d) for d in searched)
        raise err(f'agent_roles: cannot check the tools of "{agent}": no definition in {where}. '
                  f"Create it there or run: superlite-cli agent_roles unset {slot} agent")
    fix = f"superlite-cli agent_roles unset {slot} agent"
    odd = _unsupported(found)
    if odd:
        raise err(f'agent_roles: {slot}.agent "{agent}": cannot read `{odd}` in {found} for sure. Write each '
                  f"frontmatter key as a plain `key: value` line and tools as `tools: Read, Grep` or a `- item` list, or run: {fix}")
    written = _field(found, "tools")
    tools = None if written is None else frozenset(map(canonical, written))
    written_denied = _field(found, "disallowedTools") or []
    denied = frozenset(map(canonical, written_denied))
    escaped = sorted(t for t in [*(written or []), *written_denied] if "\\" in t or t.startswith(("*", "&")))
    if escaped:  # YAML escapes, anchors and aliases are not resolved here: refuse rather than misread a tool name
        raise err(f'agent_roles: {slot}.agent "{agent}": cannot read the escaped tool name {escaped[0]!r} in {found} '
                  f"for sure. Write tool names plainly, or run: {fix}")
    shown = f"{found}: tools: {_named(written)}" if written is not None else f"{found}: no tools line"
    if slot == "final_review":
        ro = roles.ALLOWED_ONLY[slot]
        writes = _write_capable_keys(found)
        if writes:
            known = writes.split(":")[0] in ("memory", "mcpServers", "hooks")
            why = "gives it write access" if known else \
                f"is not an allowed key here (allowed: {', '.join(sorted(READ_ONLY_KEYS))}, memory: none)"
            raise err(f'agent_roles: {slot}.agent "{agent}" is not read-only: {writes} {why} '
                      f"(from {found}). Remove it or run: {fix}")
        if tools is None:
            raise err(f'agent_roles: {slot}.agent "{agent}" is not read-only: it has no tools line, so it has '
                      f"all tools (from {shown}). Add `tools: Read, Grep, Glob` or run: {fix}")
        extra = [t for t in written if canonical(t) not in ro]
        if extra:
            raise err(f'agent_roles: {slot}.agent "{agent}" is not read-only: it allows {_named(extra)} '
                      f"(from {shown}). Only {', '.join(sorted(ro))} are allowed. Edit that file or run: {fix}")
        need = roles.REQUIRED_TOOLS[slot]
        missing = sorted((need - tools) | (need & denied))
    else:
        need = roles.REQUIRED_TOOLS[slot]
        missing = sorted((need & denied) if tools is None else (need - tools) | (need & denied))
    if missing:
        raise err(f'agent_roles: {slot}.agent "{agent}" lacks tools its role needs: {", ".join(missing)} '
                  f"(from {shown}). Add them to that file or run: {fix}")
