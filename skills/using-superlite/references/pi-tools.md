# Pi Tool Mapping

Skills speak in Claude Code's tool names. On Pi they resolve as follows.

| Skill says | Pi equivalent |
|---|---|
| `Skill` (load a skill) | Pi's native skills: `read` the `SKILL.md`, or a human runs `/skill:name` |
| `Agent` (dispatch an agent) | an installed subagent tool such as `subagent` from `pi-subagents`, if available |
| `model`, `effort` on `Agent` | pass them if the subagent tool accepts them; otherwise keep the tier in mind |
| `SendMessage` to an agent | the subagent tool's resume workflow; otherwise dispatch again with the earlier report in the prompt |
| `AskUserQuestion` | ask in plain text, batching up to 4 questions in one message |
| Plan or todo list | an installed todo/task tool if available, otherwise the plan file or a repo-local `TODO.md` |
| Open a plan or spec for the user (`open_in_harness`) | no open tool: path + five-line summary in chat |
| Monitor (superlite:adversary's watch) | no wake-up: `watch --first --limit 540` in the foreground with the shell |

Pi's built-in coding tools are lowercase: `read`, `write`, `edit`, `bash`, plus optional `grep`, `find` and `ls`.

## Running superlite's agents

Pi core does not ship a standard subagent tool and has no plugin agents, so the `superlite:*` agents (`implementer`, `implementer-haiku`, `package-reviewer`, `final-reviewer`, `fixer-sonnet`, `fixer-sonnet-high`, `fixer-opus`) do not exist. The `pi-subagents` package is a strong optional companion: it provides a `subagent` tool with single-agent, chain, parallel, async, forked-context and resume/status workflows. With it, pass the full text of `agents/<name>.md` (from this plugin's root, minus the frontmatter) followed by the brief as the prompt, on the tier named in that file (implementer, package-reviewer, fixer-sonnet: sonnet-class, medium; implementer-haiku: haiku-class, high; fixer-sonnet-high: sonnet-class, high; final-reviewer and fixer-opus: opus-class, high). Run a wave's independent agents in parallel.

If no subagent tool is installed, do not fabricate `Agent` calls: use the skills' inline mode (implement directly, run the suite yourself) or explain that the optional subagent capability is missing.

## Task lists

Pi core does not ship a standard task-list tool. If a todo/task extension is installed, use its documented tool. Otherwise use plan-file checklists in Markdown or a repo-local `TODO.md`.

## Agent roles: overrides

The default agents above stay the defaults; each slot can be overridden globally or per project. Before dispatching a role, run `superlite-cli agent_roles resolve <slot> --harness pi`; use its agent, pass model and effort when you set them or replaced the agent (then both printed values: the tier's model applies to a swapped-in agent); with the default agent and no override pass neither, and paste its instructions file at the end of the brief; heed `warn:` lines (a warning never blocks). See `docs/agent-roles.md`.

| Field | Applies on Pi? |
|---|---|
| model | yes |
| effort | low, medium, high; xhigh and max map to high (warned) |
| agent | yes: path to an agent `.md` |
| instructions | yes: always pasted at the end of the brief |
| orchestrate | no: falls back to the main session |

A configured orchestrator is not available here (no nested subagents): the main session keeps the role.

## Provider

Profile: `anthropic` sizes (haiku/sonnet/opus aliases). For an OpenAI-compatible endpoint add a provider with `baseUrl` and `api: openai-completions` to `~/.pi/agent/models.json`. Set it with `agent_roles set provider`; see [docs/providers.md](../../../docs/providers.md) (price, recheck and probe lines are asked in the chat).
