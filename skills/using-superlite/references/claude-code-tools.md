# Claude Code Tool Notes

Claude Code is the reference harness: superlite's skills speak its vocabulary, so no mapping is needed.

| Skill says | Claude Code |
|---|---|
| Load a skill | `Skill` tool (`superlite:<name>`) |
| Dispatch an agent | `Agent` with `subagent_type` (`superlite:implementer`, `superlite:implementer-haiku`, `superlite:package-reviewer`, `superlite:final-reviewer`, `superlite:fixer-sonnet`, `superlite:fixer-sonnet-high`, `superlite:fixer-opus`, `Explore`, `general-purpose`), `model` and `effort` |
| Continue an agent | `SendMessage` to that agent |
| Ask the user | `AskUserQuestion` (up to 4 questions per call) |
| Plan or todo list | the harness's plan/todo tools (one item per wave) |
| Create a worktree (`session: create EnterWorktree name=<n>`) | `EnterWorktree` with `name`, then rerun the same command inside it (authorised in AGENTS.md); end with `ExitWorktree` `remove` or `keep` |
| Enter a superlite-cut worktree (`session: enter EnterWorktree path=<abs>`) | `EnterWorktree` with `path`; leave with `ExitWorktree` (`action: "keep"`: superlite removes the worktree itself) |
| Open a plan or spec for the user (`open_in_harness`) | desktop app: `mcp__ccd_view__show_pane` with `pane: "file"` and the path; terminal CLI: a markdown link `[path](path)`; if neither works, path + five-line summary |
| Watch a PR (superlite:adversary) | Monitor, 30 minutes at a time, started again when it expires |

Plugin agents exist here, so use `superlite:*` subagent types directly. `model` and `effort` on the call override the agent's frontmatter.

## Cheaper orchestration for subagent-driven development

The coordinator reads every dispatch result and report, and usually runs on the session's most capable model. Claude Code supports nested subagents (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` adjusts the depth), so the whole loop can run one layer down.

When the user asks for it, or says the session model is too expensive for coordination, dispatch ONE orchestrator subagent on a mid-tier model with the plan path and the instruction to use `superlite:swarm` end to end. It dispatches its own implementers, reviewers and fixers; the progress file lives on disk, so nothing is lost. Its final message must carry the `Ruling:` lines verbatim, and you relay them, not summarize them.

Do this only for a whole plan. Nesting a single task's dispatch buys nothing and adds a seat.

## Agent roles: overrides

The default agents above stay the defaults; each slot can be overridden globally or per project. Before dispatching a role, run `superlite-cli agent_roles resolve <slot> --harness claude-code`; use its agent, pass model and effort when you set them or replaced the agent (then both printed values: the tier's model applies to a swapped-in agent); with the default agent and no override pass neither, and paste its instructions file at the end of the brief; heed `warn:` lines (a warning never blocks). See `docs/agent-roles.md`.

| Field | Applies on Claude Code? |
|---|---|
| model | yes |
| effort | yes |
| agent | yes: agent types (`superlite:*`, `plugin:name`, or a project/user agent name); a path to a `.md` warns: put the file in `.claude/agents` and use its name |
| instructions | yes: always pasted at the end of the brief |
| orchestrate | yes: nested subagent, relay its `Ruling:` lines |

A configured orchestrator: dispatch the resolved agent with the plan path after approval and relay its `Ruling:` lines verbatim.

## Provider

Profile: `anthropic` (sizes pass as `haiku`, `sonnet`, `opus`). Non-Claude models need an Anthropic-format proxy such as LiteLLM, set with `ANTHROPIC_BASE_URL`. Set it with `agent_roles set provider`; see [docs/providers.md](../../../docs/providers.md) (price, recheck and probe lines are asked in the chat).
