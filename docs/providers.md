# Provider profiles

A provider profile maps the three sizes `small`, `mid` and `large` to real model IDs. The old names keep working: `haiku` is `small`, `sonnet` is `mid`, `opus` is `large`. A role can also name an exact model ID, which is passed as written.

Profiles live in `skills/swarm/config/providers/<name>.json`. They hold model IDs, effort values, list URLs and the research date, never prices.

## Profiles

| Profile | small | mid | large |
|---|---|---|---|
| `anthropic` | `haiku` | `sonnet` | `opus` |
| `openai` | `gpt-6-luna` | `gpt-6.2-sol` | `gpt-6.3-astra` |
| `google` | `gemini-3.5-flash-lite` | `gemini-helium` | `gemini-4-carbon` |
| `openai-compatible` | `qwen/qwen3.8-27b` | `deepseek/deepseek-v4.1-flash` | `deepseek/deepseek-v4-pro-0813` |

`openai-compatible` defaults to OpenRouter (`https://openrouter.ai/api/v1`). When its `base_url` host is localhost, 127.0.0.1 or ::1 it uses Ollama names instead (`qwen3.8:27b`, `deepseek-v4.1-flash:cloud`, `deepseek-v4-pro:0813-cloud`). Only `qwen3.8:27b` runs on your own machine; the two `:cloud` tags are Ollama Cloud models, billed, not local. The open-model picks rest on vendor-reported tool-calling evidence only; run the probe below before trusting one.

## Choosing a profile

Each harness has a default: `claude-code` uses `anthropic`, `codex` uses `openai`, `gemini` and `antigravity` use `google`, every other harness uses `anthropic` (sizes with the haiku/sonnet/opus aliases). The `provider` setting selects a profile; set it in the same files as agent roles, and set it before you give exact model ids, since ids are checked against the provider:

```
superlite-cli agent_roles set provider <name> [base_url=http://localhost:11434/v1] [api_key_env=VAR] [recheck_days=30] [--global]
superlite-cli agent_roles unset provider [--global]
```

Each field resolves env, then project, then global, then the harness default. The API key is read from the environment variable named by `api_key_env` and is never printed or stored. It is only sent over https (plain http only to localhost, 127.0.0.1 or ::1), and only to the provider's own host unless `base_url` and `api_key_env` both come from your global settings or the environment.

## Connecting each harness

The setting only changes which model IDs superlite passes. Pointing the harness at the endpoint is the harness's own configuration.

| Harness | Profile | Pointing it at an OpenAI-compatible endpoint |
|---|---|---|
| claude-code | anthropic | Set `ANTHROPIC_BASE_URL` plus `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_API_KEY`. The gateway must speak the Anthropic Messages format (`/v1/messages`). Anthropic does not support routing Claude Code to non-Claude models, so an OpenAI-compatible backend needs an Anthropic-format proxy such as LiteLLM, at your own risk. |
| codex | openai | Add `[model_providers.<id>]` with `base_url` and `env_key` to `config.toml`, then set `model_provider`. Subagents inherit the parent's provider. |
| opencode | anthropic | Define the provider under `providers.<id>` with `settings.baseURL` and an `env` key list, then name models `provider/model`. |
| pi | anthropic | Add `providers.<name>` to `~/.pi/agent/models.json` with `baseUrl`, `api: openai-completions` and `apiKey`. |
| hermes | anthropic | Set `model.provider: custom` with `model.base_url` and a key in `config.yaml`; `delegation.model` and `delegation.provider` override it for subagents. |
| gemini | google | Gemini CLI was replaced by Antigravity CLI (2026-06-18). Where it still runs, `GOOGLE_GEMINI_BASE_URL` sets the endpoint; it speaks the Gemini API, so an OpenAI-only endpoint needs a translating gateway. |
| antigravity | google | Replaces Gemini CLI (2026-06-18). Use the `google` profile with the Gemini API. |
| cursor | anthropic | Settings "Override OpenAI Base URL" with a custom key and model name. Forum reports say subagents do not inherit it (not official docs). |
| kimi | anthropic | Add `[providers.<name>]` (`type = "openai_legacy"`, `base_url`, `api_key`) and `[models.<name>]` to `~/.kimi/config.toml`. Subagent model is set at launch only. |

## Cost

Cost never comes from a shipped price file. Prices come from, in order: a price you set (project `superlite.json` first, then your home folder), then a live provider price list (OpenRouter publishes per-token pricing in `/models`), cached in the home folder. Anthropic, OpenAI and Google model lists carry no prices.

At session start superlite checks the provider's three default models and every model you set for an agent role. For any without a price it injects a `PRICE DEFAULTS` line: the model looks up the provider's official pricing page, stores each price with that page as its source, and tells you in one line. It does not ask first, never replaces a price you set, and never uses a price from memory. Prices are kept in your home folder, so this happens once. If the page cannot be read, nothing is stored and the next session tries again; `prices skip MODEL` stops it. A settings file that is not valid json is left out of this check, so the other files still count; the model tells you which one, since it may have named another provider. The check runs in the shared session-start hook (Claude Code, Cursor, Copilot CLI, Muse); on other harnesses the build skill runs `superlite-cli prices defaults --plan PLAN --host HOST` before the plan lint.

