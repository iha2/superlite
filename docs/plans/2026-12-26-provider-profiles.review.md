# Provider profiles: review plan

## Summary
Agent roles (PR #98) let each slot pick an agent, model and effort, but the model values are Claude tiers
(`haiku`, `sonnet`, `opus`) and costs use a shipped Claude price file, so the defaults only make sense under Claude.
This adds **provider profiles**: the three tiers become sizes (small, mid, large) and a profile maps each size to a
real model ID for one provider. Superlite ships profiles for Anthropic (today's agents), OpenAI (Codex / ChatGPT),
Google (Gemini) and one generic **OpenAI-compatible** profile that covers local servers (Ollama, LM Studio, vLLM,
llama.cpp) and hosted routers (OpenRouter, Together, Groq, Fireworks). For open models the defaults are chosen for
reliable tool calling, and a probe checks that a configured model can actually use tools on your setup.
**Cost is never read from a file: it comes from what the provider reports, live; when a forecast price is unknown,
superlite asks you.** **Model choices are rechecked on a schedule, and you are told what the recheck found.** With no setting under Claude Code, the agents and dispatch are unchanged.

## What you will get
- **Profiles** in `skills/swarm/config/providers/<name>.json`, each with the three sizes and their model IDs, an effort
  mapping, a `checked` date and its sources, where to read live cost and the live model list (`cost_source`,
  `models_url`), and for `openai-compatible` a `base_url` and `api_key_env`. No prices.
- **Profile choice:** automatic from the harness (Claude Code uses anthropic, Codex openai, Gemini google, others their
  native provider or `inherit`), overridable by a new `provider` setting with the same layers as agent roles:
  `superlite-cli agent_roles set provider openai-compatible base_url=http://localhost:11434/v1`.
- **Slot models:** a size (`small|mid|large`), the old Claude names as aliases (`haiku` = small, `sonnet` = mid,
  `opus` = large, so existing settings keep working), or, for non-Anthropic profiles, an exact model ID.
- **Defaults per size** from a short sourced research step (current names, tool-calling quality, how each harness is
  pointed at a provider, and which cost and model-list APIs each provider offers). Open-model defaults favour tool
  calling: mid and large from the strongest open agentic-coding models (candidates today: Kimi K3.x, DeepSeek V4.x,
  GLM-5.x), small from a model that runs on one GPU with good tool use (candidate: Qwen3.6-27B).
- **Live cost, from the providers:**
  - Actual cost is what the provider or harness reports for the run: Claude Code's `total_cost_usd`, a router's
    per-request `usage.cost` (OpenRouter returns it), or a provider's usage API where one exists.
  - Forecasts and budgets use the provider's live price list where it publishes one (for example OpenRouter's models
    endpoint), fetched when needed, cached for one day, with the fetch time shown.
  - **Unknown forecast price: ask in the chat.** When a forecast needs a model's price and no live price list has it,
    the coordinator asks you once in the chat: give the price, let superlite search the web for it (it shows what it
    found and the source, and you confirm), or skip the forecast. The answer is kept per model with its source and date
    and reused until that model's next recheck. Superlite never guesses a price.
  - Actual cost after a run: where the provider reports none, the run shows its tokens and "cost not reported by
    <provider>". Local models report $0.
- **Rechecks, and what they found, shown to you:**
  - The threshold (default 30 days) is **when superlite rechecks**, not when a model is called stale. A profile or
    a remembered price older than it is rechecked the next time it is used: the live model list where the provider
    publishes one (`/v1/models`, Ollama's `/api/tags`, Gemini's models list) and the live price list.
  - Nothing is reported when the recheck confirms the model is still offered. You are told when a model is gone or
    renamed, when a price changed, or when the recheck could not run ("could not check, last confirmed 2026-12-26");
    that line appears in `status`, `resolve`, dispatch and the run report.
  - Where a provider publishes no model list, the recheck asks you in the chat, the same way as a price: still right,
    search the web, or change it.
  - A slot whose model has no passing probe, or whose probe predates a model change, is flagged.
- **Probe:** `superlite-cli agent_roles probe <slot>` asks the slot's agent, through the harness, to read a file, make
  one edit and run one command in a scratch folder, and reports pass or fail with the step that broke.
- **Docs:** `docs/providers.md` (profiles, choosing one, connecting each harness to a local server or router, cost
  sources, staleness, the probe), and each harness reference says which profiles it can use.

## What will be built
| Part | What it does | Size | Built by |
|---|---|---|---|
| Research | Current model IDs, tool-calling evidence, harness provider setup, and each provider's cost and model-list APIs, in a sourced ledger | M | a careful helper (researcher) |
| Profile format + loader | Schema, validation, the four profiles, size/alias/exact-ID resolution | M | a careful helper |
| `provider` setting | Layers, CLI, automatic choice per harness, clear errors | S | a careful helper |
| Dispatch + host map | Dispatch lines and the Cursor/host map use the profile's model IDs | M | a careful helper |
| Live cost | Reported cost from the harness or provider; live price lists for forecasts, cached a day; $0 local; "not reported" otherwise | M | a careful helper |
| Rechecks | Recheck schedule, live model-list and price-list checks, chat questions when nothing is published, findings in status, resolve, dispatch and the report | S | a careful helper |
| Chat questions | Ask the user for an unknown price or an unlisted model (give it, web search with source, or skip); remember the answer with source and date | S | a careful helper |
| Probe | Tool-use check through the harness, result recorded | M | a careful helper |
| Docs + harness refs | providers.md, harness setup for local servers and routers | S | a fast helper |
| Tests | Unit, CLI, and a golden "no setting under Claude Code" test, with each part | | |

## How it fits together
```mermaid
flowchart LR
  H["harness id"] --> P["profile choice"]
  S["provider setting"] --> P
  P --> F["providers/name.json"]
  F --> R["roles.resolve: size to model ID"]
  R --> D["dispatch / wave0 / host map"]
  F --> C["cost: reported by provider, live prices"]
  F --> SL["recheck: model list, prices"]
  SL --> ASK["ask in chat when unknown"]
  R --> Q["agent_roles probe"]
  SL --> ST["status / dispatch / report findings"]
  Q --> ST
```

## Key code changes
A shipped profile (model IDs filled by the research step; no prices):
```json
{"name": "openai-compatible", "checked": "2026-12-26", "sources": ["..."],
 "base_url": "http://localhost:11434/v1", "api_key_env": null,
 "sizes": {"small": "qwen3.6-27b", "mid": "<research>", "large": "<research>"},
 "effort": {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"},
 "cost_source": "usage.cost", "price_list_url": "/models", "models_url": "/models",
 "tool_calling": {"small": "probe-required", "mid": "good", "large": "good"}}
```
How a run's cost is found, in order:
```python
def run_cost(run) -> Cost:
    if run.harness_reported_cost is not None:        # e.g. Claude Code total_cost_usd
        return Cost(run.harness_reported_cost, source="harness")
    if run.provider_reported_cost is not None:       # e.g. OpenRouter usage.cost per request, summed
        return Cost(run.provider_reported_cost, source=run.provider)
    if run.profile.local:
        return Cost(0.0, source="local")
    return Cost(None, source=f"not reported by {run.provider}", tokens=run.tokens)  # never a guess
```

## How it gets built
```mermaid
flowchart LR
  A["Wave 1: research ledger"] --> B["Wave 2: profile format + loader"]
  B --> C["Wave 3: provider setting"]
  B --> D["Wave 3: dispatch + host map"]
  B --> E["Wave 3: live cost"]
  B --> F["Wave 3: rechecks, chat questions, probe"]
  C --> G["Wave 4: docs + harness refs"]
  D --> G
  E --> G
  F --> G
  G --> H["Final review"]
```

## Decisions you can change
- **Where it goes:** a new branch and PR from `main` after #98 merges (default) | stacked on #98 now.
- **Profiles shipped:** anthropic, openai, google, openai-compatible (default) | also named router presets (openrouter,
  together, groq) as thin copies of openai-compatible.
- **Exact model IDs:** allowed for non-Anthropic profiles (default) | sizes only everywhere.
- **Local cost:** $0 (default) | "not reported".
- **Unknown forecast price:** ask you in the chat: give it, web search (shown with its source, you confirm), or skip
  (your direction). Today's `config/models.json` stops being a price source.
- **Recheck interval:** 30 days (default) | your number. It schedules a recheck; it does not mark a model stale.
- **Probe:** opt-in command plus the warnings (default) | required before a non-default model can dispatch.
- **Run the whole test suite at finish?** no, affected tests only (default) | yes.

## Risks
- **Model names and prices change.** Picks and remembered prices carry a source and a date; they are rechecked on the
  interval, and you hear only what changed or could not be checked.
- **A question in the chat needs you.** Price and model questions are asked once per model and remembered; in AI
  orchestrator mode the run skips the forecast instead of waiting, and says so.
- **A web search can find a wrong price.** Superlite shows the source and waits for your confirmation before using it.
- **Some providers report no cost or no prices.** Then superlite says so and shows tokens instead of guessing. A plan's
  `**Budget-usd:**` cap warns that it cannot be enforced for that provider rather than enforcing a guessed number.
- **Live lookups need the network and can fail.** Price lists and model lists are fetched only when needed, cached a
  day, and a failed fetch is shown as "could not check" with the cached age; it never blocks a dispatch.
- **Superlite does not call models itself**: the harness does. A profile only works where the harness can reach that
  provider (OpenCode, Pi and Codex accept custom OpenAI-compatible endpoints; Claude Code needs a translating proxy such
  as LiteLLM). The research verifies each; the docs show the setup; unsupported pairs warn.
- **Tool calling depends on serving, not only the model** (chat template, quantisation, the server's tool parser), so the
  probe runs through your real setup.
- **Behaviour drift under Claude.** A golden test: with no setting under Claude Code every slot and dispatch line equals
  today's. Cost reporting there switches from the price file to Claude Code's own reported cost, on purpose.
- **The probe spends tokens and runs a command.** Only when asked, in a scratch folder, with a fixed harmless task.

## Out of scope
- Superlite calling model APIs to run agents, or managing servers (starting Ollama, downloading models).
- Auto-switching models when a probe fails or a model disappears.
- Benchmarking models beyond the pass/fail tool-use probe.

## How we will know it works
- With no setting under Claude Code: `agent_roles status` and dispatch output are unchanged (golden test), and the run
  report's cost equals Claude Code's reported `total_cost_usd`.
- Under Codex with no setting, `resolve implement.standard` prints the OpenAI mid model; `set provider
  openai-compatible base_url=...` makes it print the open mid model.
- `set fix.tier3 model=qwen3.6-27b` works on openai-compatible and is refused on anthropic with a clear message.
- A run through OpenRouter shows the cost OpenRouter reported; a local run shows $0; a provider that reports no cost
  shows tokens and "cost not reported by <provider>".
- With a profile checked 45 days ago, the next use rechecks it: a model still offered prints nothing; one the provider
  no longer lists gets a warning in `status`, dispatch and the report; a failed lookup shows "could not check, last
  confirmed <date>" and dispatch still runs.
- A forecast for a model with no live price asks in the chat; "search" shows a price with its source for you to
  confirm; the confirmed price is reused until the next recheck.
- `agent_roles probe review` passes against a working local model and fails, naming the step, against one that cannot
  call tools.
- Full test suite green apart from the known baseline failures.

## Rough time and cost
About 9 to 11 tasks after the research step, about 4 in parallel: roughly 45 to 80 minutes and $7 to $14. Rough until
the machine plan is linted; the research step is about 10 minutes of that.
