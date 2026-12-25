# general-agents: machine plan

**Review plan:** docs/plans/2026-12-23-general-agents.review.md
**Goal:** agents by role and fixed tier, each slot resolved to agent + model + effort + instructions, overridable globally or per project; defaults are today's 8 agents.
**Architecture:** `roles.py` (registry, layers, validation, resolve, snapshot) and `agent_tools.py` (required-tools guard) are the library; `agent_roles.py` is the CLI; routing, dispatch, wave0, hooks, learn_signals and host_models consult them; docs and harness refs point at `agent_roles resolve`.
**Tech stack:** Python 3.10+, stdlib only; bash hook; pytest (`tests/scripts`).
**Detail:** contracts
**Full suite:** no
**Target-min:** 14
**Ignore:** .superlite/, __pycache__/

## Global constraints

- Scripts in `skills/swarm/scripts/`, tests in `tests/scripts/`, importing scripts via `sys.path.insert(0, SCRIPTS)` like `tests/scripts/test_agent_specs.py`. Stdlib only. LF endings.
- Slots (exact, fixed): `orchestrate implement.mechanical implement.standard fix.tier1 fix.tier2 fix.tier3 review final_review research`.
- Defaults (agent, model, effort): orchestrate (`main`, "", ""; subagent default when agent != main: sonnet, medium); implement.mechanical (`superlite:implementer-haiku`, haiku, high); implement.standard (`superlite:implementer`, sonnet, medium); fix.tier1 (`superlite:fixer-sonnet`, sonnet, medium); fix.tier2 (`superlite:fixer-sonnet-high`, sonnet, high); fix.tier3 (`superlite:fixer-opus`, opus, high); review (`superlite:package-reviewer`, sonnet, medium); final_review (`superlite:final-reviewer`, opus, high); research (`superlite:researcher`, sonnet, medium).
- Slot aliases (accepted in files and CLI, normalised): each default agent's short name (`fixer-opus` -> fix.tier3, ...), plus `orchestrator` -> orchestrate.
- Fields: `agent` (agent type, `main` for orchestrate only, or a path ending `.md`), `model` in `haiku sonnet opus`, `effort` in `low medium high xhigh max`, `instructions` (string, max 2000 chars). No `tools` field: any other key is an error.
- Required tools: orchestrate `Agent SendMessage Read Write Edit Bash`; implement.*, fix.*, review `Read Edit Write Bash`; research `Read Bash WebSearch WebFetch`; final_review needs `Read` and allows only `Read Grep Glob`. `Task` counts as `Agent`. A definition with no `tools:` line has all tools (minus `disallowedTools:`), which fails final_review.
- Layers, per field, highest first: env `SUPERLITE_AGENT_ROLES` (path to a json file) > project `.superlite/agents.json` (`state.path(cwd, "agents.json")`) > global `preferences.json` key `agents` (`agent_specs.preferences_path()`) > default. File shape: `{"agents": {"<slot>": {field: value}}}`; global: `{"agents": {...}}` inside preferences.json.
- Error messages start `agent_roles: ` and name the origin (`project .superlite/agents.json`, `global <path>`, `env <path>`), the `slot.field`, the bad value and the allowed values. CLI exit 2 on any error. `roles.RolesError(ValueError)` carries the message.
- With no settings: every resolve equals the defaults, dispatch and wave0 output is byte-identical to today, no new files are written except the snapshot.
- Harness ids: `claude-code codex cursor gemini hermes muse antigravity pi opencode kimi`; from `--harness`, else `$SUPERLITE_HOST`, else `claude-code`.

## Main diagram

```mermaid
flowchart LR
  ENV["env file"] --> R["roles.resolve"]
  PJ[".superlite/agents.json"] --> R
  GL["preferences.json agents"] --> R
  R --> AT["agent_tools.check"]
  R --> SN["agent-roles.resolved.json"]
  R --> CLI["agent_roles CLI"]
  R --> RT["routing / dispatch / wave0"]
  SN --> HK["hooks/_edits guards"]
  R --> LS["learn_signals / host_models"]
```

## File structure