The same check finds prices of those models older than the recheck interval (`recheck_days`, default 30) and injects a `PRICE CHECK` line: the model compares them with the official page. An unchanged price is only marked as checked (`prices confirm MODEL`); the date it was set stays. If a price changed, it tells you the old price, the new price and the source. With the human orchestrator, or none chosen yet, it updates on your yes; with the AI orchestrator it updates and reports the change. A price you gave yourself (its source is not a web page) is never replaced without your yes: the AI orchestrator keeps it and reports the difference. A price that came from a live price list (OpenRouter) follows that list: a change is stored and reported as `PRICE CHANGED`, without a question, while a price with any other source gets the `PRICE RECHECK` line (see [Handling the lines](#handling-the-lines)).

Every stored price keeps the date it was set, the date it was last checked and its source. A build report saves the prices behind its dollars, cache rates included, with those dates (`prices used` in the full report, `prices_used` in the json), and the short summary shows the date on the cost line. A `superlite.json` price has no date and says so. When the host reported all the dollars, the prices are marked as used for the per-task estimates only.

When a model still has no price, cost and forecasts say so instead of guessing, and print:

`PRICE NEEDED: model=<id> provider=<p>: ask the user in the chat: ...`

Ask the user in the chat: they give the price, ask you to search the web (show the source, they confirm), or skip. Then record it:

```
superlite-cli prices show
superlite-cli prices set MODEL input=<usd/Mtok> output=<usd/Mtok> [cache_read=<usd/Mtok>] [cache_write=<usd/Mtok>] [cache_write_1h=<usd/Mtok>] source=<user|url>
superlite-cli prices set MODEL local=true
superlite-cli prices unset MODEL
superlite-cli prices skip MODEL [--days N]
superlite-cli prices confirm MODEL
superlite-cli prices defaults [--plan PLAN] [--host HOST]
```

A localhost `base_url` alone does not make a model free: it may be a proxy (such as LiteLLM) to a paid model. Only the profile's own local ids (`qwen3.8:27b`) cost $0 there; for another model you run yourself, mark it with `prices set MODEL local=true` (stored as $0, source user, never rechecked).

`cache_read`, `cache_write` and `cache_write_1h` are optional; when you leave them out superlite derives them from `input` and marks the price `estimated`, which `prices show` and reports flag. `prices skip` stops the question for that model (for `--days N` days) and the forecast leaves it out. `PRICE CHANGED:` means a listed price moved; `PRICE RECHECK:` asks you to confirm a price again. A budget with `Budget-usd cap cannot be enforced: no price for <models>` cannot be enforced until you price or skip those models; reports show `n/a (no price: X)`. `resolve` and `status` print `model=<id> (<size>)`.

## Rechecks

Model lists are rechecked on an interval (`recheck_days`, default 30) and only changes are reported; nothing is printed for a model the list confirms. `agent_roles status` prints the findings; `agent_roles recheck --now` forces one.

`RECHECK: <provider> no longer lists <id> (<slot>)` means the model is gone: tell the user and propose `agent_roles set <slot> model=<size or id>`. `RECHECK: <provider> could not check models (<reason>), last confirmed <date|never>` means the list was unreachable: report it, no question.

`RECHECK ASK: <provider> publishes no model list: ask the user ...` means ask the user whether the model is still right, or search the web, then run `superlite-cli agent_roles recheck confirm <provider>`.

## Probe

A non-default model needs a passing tool-use probe for its provider, model and agent. When there is none, `status` prints:

`PROBE NEEDED: <slot> model <id> has no passing probe: superlite-cli agent_roles probe <slot>`

`agent_roles probe <slot>` prints the Agent line to run a small tool-using task; run it, then `agent_roles probe <slot> --check <folder>` records pass or fail in the home folder. Most roles read a file, edit it and run one command. `final_review` may only read, so its probe asks it to read a file and reply with the token on its second line: save the agent's reply to the `reply.txt` path the command prints, then run `--check`.

## Handling the lines

The coordinator never answers for the user. `PRICE NEEDED` and `PRICE RECHECK:`: ask (price, web search with source, or `prices skip`); a rechecked price that still holds: `prices confirm`. `PRICE SKIPPED`: report only, no question. `COORDINATOR USAGE UNKNOWN` (the `coordinator (<host> session)` name in an unpriced list: agent rows without a session total or coordinator transcript): report only, no question; `prices set` and `prices skip` refuse it, since it is a gap, not a model. `PRICE CHANGED:`: tell the user. `RECHECK` gone: tell and propose a role change; could not check: report only. `RECHECK ASK`: ask, then `recheck confirm`. `PROBE NEEDED`: offer `agent_roles probe <slot>`. `PRICE CHECK:`: tell the user what changed and update on a yes. In AI orchestrator mode never wait: `PRICE CHECK:` and `PRICE RECHECK:` update from the official page and report the change (a price the user gave is kept and the difference reported); for `PRICE NEEDED`, look the price up on the official page, `prices set` it with that url and report it, or `prices skip` when the page cannot be read; carry on, and list the skips, and any `COORDINATOR USAGE UNKNOWN`, in the closing report; `RECHECK ASK` and `PROBE NEEDED`: do not wait, note them in the closing report, ask nothing.
