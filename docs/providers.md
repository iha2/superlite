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

`openai-compatible` defaults to OpenRouter (`https://openrouter.ai/api/v1`). When its `base_url` host is localhost, 127.0.0.1 or ::1 it uses the local Ollama names instead (`qwen3.8:27b`, `deepseek-v4.1-flash:cloud`, `deepseek-v4-pro:0813-cloud`). The open-model picks rest on vendor-reported tool-calling evidence only; run the probe below before trusting one.

## Choosing a profile

Each harness has a default: `claude-code` uses `anthropic`, `codex` uses `openai`, `gemini` and `antigravity` use `google`, every other harness uses `anthropic` (today's tier names). Override it with the `provider` setting, in the same files as agent roles:

```
superlite-cli agent_roles set provider name=openai-compatible base_url=http://localhost:11434/v1 [api_key_env=VAR] [recheck_days=30] [--global]
superlite-cli agent_roles unset provider [--global]
```

Each field resolves env, then project, then global, then the harness default. The API key is read from the environment variable named by `api_key_env` and is never printed or stored.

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

Cost never comes from a shipped price file. Prices come from, in order: a price you set, then a live provider price list (OpenRouter publishes per-token pricing in `/models`), cached in the home folder. Anthropic, OpenAI and Google model lists carry no prices. When a model has no price, cost and forecasts say so instead of guessing, and print:

`PRICE NEEDED: model=<id> provider=<p>: ask the user in the chat: ...`

Ask the user in the chat: they give the price, ask you to search the web (show the source, they confirm), or skip. Then record it:

```
superlite-cli prices show
superlite-cli prices set MODEL input=<usd/Mtok> output=<usd/Mtok> source=<user|url>
superlite-cli prices unset MODEL
```

## Rechecks

Model lists are rechecked on an interval (`recheck_days`, default 30) and only changes are reported; nothing is printed for a model the list confirms. `agent_roles status` prints the findings; `agent_roles recheck --now` forces one.

`RECHECK: <provider> no longer lists <id> (<slot>)` means the model is gone: ask the user in the chat which one to use. `RECHECK: <provider> could not check models (<reason>), last confirmed <date|never>` means the list was unreachable.

`RECHECK ASK: <provider> publishes no model list: ask the user ...` means ask the user whether the model is still right, or search the web, then run `superlite-cli agent_roles recheck confirm <provider>`.

## Probe

A non-default model needs a passing tool-use probe for its provider, model and agent. When there is none, `status` prints:

`PROBE NEEDED: <slot> model <id> has no passing probe: superlite-cli agent_roles probe <slot>`

`agent_roles probe <slot>` prints the Agent line to run a small tool-using task; run it, then `agent_roles probe <slot> --check <folder>` records pass or fail in the home folder.

## Handling the lines

All four line types (`PRICE NEEDED`, `RECHECK`, `RECHECK ASK`, `PROBE NEEDED`) are for the coordinator: ask the user in the chat, run the command the line names, never answer for the user.