| File | Responsibility |
|---|---|
| skills/swarm/scripts/roles.py | new: slots, defaults, layers, validate, resolve, snapshot, slot_for_type, dispatch_suffix |
| skills/swarm/scripts/agent_tools.py | new: find a definition, parse its tools, check required tools |
| skills/swarm/scripts/agent_roles.py | new CLI: status, set, unset, resolve, check, snapshot |
| skills/swarm/scripts/routing.py, dispatch.py, wave0.py | agent and suffix from roles |
| hooks/_edits | guards read the snapshot |
| skills/swarm/scripts/learn_signals.py, host_models.py | configured types and models |
| agents/orchestrator.md | new orchestrator agent |
| skills, commands, docs, harness refs | use `agent_roles resolve` |

## Task graph

```mermaid
flowchart LR
  T1[roles registry]
  T2[tools guard]
  T3[cli]
  T4[routing dispatch wave0]
  T5[hook guards]
  T6[learn and host map]
  T7[orchestrator and flow docs]
  T8[harness refs and docs]
  T9[agent count test follow-up]
  %% taskgraph
  T1 --> T3
  T1 --> T4
  T1 --> T6
```

## Package: roles (library)

App type: library. Categories: state, encoding, file. Risks: layer precedence per field, alias normalisation, a corrupt json file, unknown slot.
**Probe entry:** call=roles.resolve

### T1 roles registry · Complexity 5 · Est. context 40k
**Owns:** skills/swarm/scripts/roles.py, tests/scripts/test_roles.py
**Components:** 2
**LOC owned:** 260
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** agent_tools.check(slot: str, agent: str, cwd: Path) -> None (T2)
**Produces:** roles.SLOTS: tuple[str, ...] · roles.DEFAULTS: dict[str, dict] · roles.REQUIRED_TOOLS: dict[str, frozenset] · roles.RolesError · roles.normalise_slot(name: str) -> str · roles.layers(cwd: Path) -> list[tuple[str, Path, dict]] · roles.resolve(slot: str, cwd: Path, harness: str = "claude-code") -> dict · roles.resolve_all(cwd: Path, harness: str = "claude-code") -> dict[str, dict] · roles.snapshot(cwd: Path) -> Path · roles.slot_for_type(agent_type: str, cwd: Path) -> str | None · roles.dispatch_suffix(slot: str, cwd: Path) -> str
  e.g. resolve("fix.tier1", cwd) -> {"slot": "fix.tier1", "agent": "superlite:fixer-sonnet", "model": "sonnet", "effort": "medium", "instructions": "", "sources": {"agent": "default", "model": "default", "effort": "default", "instructions": "default"}, "warnings": []}
  e.g. with project {"agents": {"fixer-opus": {"effort": "max"}}}: resolve("fix.tier3", cwd)["effort"] -> "max", ["sources"]["effort"] -> "project"
  e.g. dispatch_suffix("implement.standard", cwd) -> "" with no settings; with project implement.standard model=opus -> " model=opus effort=medium"; with instructions set -> also " instructions=.superlite/agent-roles/implement.standard.md"
  e.g. slot_for_type("superlite:fixer-opus", cwd) -> "fix.tier3"; slot_for_type("fixer-sonnet", cwd) -> "fix.tier1"; slot_for_type("Explore", cwd) -> None
**Review Focus:** `test_field_layers_merge_per_field`: global fix.tier1 model=opus + project fix.tier1 effort=high -> model opus (global), effort high (project); `test_env_file_wins`; `test_corrupt_project_json_errors`: `{` -> RolesError naming `project .superlite/agents.json`; `test_unknown_slot_lists_slots`; `test_tools_key_rejected`: `{"review": {"tools": ["Read"]}}` -> RolesError "no tools setting"; `test_bad_model_lists_allowed`: model gpt-5 -> message contains "haiku, sonnet, opus"; `test_main_with_model_errors`: orchestrate model=opus alone -> RolesError "the main session uses your session model"; `test_orchestrate_subagent_defaults`: orchestrate agent=superlite:orchestrator -> sonnet, medium; `test_defaults_golden`: no files -> resolve_all equals the Global constraints table; `test_custom_agent_calls_tools_check` (monkeypatched agent_tools.check raising RolesError propagates); `test_builtin_agent_skips_tools_check`; `test_harness_warnings`: gemini + model set -> one warning naming gemini and model; codex + effort max -> warning "codex maps max to high"; `test_snapshot_shape`: writes `.superlite/agent-roles.resolved.json` = {"slots": {slot: resolved}, "types": {type and short name: slot}} and one `.superlite/agent-roles/<slot>.md` per slot with instructions, removing stale ones.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `resolve` calls `agent_tools.check` only when `agent` differs from the default and is not `main`. Harness caps: claude-code all; codex model, effort (low/medium/high), path agents; cursor model, agent types; opencode model, path agents; pi model, effort, path agents; gemini, hermes, muse, antigravity, kimi path agents only. Orchestrate needs nested subagents: claude-code, codex; elsewhere warn "falls back to the main session". Instructions apply everywhere. A warning is a string, never an error.

