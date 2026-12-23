# Configurable agent roles: review plan

## Summary
Superlite's agents are fixed today: one file per role and model tier (`implementer`, `implementer-haiku`, `fixer-sonnet`,
`fixer-sonnet-high`, `fixer-opus`, `package-reviewer`, `final-reviewer`, `researcher`), named directly in skills, hooks,
scripts and the eight harness references. This change adds a role layer: five roles (implement, fix, review, final
review, research) with fixed tiers, each tier resolved to *agent + model + effort + tools + extra instructions*. The
eight existing agents stay the built-in defaults. Users override any field through a new `agent_roles` setting, set
globally (preferences.json) or per project (`.superlite/agents.json`, which wins), following the `agent_specs` pattern.
With no setting nothing changes: same agents, models, efforts, tiers and cost.

## What you will get
- Fixed role slots (tiers always on, never added or removed):

  | Slot | Default agent | Model | Effort | Tools (default = maximum) |
  |---|---|---|---|---|
  | `implement.mechanical` | implementer-haiku | haiku | high | Read Edit Write Bash Grep Glob |
  | `implement.standard` | implementer | sonnet | medium | same |
  | `fix.tier1` / `fix.tier2` / `fix.tier3` | fixer-sonnet / fixer-sonnet-high / fixer-opus | sonnet / sonnet / opus | medium / high / high | same |
  | `review` | package-reviewer | sonnet | medium | same |
  | `final_review` | final-reviewer | opus | high | Read Grep Glob (read-only, locked) |
  | `research` | researcher | sonnet | medium | + WebSearch WebFetch |

- Per slot you can set `agent` (your own agent type), `model` (`haiku|sonnet|opus`), `effort`
  (`low|medium|high|xhigh|max`), `tools` (narrowing only) and `instructions` (text added to every brief for that slot).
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
| Safety rules | Required/maximum tools per role, final-review lock, custom-agent read-only check | M | a careful helper |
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
```

## Key code changes
The settings file a user writes (project or the `agents` key of preferences.json):
```json
{"agents": {
  "implement.mechanical": {"model": "sonnet"},
  "fix.tier3": {"effort": "max", "instructions": "Prefer the smallest diff; explain the cause in one line."},
  "review": {"agent": "myplugin:strict-reviewer"},
  "research": {"tools": ["Read", "Write", "Grep", "Glob", "Bash"]}
}}
```
The one resolver everything calls:
```python
def resolve(slot: str, harness: str = "claude-code") -> Resolved:
    """Default, then global, then project, per field; validated; plus harness warnings."""
# resolve("fix.tier1") -> Resolved(agent="superlite:fixer-sonnet", model="sonnet", effort="medium",
#   tools=[...], instructions="", sources={"model": "default", ...}, warnings=[])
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
  B --> G["Final review"]
  C --> G
  E --> G
  F --> G
```

## Decisions you can change
- **Values allowed for `model`:** tier names only, `haiku|sonnet|opus` (default, your answer 2) | also full model IDs.
- **Old agent names:** stay as the defaults and keep working (your answer 3). No files are renamed.
- **Tools:** narrowing only. Each role keeps a required minimum, so a role can't be set up so it can't do its job:
  implement/fix/review need Read Edit Write Bash; research needs Read Write Bash; final review is locked to a subset of
  Read Grep Glob. Widening past today's set is an error.
- **Tool narrowing on Claude Code:** plugin agents can't take tools per call, so a narrowed slot gets a generated project
  agent `.claude/agents/superlite-<slot>.md` (body copied from the default, tools narrowed), written by
  `agent_roles apply` and removed by `unset` (default) | prompt-only, not enforced.
- **Custom agent for `final_review`:** allowed only when its definition is found (project or user `.claude/agents`) and
  its tools are read-only; otherwise `check` errors (default) | never allowed.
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
- **Generated `.claude/agents` files** could linger. They carry a `superlite-generated` marker; `unset`/`check` clean them.

## Out of scope
- Adding, removing or reordering tiers, or changing which tier a task routes to (routing rules stay as they are).
- Full model IDs, per-task overrides in plans, new roles (planner, coordinator).
- Changing the agents' prompts themselves.

## How we will know it works
- With no setting: `agent_roles status` shows every slot `default`, and dispatch output is byte-identical to today's.
- `agent_roles set implement.mechanical model=sonnet` then `dispatch` shows the mechanical lane on sonnet; project value
  beats a `--global` value; `unset` restores it.
- `agent_roles set final_review tools=Read,Edit` fails, naming the read-only rule. `set fix.tier2 model=gpt-5` fails.
- A custom fixer agent on tier 3 passes the BLOCKED-tier hook; a tier-1 custom fixer on a tier-3 task is blocked.
- Each harness reference has a table showing which fields apply, and `status --harness codex` warns as documented.
- Full test suite green.

## Rough time and cost
About 8 to 10 tasks, mostly on Sonnet, with 4 running in parallel after the registry: roughly 25 to 40 minutes and
$4 to $8. This is a rough range until the machine plan is linted.
