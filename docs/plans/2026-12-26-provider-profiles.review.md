# Provider profiles: review plan

## Summary
Agent roles (PR #98) let each slot pick an agent, model and effort, but the model values are Claude tiers
(`haiku`, `sonnet`, `opus`) and costs use Claude prices, so the defaults only make sense under Claude. This adds
**provider profiles**: the three tiers become sizes (small, mid, large) and a profile maps each size to a real model ID
and price for one provider. Superlite ships profiles for Anthropic (today's behaviour), OpenAI (Codex / ChatGPT),
Google (Gemini) and one generic **OpenAI-compatible** profile that covers local servers (Ollama, LM Studio, vLLM,
llama.cpp) and hosted routers (OpenRouter, Together, Groq, Fireworks). For open models the defaults are chosen for
reliable tool calling, and a new probe checks that a configured model can actually use tools on your setup.
With no setting under Claude Code, nothing changes.

## What you will get
- Profiles in `skills/swarm/config/providers/<name>.json`, each with: the three sizes and their model IDs, effort mapping,
  prices (or `null` for local, reported as $0), a `checked` date and its sources, and for `openai-compatible` a
  `base_url` and `api_key_env`.
- Profile choice: automatic from the harness (claude-code → anthropic, codex → openai, gemini → google, others →
  their native provider or `inherit`), overridable by a new `provider` setting (global or project, same layers as
  agent roles): `superlite-cli agent_roles set provider openai-compatible base_url=http://localhost:11434/v1`.
- Slot `model` accepts a size (`small|mid|large`), the old Claude names as aliases (`haiku`=small, `sonnet`=mid,
  `opus`=large, so existing settings keep working), or, for non-Anthropic profiles, an exact model ID.
- Defaults per size, from a short sourced research step (current names, prices, tool-calling quality, and how each
  harness is pointed at a provider). Open-model defaults favour tool calling: large and mid from the strongest
  open agentic-coding models (candidates today: Kimi K3.x, DeepSeek V4.x, GLM-5.x), small from a model that runs on one
  GPU with good tool use (candidate: Qwen3.6-27B). Each pick records why and when it was checked.
- `superlite-cli agent_roles probe <slot>`: asks the slot's agent, through the harness, to read a file, make one edit and
  run one command in a scratch folder, and reports pass/fail with what went wrong. `status` warns for slots whose
  model has no passing probe on record.
- Cost reports price runs with their profile's prices; local models cost $0; an unknown model is "unpriced" instead of
  guessed as sonnet.
- Docs: `docs/providers.md` (profiles, choosing one, connecting each harness to a local server or router, the probe),
  and each harness reference says which profiles it can use.

## What will be built
| Part | What it does | Size | Built by |
|---|---|---|---|
| Research | Current model IDs, prices, tool-calling evidence, harness provider setup; a sourced ledger | M | a careful helper (researcher) |
| Profile format + loader | Schema, validation, the four shipped profiles, size/alias/exact-ID resolution | M | a careful helper |
| `provider` setting | Layers, CLI, auto-pick per harness, clear errors | S | a careful helper |
| Dispatch + host map | Dispatch lines and the Cursor/host job map use the profile's model IDs | M | a careful helper |
| Cost | Prices from the run's profile; $0 local; "unpriced" for unknown | S | a careful helper |
| Probe | Tool-use smoke test through the harness, result recorded, `status` warning | M | a careful helper |
| Docs + harness refs | providers.md, harness setup for local servers and routers | S | a fast helper |
| Tests | Unit, CLI, golden "no setting = today" test | with each part | |

## How it fits together
```mermaid
flowchart LR
  H["harness id"] --> P["profile choice"]
  S["provider setting"] --> P
  P --> F["providers/name.json"]
  F --> R["roles.resolve: size to model ID"]
  R --> D["dispatch / wave0 / host map"]
  F --> C["cost: profile prices"]
  R --> Q["agent_roles probe"]
  Q --> ST["status: probe warnings"]
```

## Key code changes
A shipped profile (values filled by the research step):
```json
{"name": "openai-compatible", "checked": "2026-12-26",
 "base_url": "http://localhost:11434/v1", "api_key_env": null,
 "sizes": {"small": "qwen3.6-27b", "mid": "<research>", "large": "<research>"},
 "effort": {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"},
 "prices": null, "tool_calling": {"small": "probe-required", "mid": "good", "large": "good"},
 "sources": ["..."]}
```
How a slot's model is resolved:
```python
def model_for(slot_model: str, profile: dict) -> str:
    size = ALIASES.get(slot_model, slot_model)      # haiku->small, sonnet->mid, opus->large
    if size in ("small", "mid", "large"):
        return profile["sizes"][size]
    if profile["name"] == "anthropic":
        raise RolesError("anthropic takes sizes or haiku/sonnet/opus only")
    return slot_model                               # an exact ID for other providers
```

## How it gets built
```mermaid
flowchart LR
  A["Wave 1: research ledger"] --> B["Wave 2: profile format + loader"]
  B --> C["Wave 3: provider setting"]
  B --> D["Wave 3: dispatch + host map"]
  B --> E["Wave 3: cost"]
  B --> F["Wave 3: probe"]
  C --> G["Wave 4: docs + harness refs"]
  D --> G
  E --> G
  F --> G
  G --> H["Final review"]
```

## Decisions you can change
- **Where it goes:** a new branch and PR from `main` after #98 merges (default) | stacked on #98 now.
- **Profiles shipped:** anthropic, openai, google, openai-compatible (default) | add named router presets (openrouter,
  together, groq) as thin copies of openai-compatible.
- **Exact model IDs:** allowed for non-Anthropic profiles (default) | sizes only everywhere.
- **Local cost:** $0 (default) | "unknown".
- **Probe:** opt-in command plus a `status` warning (default) | required before a non-default model can dispatch.
- **Open-model defaults:** picked for tool calling, per the research, each with a checked date (your direction).
- **Run the whole test suite at finish?** no, affected tests only (default) | yes.

## Risks
- **Model names go stale fast.** Every pick carries a `checked` date and sources; `status` notes profiles older than
  90 days; the probe is the real check.
- **Superlite does not call models itself**: the harness does. A profile only works where the harness can reach that
  provider (OpenCode, Pi and Codex accept custom OpenAI-compatible endpoints; Claude Code needs a translating proxy such
  as LiteLLM). The research verifies each; the docs show the setup; unsupported pairs warn.
- **Tool calling depends on serving, not only the model** (chat template, quantisation, the server's tool parser). The
  probe runs through your real setup for that reason.
- **Behaviour drift under Claude.** A golden test: with no setting under Claude Code every slot, dispatch line and
  cost equals today's.
- **The probe spends tokens and runs a command.** It runs only when asked, in a scratch folder, with a fixed harmless
  task, and never on a dispatch.

## Out of scope
- Superlite calling model APIs directly or managing servers (starting Ollama, downloading models).
- Auto-switching models when a probe fails.
- Benchmarking models beyond the pass/fail tool-use probe.

## How we will know it works
- With no setting under Claude Code: `agent_roles status`, dispatch output and cost are unchanged (golden test).
- Under Codex with no setting, `resolve implement.standard` prints the OpenAI mid model; `set provider
  openai-compatible base_url=...` makes it print the open mid model.
- `set fix.tier3 model=qwen3.6-27b` works on openai-compatible and is refused on anthropic with a clear message.
- `agent_roles probe review` against a working local model passes; against a model that cannot call tools it fails
  with the step that broke; `status` warns until a probe passes.
- A run on a local model reports $0; an unknown model is shown as unpriced.
- Full test suite green apart from the known baseline failures.

## Rough time and cost
About 8 to 10 tasks after the research step, about 4 in parallel: roughly 40 to 70 minutes and $6 to $12. This is
a rough range until the machine plan is linted; the research step is about 10 minutes of that.