### T2 tools guard · Complexity 4 · Est. context 30k
**Owns:** skills/swarm/scripts/agent_tools.py, tests/scripts/test_agent_tools.py
**Components:** 1
**LOC owned:** 150
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Produces:** agent_tools.find_definition(agent: str, cwd: Path) -> tuple[Path | None, list[Path]] · agent_tools.parse_tools(path: Path) -> frozenset | None · agent_tools.check(slot: str, agent: str, cwd: Path) -> None
  e.g. find_definition("myplug:strict", cwd) -> (Path("~/.claude/plugins/cache/x/myplug/1.0/agents/strict.md"), [searched dirs])
  e.g. parse_tools(file with "tools: Read, Grep") -> frozenset({"Read", "Grep"}); no tools line -> None
  e.g. check("review", "strict", cwd) with tools Read, Grep -> raises RolesError("agent_roles: review.agent \"strict\" lacks tools its role needs: Bash, Edit, Write (from <path>: tools: Read, Grep). Add them to that file or run: superlite-cli agent_roles unset review agent")
**Review Focus:** `test_search_order`: project `.claude/agents/x.md` beats `$CLAUDE_CONFIG_DIR/agents/x.md` beats plugin dirs (`$CLAUDE_CONFIG_DIR/plugins/**/agents/x.md`, sorted, first match); `superlite:` names resolve to this repo's `agents/`; `test_path_agent`: `agent=custom/rev.md` relative to cwd; `test_not_found_lists_dirs`: message starts `agent_roles: cannot check the tools of "x": no definition in`; `test_yaml_list_tools` (`tools:` then `- Read` lines); `test_disallowed_subtracts`; `test_task_alias_agent`; `test_final_review_all_tools_refused`: no tools line -> "not read-only"; `test_final_review_edit_refused`: tools Read, Edit -> names Edit; `test_crlf_frontmatter`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** import `roles` lazily inside `check` for `RolesError` and `REQUIRED_TOOLS` (no import cycle). Missing tools sorted.

### T3 agent_roles CLI · Complexity 4 · Est. context 34k
**Owns:** skills/swarm/scripts/agent_roles.py, tests/scripts/test_agent_roles_cli.py, skills/swarm/scripts/superlite-cli
**Components:** 1
**LOC owned:** 180
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** roles.resolve(slot: str, cwd: Path, harness: str = "claude-code") -> dict (T1) · roles.normalise_slot(name: str) -> str (T1)
**Produces:** agent_roles.main(argv: list[str] | None = None) -> int
  e.g. main(["resolve", "fix.tier1"]) prints `fix.tier1 agent=superlite:fixer-sonnet model=sonnet effort=medium` -> 0
  e.g. main(["set", "fix.tier2", "model=gpt-5"]) prints the RolesError to stderr, writes nothing -> 2
**Review Focus:** `test_status_all_default`: one line per slot `<slot> agent=... (default) model=... (default) effort=... (default)` then `files: global <path> (absent) · project .superlite/agents.json (absent)`; `test_set_project_then_global`: `set implement.mechanical model=sonnet --global` then `set implement.mechanical model=opus` -> resolve shows opus (project); `test_set_invalid_writes_nothing`; `test_set_alias_normalised`: `set fixer-opus effort=max` stores under `fix.tier3`; `test_unset_field_and_slot`: unset last field drops the slot key; `test_resolve_json`; `test_resolve_prints_warn_and_instructions_lines`: `warn: ...` and `instructions: .superlite/agent-roles/<slot>.md`; `test_check_reports_every_error` exit 2; `test_set_writes_snapshot`; `test_global_keeps_other_preferences` (agent_specs keys survive).
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** usage `agent_roles status|check|snapshot [--harness H]`, `set <slot> key=value... [--global]`, `unset <slot> [key...] [--global]`, `resolve <slot> [--harness H] [--json]`; default command status. `set` validates the merged result before writing. In superlite-cli only add `agent_roles` to the tool list comment. Also calls T1's `resolve_all`, `layers` and `snapshot` (signatures in T1 Produces; T3 runs after T1, against its real code).

