# Configurable agent roles: review plan

## Summary
Superlite's agents are fixed today: one file per role and model tier (`implementer`, `implementer-haiku`, `fixer-sonnet`,
`fixer-sonnet-high`, `fixer-opus`, `package-reviewer`, `final-reviewer`, `researcher`), named directly in skills, hooks,
scripts and the eight harness references. This change adds a role layer: six roles (orchestrate, implement, fix,
review, final review, research) with fixed tiers, each tier resolved to *agent + model + effort + extra instructions*.
Tools are not a setting: built-in agents keep their fixed tools, and a swapped-in agent is checked against the tools its
role needs before it is used. The
eight existing agents stay the built-in defaults. Users override any field through a new `agent_roles` setting, set
globally (preferences.json) or per project (`.superlite/agents.json`, which wins), following the `agent_specs` pattern.
With no setting nothing changes: same agents, models, efforts, tiers and cost.

## What you will get
- Fixed role slots (tiers always on, never added or removed). "Required tools" is the guard for a swapped-in agent:

  | Slot | Default agent | Model | Effort | Required tools |
  |---|---|---|---|---|
  | `orchestrate` | `main` (the session itself, as today) | session | session | Agent, SendMessage, Read, Write, Edit, Bash |
  | `implement.mechanical` | implementer-haiku | haiku | high | Read, Edit, Write, Bash |
  | `implement.standard` | implementer | sonnet | medium | Read, Edit, Write, Bash |
  | `fix.tier1` / `fix.tier2` / `fix.tier3` | fixer-sonnet / fixer-sonnet-high / fixer-opus | sonnet / sonnet / opus | medium / high / high | Read, Edit, Write, Bash |
  | `review` | package-reviewer | sonnet | medium | Read, Edit, Write, Bash |
  | `final_review` | final-reviewer | opus | high | Read, and nothing outside Read, Grep, Glob (read-only) |
  | `research` | researcher | sonnet | medium | Read, Bash, WebSearch, WebFetch |

- **Orchestrator role.** By default the main session coordinates, so nothing changes. Setting
  `orchestrate agent=superlite:orchestrator` (a new `agents/orchestrator.md`, default sonnet/medium) or a custom agent
  hands the approved build to one orchestrator subagent that runs `superlite:swarm` end to end and returns its `Ruling:`
  lines verbatim. Approval still happens in the main session before the handoff. `model`/`effort` with `agent=main` is
  an error ("the main session uses your session model"). Harnesses without nested subagents fall back to the main
  session with one warning.
- Per slot you can set `agent` (your own agent type, or a path to an agent `.md` file for harnesses without agent
  types), `model` (`haiku|sonnet|opus`), `effort` (`low|medium|high|xhigh|max`) and `instructions` (text added to every
  brief for that slot). There is no `tools` setting.
- **Required-tools guard.** When `agent` is not the default, superlite finds its definition (project `.claude/agents`,
  user `~/.claude/agents`, installed plugin `agents/`, or the given path) and reads its `tools`/`disallowedTools`. No
  `tools` line means all tools. It is checked on `set` (nothing is written), on `check`, and on every `resolve`/dispatch
  (the file may have changed). A missing tool stops the build; it never falls back silently:
  `agent_roles: review.agent "myplugin:strict-reviewer" lacks tools its role needs: Edit, Bash (from
  ~/.claude/agents/strict-reviewer.md: tools: Read, Grep). Add them to that file or run: superlite-cli agent_roles unset review agent`.
  If no definition is found: `cannot check the tools of "x": no definition in <dirs searched>`. For `final_review`, any
  tool outside Read, Grep, Glob (or no tools line) is refused as not read-only.
- `superlite-cli agent_roles status` shows every slot, its value and where each value comes from (default, global, project).
  `set <slot> key=value… [--global]`, `unset <slot> [key…] [--global]`, `resolve <slot> [--json]` (what a dispatch uses),
  `check` (validate both files). `/superlite:status` and `/superlite:setup` show any overrides.
- Invalid settings fail with a precise message, for example
  `agent_roles: project .superlite/agents.json: fix.tier2.model "gpt-5" is not one of haiku, sonnet, opus`, and
  `set` refuses to write them. Dispatch refuses to run on an invalid file instead of quietly using defaults.
- Skills, hooks and scripts stop hard-coding names: they ask `agent_roles resolve` (or its resolved snapshot).

## What will be built
| Part | What it does | Size | Built by |
|---|---|---|---|
| Role registry + settings | Defaults table, load/merge (env > project > global > default), validation, CLI | M | a careful helper |
| Required-tools guard | Finds a swapped-in agent's definition, checks the role's required tools, final-review read-only lock | M | a careful helper |
| Orchestrator role | `agents/orchestrator.md`, the `orchestrate` slot, the handoff steps in swarm and the harness refs | S | a careful helper |
| Routing + dispatch | Implementer tiers and wave0 take agent/model/effort from the registry; dispatch lines carry model, effort, instructions | M | a careful helper |
| Hook guards | Batch, question and fixer-tier guards recognise configured agents via a resolved snapshot, ranking fixers by slot not by name | M | a careful helper |
| Cost, learning, Cursor host map | Price and model-mismatch use the resolved model; host map keyed by slot | S | a careful helper |
| Harness references + plugin notes | Eight references, OpenCode and Kimi notes: what each harness can override, by slot | S | a fast helper |
| Skills, commands, docs | swarm, fixing, drafting, research, review, small, help, docs pages; migration note | S | a fast helper |
| Tests | Unit, CLI and hook tests; existing tests prove defaults unchanged | M | with each part |

