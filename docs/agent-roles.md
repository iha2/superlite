# Agent roles

Each job in a run is a **slot**. A slot resolves to an agent, a model, an effort and optional extra instructions. The defaults are today's agents; you can override any field globally or per project.

## Slots and defaults

| Slot | Agent | Model | Effort |
|---|---|---|---|
| `orchestrate` | `main` (the main session) | | |
| `implement.mechanical` | `superlite:implementer-haiku` | haiku | high |
| `implement.standard` | `superlite:implementer` | sonnet | medium |
| `fix.tier1` | `superlite:fixer-sonnet` | sonnet | medium |
| `fix.tier2` | `superlite:fixer-sonnet-high` | sonnet | high |
| `fix.tier3` | `superlite:fixer-opus` | opus | high |
| `review` | `superlite:package-reviewer` | sonnet | medium |
| `final_review` | `superlite:final-reviewer` | opus | high |
| `research` | `superlite:researcher` | sonnet | medium |

If `orchestrate.agent` is not `main`, the subagent defaults to sonnet, medium.

## Fields

- `agent`: an agent type, `main` (orchestrate only), or a path ending `.md`. Agent values are printable ASCII without quotes or backslashes (the hook guards match them byte for byte). Harness built-ins the hook guards exempt (`Explore`, `Plan`, `general-purpose`, `claude-code-guide`, `cursor-guide`) are refused.
- `model`: `haiku`, `sonnet` or `opus`.
- `effort`: `low`, `medium`, `high`, `xhigh` or `max`.
- `instructions`: text appended to the brief, at most 2000 characters, valid UTF-8. An empty value (`instructions=`) overrides and switches off instructions inherited from a lower layer; `unset` removes the field.

There is no `tools` field; any other key is an error.

## Layers

Per field, highest first:

1. env `SUPERLITE_AGENT_ROLES`: path to a json file
2. project `.superlite/agents.json` in the main checkout (shared by every session and linked worktree of the repo; never moved with run state)
3. global `preferences.json`, key `agents`
4. the default

File shape: `{"agents": {"<slot>": {"model": "opus"}}}`. In `preferences.json` the same `{"agents": {...}}` object sits beside the other keys.

## CLI

```
superlite-cli agent_roles status|check|snapshot [--harness H]
superlite-cli agent_roles set <slot> key=value... [--global]
superlite-cli agent_roles unset <slot> [key...] [--global]
superlite-cli agent_roles resolve <slot> [--harness H] [--json]
```

Slot aliases are accepted: each default agent's short and full name (`fixer-opus` or `superlite:fixer-opus` for `fix.tier3`) and `orchestrator` for `orchestrate`. One agent may fill several tiers of one role (for example `fix.tier1` and `fix.tier3`; the hooks rank it by the highest), but not slots of different roles: the hook guards classify a launch by its agent type, so `check`, `set` and dispatch refuse that. Before dispatching, the flow runs `resolve`, uses its agent, passes model and effort when you set either or replaced the agent (then both resolved values, so a swapped-in agent runs on its tier's model, as `dispatch` prints them), and neither for the default agent with no override, pastes its instructions file at the end of the brief, and heeds `warn:` lines. With no settings, `resolve` returns the defaults and nothing changes.

## Required tools

A replacement agent must have the tools its role needs.

| Slot | Needs |
|---|---|
| `orchestrate` | Agent, SendMessage, Skill, Read, Write, Edit, Bash |
| `implement.*`, `fix.*`, `review` | Read, Edit, Write, Bash |
| `research` | Read, Bash, WebSearch, WebFetch |
| `final_review` | Read; allows only Read, Grep, Glob |

Tool names are matched after mapping native names to the canonical ones, case-insensitively, in `tools:` and `disallowedTools:` (inline or list form), so a Pi worker declaring `read, edit, write, bash` passes the same checks as one declaring `Read, Edit, Write, Bash`:

| Written | Canonical |
|---|---|
| `read`, `edit`, `write`, `bash`, `grep`, `glob` | `Read`, `Edit`, `Write`, `Bash`, `Grep`, `Glob` |
| `find`, `ls` | `Glob` |
| `websearch` or `web_search`; `webfetch` or `web_fetch` | `WebSearch`; `WebFetch` |
| `task`, `agent` (and `Task`) | `Agent` |
| `sendmessage` or `send_message`; `skill` | `SendMessage`; `Skill` |
| Gemini CLI: `read_file`, `read_many_files`; `write_file`; `replace`; `run_shell_command` | `Read`; `Write`; `Edit`; `Bash` |
| Gemini CLI: `grep_search`; `list_directory`; `google_web_search`; `activate_skill`; `invoke_agent` | `Grep`; `Glob`; `WebSearch`; `Skill`; `Agent` |
| Kimi Code: `FetchURL` | `WebFetch` |
| Hermes and Muse: `edit_file`, `patch`; `terminal`; `search_files`; `web_extract`; `skill_view` | `Edit`; `Bash`; `Grep`; `WebFetch`; `Skill` |