## Package: integration

App type: CLI. Categories: protocol, state. Risks: a custom implementer type bypassing the batch guard; output drift with no settings.
**Probe entry:** run=bash skills/swarm/scripts/superlite-cli agent_roles

### T4 routing, dispatch, wave0 · Complexity 4 · Est. context 45k
**Owns:** skills/swarm/scripts/routing.py, skills/swarm/scripts/dispatch.py, skills/swarm/scripts/wave0.py, tests/scripts/test_agent_roles_dispatch.py
**Components:** 2
**LOC owned:** 90
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** roles.resolve(slot: str, cwd: Path, harness: str = "claude-code") -> dict (T1) · roles.dispatch_suffix(slot: str, cwd: Path) -> str (T1)
**Produces:** routing.tier_slot(tier: str) -> str
  e.g. tier_slot("haiku") -> "implement.mechanical"; tier_slot("sonnet") -> "implement.standard"
**Review Focus:** `test_no_settings_dispatch_unchanged`: dispatch fresh line ends `agent=superlite:implementer`; `test_custom_implementer_in_fresh_line`: project implement.standard agent=my:coder (definition with required tools) -> `agent=my:coder model=sonnet effort=medium`; `test_wave0_uses_mechanical_slot`; `test_invalid_settings_dispatch_exit2` with the agent_roles message on stderr; `test_dispatch_writes_snapshot`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `tier_agent` returns the slot's resolved agent when its source is not default, else the routing.json agent. The suffix goes after `agent=TYPE` on fresh and wave0 lines only. wave0's `Agent(...)` line gains `model="..."`, `effort="..."` only when the suffix is non-empty. dispatch also calls T1's `snapshot(cwd)` (runs after T1, real code).