## How it fits together
```mermaid
flowchart LR
  G["preferences.json agents (global)"] --> R["agent_roles registry"]
  P[".superlite/agents.json (project)"] --> R
  D["built-in defaults = today's 8 agents"] --> R
  R --> S[".superlite/agent-roles.resolved.json"]
  R --> RT["routing + dispatch + wave0"]
  R --> FX["fix tier routing"]
  S --> H["hook guards (bash)"]
  R --> C["cost + learn_signals"]
  R --> X["harness refs: resolve per slot"]
  R --> O["orchestrate: main or subagent"]
```

## Key code changes
The settings file a user writes (project or the `agents` key of preferences.json):
```json
{"agents": {
  "implement.mechanical": {"model": "sonnet"},
  "fix.tier3": {"effort": "max", "instructions": "Prefer the smallest diff; explain the cause in one line."},
  "review": {"agent": "myplugin:strict-reviewer"},
  "orchestrate": {"agent": "superlite:orchestrator", "model": "sonnet"}
}}
```
The one resolver everything calls:
```python
def resolve(slot: str, harness: str = "claude-code") -> Resolved:
    """Default, then global, then project, per field; validated; plus harness warnings."""
# resolve("fix.tier1") -> Resolved(agent="superlite:fixer-sonnet", model="sonnet", effort="medium",
#   instructions="", sources={"model": "default", ...}, warnings=[])
```
Fixer tier guard: rank by slot, not by the words in the agent name:
```bash
# before: case "$st" in *opus*) got=opus;; *sonnet*) got=sonnet;; esac
# after:  got=$(slot_of "$st")   # from agent-roles.resolved.json: fix.tier1|2|3 -> rank 1|2|3
```

## How it gets built
```mermaid
flowchart LR
  A["Wave 1: registry + validation + CLI"] --> B["Wave 2: routing, dispatch, wave0"]
  A --> C["Wave 2: hook guards"]
  A --> E["Wave 2: cost, learn, cursor map"]
  A --> F["Wave 2: harness refs + skills + docs"]
  A --> O["Wave 2: orchestrator agent"]
  O --> G
  B --> G["Final review"]
  C --> G
  E --> G
  F --> G
```

## Decisions you can change
- **Values allowed for `model`:** tier names only, `haiku|sonnet|opus` (default, your answer 2) | also full model IDs.
- **Old agent names:** stay as the defaults and keep working (your answer 3). No files are renamed.
- **Tools:** not configurable (your decision). Only a swapped-in agent's own file decides its tools, checked by the guard.
- **Orchestrator default:** the main session (no subagent) (default) | always hand off to a sonnet orchestrator.
- **Harness limits (your answer 5):** where a field can't be applied (model or effort on Antigravity, Gemini, Hermes,
  Muse, Kimi; custom agent types off Claude Code/Cursor), `status` and dispatch print one warning and continue on the
  inherited value; instructions always apply (they go in the brief).
- **Env override:** `SUPERLITE_AGENT_ROLES=<path to json>` wins over both files for CI (default) | none.
- **Slash command:** none; the setting is changed with `superlite-cli agent_roles`, as you said (default) | add `/superlite:agent-roles`.
- **Run the whole test suite at finish?** no, affected tests only (default) | yes.

## Risks
- **Hook guards rely on names today** (`*implementer*`, `*fixer*`, `*opus*`). A custom agent would slip past the batch
  and tier guards. Mitigation: guards read the resolved snapshot first, with the old name patterns kept as a fallback;
  tests cover a custom implementer and a custom fixer.
- **Cost drift:** pricing guessed from the agent name would misprice an overridden model. Cost uses the resolved model.
- **Behaviour change by accident:** a golden test asserts `resolve` for every slot with no settings equals today's table,
  and the existing dispatch, wave0, routing and hook tests run unchanged.
- **Hook guards do not run inside subagents** (true today for the optional orchestrator subagent). A configured
  orchestrator runs its build without the coordinator's batch and tier guards. Mitigation: the handoff happens only after
  approval, its agent file carries the swarm rules, and the required-tools guard checks it can actually dispatch.
- **Plugin agent lookup:** a `plugin:name` type is looked for under installed plugin dirs; if the layout differs the
  guard refuses with the dirs it searched, rather than guessing.

## Out of scope
- Adding, removing or reordering tiers, or changing which tier a task routes to (routing rules stay as they are).
- Full model IDs, per-task overrides in plans, new roles (planner, coordinator).
- Changing the agents' prompts themselves.

## How we will know it works
- With no setting: `agent_roles status` shows every slot `default`, and dispatch output is byte-identical to today's.
- `agent_roles set implement.mechanical model=sonnet` then `dispatch` shows the mechanical lane on sonnet; project value
  beats a `--global` value; `unset` restores it.
- `agent_roles set final_review agent=<an agent with Edit>` fails, naming the read-only rule; `set review agent=<an agent
  with only Read, Grep>` fails, naming Edit, Write, Bash. `set fix.tier2 model=gpt-5` and `set fix.tier2 tools=...` fail.
- `set orchestrate agent=superlite:orchestrator` makes `resolve orchestrate` print the handoff; `set orchestrate model=opus`
  alone fails.
- A custom fixer agent on tier 3 passes the BLOCKED-tier hook; a tier-1 custom fixer on a tier-3 task is blocked.
- Each harness reference has a table showing which fields apply, and `status --harness codex` warns as documented.
- Full test suite green.

## Rough time and cost
About 9 to 11 tasks, mostly on Sonnet, with 4 running in parallel after the registry: roughly 25 to 40 minutes and
$4 to $8. This is a rough range until the machine plan is linted.