An unknown name stays as written, so for `final_review` it counts as outside Read, Grep, Glob: a Pi reviewer with `read, grep, find` passes, one with `bash` is refused. Messages show each name as the file wrote it, with the canonical name in brackets where it differs. A definition with no `tools:` line has all tools, which fails `final_review`. A replacement `final_review` may carry only the frontmatter keys `name`, `description`, `tools`, `disallowedTools`, `model`, `effort`, `color` and `memory: none` (bare or quoted); any other key, such as `memory: project`, `mcpServers:` or `hooks:`, fails it. A definition the guard cannot read for sure (a top-level line that is not a plain `key: value`, or a `tools:` value that is an unfinished `[` list or a block scalar) is refused for every role. Project and user agents are found by their frontmatter `name:` (subfolders included, project first); two files declaring one name in the same folder tree is an error.

## Errors

Every error starts with `agent_roles: `, names where the value came from, and exits 2. For example:

```
agent_roles: review.agent "strict" lacks tools its role needs: Bash, Edit, Write (from <path>: tools: Grep, Read). Add them to that file or run: superlite-cli agent_roles unset review agent
```

A warning (a string starting `warn:`) is never an error.

## Harnesses

Harness ids: `claude-code codex cursor gemini hermes muse antigravity pi opencode kimi`, from `--harness`, else `$SUPERLITE_HOST`, else `claude-code`.

| Harness | model | effort | agent | orchestrate |
|---|---|---|---|---|
| claude-code | yes | yes | types (a path warns) | nested subagent |
| codex | yes | low, medium, high | paths | nested subagent |
| cursor | yes | no | agent types | main session |
| opencode | yes | no | paths | main session |
| pi | yes | low, medium, high (xhigh and max map to high) | paths | main session |
| gemini, hermes, muse, antigravity, kimi | no | no | paths | main session |

`instructions` apply everywhere. A configured orchestrator on Claude Code is dispatched with the plan after approval and relays its `Ruling:` lines. The hook guards (batch, question, fixer tier, coordinator-must-not-edit) keep their original scope, the main session as coordinator: inside a configured orchestrator subagent they do not run, so that build relies on the swarm rules in `agents/orchestrator.md`. Plugin agents are checked against the installation in `installed_plugins.json` that applies to this project.

## Providers and sizes

`model` also takes the sizes `small`, `mid`, `large` (aliases `haiku`, `sonnet`, `opus`) or an exact model ID. A `provider` setting maps sizes to real model IDs for OpenAI, Google or an OpenAI-compatible endpoint, and `status` shows `RECHECK` and `PROBE NEEDED` lines; `PRICE NEEDED` comes from lint, budget, cost and report. See [providers.md](providers.md).

## Migration

The old agent names stay the defaults; use them as slot aliases. A run snapshots the resolved roles with `agent_roles snapshot`.

**Upgrading: prices are no longer shipped.** Earlier versions priced forecasts and budgets from a Claude price table in `config/models.json`. That table is gone: cost comes from what the harness or provider reports, from a provider's live price list where one exists, or from you. Anthropic, OpenAI and Google publish no machine-readable price list, so after upgrading:

- before the first plan or build the model looks up the prices of the default models, and of any you set for an agent role, on the provider's official pricing page, stores them with that source and tells you (the session-start hook asks it to on Claude Code, Cursor, Copilot CLI and Muse; elsewhere the build skill does);
- if that lookup fails, the first plan lint prints `forecast unavailable` plus one `PRICE NEEDED` line per model; the coordinator asks you once (give the price, let it search the web and confirm the source, or skip), while the AI orchestrator looks the price up itself, or skips it and lists the skip in the closing report;
- a `**Budget-usd:**` cap reports `Budget-usd cap cannot be enforced: no price for <models>` until those models are priced; known spend over the cap still reports `over`;
- actual cost reported by Claude Code (`total_cost_usd`) is used as before.

To restore forecasts and budgets straight away, set the prices you pay once, for example `superlite-cli prices set sonnet input=<usd/Mtok> output=<usd/Mtok> source=user` (repeat for `haiku` and `opus`), or add them under `models` in the project's `superlite.json`. Remembered prices are rechecked on the recheck interval (default 30 days). See [providers](providers.md).