### T5 hook guards · Complexity 5 · Est. context 40k
**Owns:** hooks/_edits, tests/scripts/test_agent_roles_hook.py
**Components:** 1
**LOC owned:** 70
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_custom_implementer_batch_guard`: snapshot types {"my:coder": "implement.standard"}, coordinator Agent my:coder with a batch not printed -> denied; `test_custom_fixer_tier_guard`: blocked T3 tier opus, Agent my:fix mapped fix.tier1 -> denied `need=opus got=sonnet`; mapped fix.tier3 -> allowed; `test_fixer_name_with_opus_mapped_tier1_denied` (slot beats the name); `test_no_snapshot_old_patterns` (today's behaviour); `test_custom_fixer_question_guard`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** snapshot file `$sd/agent-roles.resolved.json`, shape from T1 e.g. `{"types": {"my:coder": "implement.standard"}}`; read with the existing `IFS= read -r -d ''` pattern and a bash regex `"<type>"[[:space:]]*:[[:space:]]*"(slot)"`. fix.tier1|2 -> sonnet, fix.tier3 -> opus. Escape regex metacharacters in the type. Follow the existing hook tests' harness (`tests/scripts/test_guard_matrix.py`).

### T6 learn and host map · Complexity 3 · Est. context 30k
**Owns:** skills/swarm/scripts/learn_signals.py, skills/swarm/scripts/host_models.py, tests/scripts/test_agent_roles_signals.py
**Components:** 2
**LOC owned:** 60
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** roles.resolve(slot: str, cwd: Path, harness: str = "claude-code") -> dict (T1) · roles.slot_for_type(agent_type: str, cwd: Path) -> str | None (T1)
**Review Focus:** `test_overridden_model_is_requested`: fix.tier1 model=opus -> `model_mismatches` on a fixer-sonnet launch that ran opus is empty; `test_custom_type_job`: cursor job_for(agent="my:fix") where my:fix is fix.tier3 -> "judge"; `test_roles_error_falls_back`: invalid settings never crash learn_signals (use file tiers).
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** learn_signals overlays resolved models on `agent_tiers()` for every slot (default and custom type, short names too). host_models: unknown agent -> slot -> the slot's default agent's job. Iterate `roles.SLOTS` with `resolve` (or T1's `resolve_all`; runs after T1, real code).

## Package: docs

App type: docs. Categories: none (text). Risks: a reference still telling the coordinator a fixed name or "never pass model".
**Probe entry:** run=bash skills/swarm/scripts/superlite-cli agent_roles status

### T7 orchestrator agent and flow docs · Complexity 3 · Est. context 45k
**Owns:** agents/orchestrator.md, skills/swarm/SKILL.md, skills/swarm/fixing.md, skills/research/SKILL.md, skills/drafting/SKILL.md, commands/review.md, commands/small.md, commands/status.md, commands/setup.md, commands/help.md, tests/scripts/test_orchestrator_agent.py
**Components:** 2
**LOC owned:** 120
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_orchestrator_frontmatter`: name orchestrator, model sonnet, effort medium, tools include Agent SendMessage Read Write Edit Bash; `test_builtin_agents_meet_required_tools` (every `agents/*.md` default passes `agent_tools.check`-equivalent parse against roles.REQUIRED_TOOLS); `test_swarm_says_resolve`: swarm SKILL.md contains `agent_roles resolve orchestrate` and no longer "Never pass `model`" unconditionally.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** swarm: at Setup run `agent_roles resolve orchestrate`; `agent=main` continues; else after approval dispatch that one agent (brief: PLAN, SUPERLITE, "run superlite:swarm end to end, return Ruling: lines verbatim") and relay them. Pass `model`/`effort` only when a dispatch or resolve line prints them; paste an `instructions:` file's text at the end of that agent's brief. fixing.md table: tiers name slots `fix.tier1..3` with today's defaults, "launch what `agent_roles resolve fix.tierN` prints". Reviews and final review: `resolve review` / `resolve final_review`; research: `resolve research`. status/setup commands show `agent_roles status` overrides; help lists the setting. orchestrator.md body: coordinator of an approved plan, loads superlite:swarm, never edits code, ends with Ruling lines.

### T8 harness refs and docs · Complexity 2 · Est. context 50k
**Owns:** skills/using-superlite/references/claude-code-tools.md, skills/using-superlite/references/codex-tools.md, skills/using-superlite/references/cursor-tools.md, skills/using-superlite/references/gemini-tools.md, skills/using-superlite/references/hermes-tools.md, skills/using-superlite/references/muse-tools.md, skills/using-superlite/references/antigravity-tools.md, skills/using-superlite/references/pi-tools.md, .opencode/plugins/superlite.js, .kimi-plugin/plugin.json, docs/agent-roles.md, docs/tools.md, docs/skills-and-agents.md, README.md, AGENTS.md, tests/scripts/test_agent_roles_docs.py
**Components:** 2
**LOC owned:** 150
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_each_ref_has_override_table`: every `*-tools.md` contains `agent_roles resolve` and a row each for model, effort, agent, instructions, orchestrate; `test_docs_page_lists_slots` (all 9 slots and the required-tools table); `test_kimi_json_parses`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** per harness, the caps from T1 Notes. docs/agent-roles.md: slots, defaults, fields, layers, CLI, required tools and error examples, harness table, migration ("old names stay the defaults; use them as slot aliases"). AGENTS.md: 9 agents. Keep each harness note short.

### T9 agent count test follow-up · Complexity 1 · Est. context 20k
**Owns:** tests/scripts/test_researcher_agent.py
**Components:** 1
**LOC owned:** 10
**Tests:** fast
**Kind:** mechanical
**Model:** haiku
**Review Focus:** `test_host_lists_name_all_agents`: expects 9 agents including `orchestrator`.
**Steps:** update the expected count and name list, run PASS
**Notes:** follow-up fix task (F-T8-1): built by the tier-1 fixer; agents/orchestrator.md is new.

## Review Focus

Per package above; per task in each block.

Ruling: [scope] plan over the 15k cap (about 19k) - nine slots, a required-tools table and eight harnesses need exact constraints; the prime is slim and the tasks were already dispatched - a larger prime per agent, about 2k tokens each.
