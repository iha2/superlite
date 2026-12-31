# provider-profiles: machine plan

**Review plan:** docs/plans/2026-12-26-provider-profiles.review.md
**Goal:** sizes (small, mid, large) mapped per provider profile to real model IDs; live cost from providers (never a shipped price file), chat questions when a price or model is unknown, rechecks on an interval, and a tool-use probe.
**Architecture:** new `providers.py` (profiles), `prices.py` (price store, live price lists, PRICE NEEDED lines, `prices` CLI), `recheck.py` (model-list rechecks, RECHECK lines), `probe.py` (tool-use probe). `roles.py`/`agent_roles.py` gain the provider setting, size/alias/exact-ID models and the new CLI verbs; cost, metrics, predict, plan_lint, report, dispatch and host_models read them.
**Tech stack:** Python 3.10+, stdlib only (urllib for HTTP); pytest (`tests/scripts`).
**Detail:** contracts
**Full suite:** no
**Target-min:** 20
**Ignore:** .superlite/, __pycache__/

## Global constraints

- Scripts in `skills/swarm/scripts/`, tests in `tests/scripts/` (import via `sys.path.insert(0, SCRIPTS)`), stdlib only, LF, nesting at most 3 (`test_code_shape_rules.py`), no broad `except Exception`, `.superlite` spelled only via `state`.
- Sizes `small mid large`; aliases `haiku=small sonnet=mid opus=large` (old settings keep working).
- Profiles `skills/swarm/config/providers/<name>.json`, names `anthropic openai google openai-compatible`. Keys: `name`, `checked` (YYYY-MM-DD), `sources` (list of urls), `sizes` {small,mid,large: id}, optional `sizes_local` (used when base_url host is localhost/127.0.0.1/::1), `effort` {low..max: value or null}, `models_url` (path or url, or null), `price_list_url` (or null), `api_key_env` (or null), `base_url` (or null), `local` (bool), `notes`. No prices anywhere.
- Shipped values (research ledger `.superlite/research/provider-profiles/ledger.json`, checked 2026-12-27):
  anthropic sizes haiku/sonnet/opus (passed as today), models_url `https://api.anthropic.com/v1/models`, api_key_env `ANTHROPIC_API_KEY`;
  openai small `gpt-6-luna` mid `gpt-6.2-sol` large `gpt-6.3-astra`, effort low medium high xhigh max, models_url `https://api.openai.com/v1/models`, api_key_env `OPENAI_API_KEY`;
  google small `gemini-3.5-flash-lite` mid `gemini-helium` large `gemini-4-carbon`, models_url `https://generativelanguage.googleapis.com/v1beta/models`, api_key_env `GEMINI_API_KEY`, notes: Gemini CLI was replaced by Antigravity CLI (2026-06-18);
  openai-compatible base_url `https://openrouter.ai/api/v1`, sizes small `qwen/qwen3.8-27b` mid `deepseek/deepseek-v4.1-flash` large `deepseek/deepseek-v4-pro-0813`, sizes_local small `qwen3.8:27b` mid `deepseek-v4.1-flash:cloud` large `deepseek-v4-pro:0813-cloud`, models_url `/models`, price_list_url `/models` (OpenRouter pricing per token), api_key_env `OPENROUTER_API_KEY`, notes: picked for tool calling, vendor-reported evidence only.
- Harness to profile: `claude-code anthropic`, `codex openai`, `gemini google`, `antigravity google`, every other harness `anthropic` (today's tier names) unless the `provider` setting says otherwise.
- `provider` setting: in the same files as agent roles, top-level key `provider` = {`name`, `base_url`, `api_key_env`, `recheck_days`}, per field env > project > global > harness default; `recheck_days` default 30.
- Home files (`history.home()`): `model-prices.json` {key: {input, output, cache_read, cache_write, source, date}} (USD per million tokens; key = exact model id or anthropic size alias), `price-cache.json` {url: {fetched, prices}}, `model-checks.json` {provider: {confirmed, models, error}}, `probe-results.json` {"provider|model|agent": {result, step, date}}.
- HTTP: `urllib.request`, timeout 5 s, never raises to callers (returns `(None, "<reason>")`); API key from `os.environ[api_key_env]` when set, never printed.
- Line formats (exact prefixes; the coordinator acts on them):
  `PRICE NEEDED: model=<id> provider=<p>: ask the user in the chat: give the price, search the web (show the source, they confirm) or skip; then: superlite-cli prices set <id> input=<usd/Mtok> output=<usd/Mtok> source=<user|url>`
  `RECHECK: <provider> no longer lists <id> (<slot>)` · `RECHECK: <provider> could not check models (<reason>), last confirmed <date|never>` · `RECHECK ASK: <provider> publishes no model list: ask the user whether <id> (<slot>) is still right, or search the web; then: superlite-cli agent_roles recheck confirm <provider>`
  `PROBE NEEDED: <slot> model <id> has no passing probe: superlite-cli agent_roles probe <slot>`
- Nothing is printed for a model a recheck confirms. Errors start `agent_roles: ` or `prices: `, exit 2.
- With no settings under Claude Code: resolve, dispatch and wave0 output unchanged.

## Main diagram

```mermaid
flowchart LR
  PF["config/providers"] --> PR["providers.py"]
  PR --> RO["roles.resolve: model_id"]
  RO --> CLI["agent_roles CLI"]
  RO --> DI["dispatch / host_models"]
  PX["prices.py"] --> CO["cost / metrics"]
  PX --> FO["predict / lint / report"]
  RC["recheck.py"] --> CLI
  RC --> DI
  PB["probe.py"] --> CLI
```

## Task graph

```mermaid
flowchart LR
  T1[providers]
  T2[prices]
  T3[rechecks]
  T4[probe]
  T5[roles provider and models]
  T6[agent_roles CLI]
  T7[actual cost]
  T8[forecasts]
  T9[dispatch and host map]
  T10[docs]
  %% taskgraph
```

## Package: library

App type: library. Categories: state, file, protocol. Risks: network failure, stale cache, bad JSON in home files, unknown profile.
**Probe entry:** run=bash skills/swarm/scripts/superlite-cli prices show

### T1 providers · Complexity 3 · Est. context 35k
**Owns:** skills/swarm/scripts/providers.py, skills/swarm/config/providers/anthropic.json, skills/swarm/config/providers/openai.json, skills/swarm/config/providers/google.json, skills/swarm/config/providers/openai-compatible.json, tests/scripts/test_providers.py
**Components:** 2
**LOC owned:** 180
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Produces:** providers.SIZES: tuple · providers.ALIASES: dict · providers.ProviderError · providers.names() -> tuple · providers.load(name: str) -> dict · providers.for_harness(harness: str) -> str · providers.size_of(value: str) -> str | None · providers.model_id(profile: dict, value: str, base_url: str | None = None) -> str · providers.effort_value(profile: dict, effort: str) -> str | None · providers.is_local(base_url: str | None) -> bool
  e.g. model_id(load("openai"), "sonnet") -> "gpt-6.2-sol"; model_id(load("openai"), "large") -> "gpt-6.3-astra"
  e.g. model_id(load("openai-compatible"), "small", "http://localhost:11434/v1") -> "qwen3.8:27b"; model_id(load("openai-compatible"), "qwen/qwen3.8-27b") -> "qwen/qwen3.8-27b"
  e.g. model_id(load("anthropic"), "mid") -> "sonnet"; model_id(load("anthropic"), "gpt-6-luna") raises ProviderError("anthropic takes small, mid, large or haiku, sonnet, opus")
**Review Focus:** `test_shipped_profiles_valid` (every file loads, has all keys, no price fields); `test_unknown_profile_error` names the allowed ones; `test_for_harness_map`; `test_effort_map_openai_max`; `test_is_local_hosts`; `test_bad_profile_json_error`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `ProviderError(ValueError)`. Validation of a profile file names the file and key. Values from Global constraints verbatim.

### T2 prices · Complexity 4 · Est. context 40k
**Owns:** skills/swarm/scripts/prices.py, tests/scripts/test_prices.py
**Components:** 2
**LOC owned:** 230
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Produces:** prices.price_for(model: str, profile: dict | None = None, base_url: str | None = None) -> dict | None · prices.needed_line(model: str, provider: str) -> str · prices.remember(model: str, input: float, output: float, source: str, cache_read: float | None = None) -> None · prices.due(model: str, days: int = 30) -> bool · prices.main(argv: list | None = None) -> int
  e.g. price_for("gpt-6.2-sol") -> None (nothing remembered, no live list)
  e.g. after remember("gpt-6.2-sol", 2.0, 10.0, "user"): price_for("gpt-6.2-sol") -> {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5, "source": "user", "date": "2026-12-27"}
  e.g. price_for("qwen3.8:27b", load("openai-compatible"), "http://localhost:11434/v1") -> {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0, "source": "local", "date": "<today>"}
**Review Focus:** `test_live_openrouter_prices_cached_a_day` (fake urlopen; pricing per token ×1e6); `test_network_failure_returns_none`; `test_project_superlite_json_price_wins` (project_config overlay counts as user-given); `test_prices_cli_set_show_unset`; `test_needed_line_format`; `test_corrupt_home_file_error`; `test_due_after_days`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** order: project `superlite.json` models overlay, remembered (`model-prices.json`), live list (profile `price_list_url` relative to base_url), local zero; else None. cache_read defaults to input×0.1, cache_write to input×1.25 when not given. CLI `prices show|set <model> input= output= [cache_read=] source=|unset <model>`; superlite-cli comment lists `prices`.

### T3 rechecks · Complexity 4 · Est. context 38k
**Owns:** skills/swarm/scripts/recheck.py, tests/scripts/test_recheck.py
**Components:** 1
**LOC owned:** 200
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Produces:** recheck.list_models(profile: dict, base_url: str | None = None) -> tuple · recheck.findings(provider: str, profile: dict, slots: dict, base_url: str | None = None, days: int = 30) -> list · recheck.confirm(provider: str, models: list | None = None) -> None
  e.g. findings("openai", load("openai"), {"fix.tier1": "gpt-6.2-sol"}) -> [] when the live list contains it, or when confirmed within days
  e.g. findings(...) -> ["RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"] when the list lacks it
  e.g. findings(...) -> ["RECHECK: openai could not check models (HTTP 401), last confirmed never"] on failure
**Review Focus:** `test_not_due_returns_nothing` (no network call); `test_ollama_tags_and_openai_models_shapes`; `test_no_models_url_asks`; `test_failure_keeps_last_confirmed`; `test_confirm_records_today`; `test_gemini_models_name_prefix` (`models/` stripped).
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** list_models returns (ids | None, reason). Shapes: `{"data":[{"id"}]}`, `{"models":[{"name"}]}` (Ollama tags, Gemini `models/<id>`). Gemini key via `?key=`, others `Authorization: Bearer`, Anthropic `x-api-key` + `anthropic-version`.

### T4 probe · Complexity 3 · Est. context 30k
**Owns:** skills/swarm/scripts/probe.py, tests/scripts/test_probe_roles.py
**Components:** 1
**LOC owned:** 140
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Produces:** probe.prepare(slot: str, resolved: dict, cwd: Path) -> dict · probe.check(folder: Path) -> dict · probe.status(provider: str, model: str, agent: str) -> dict | None
  e.g. prepare("review", r, cwd) -> {"folder": ".superlite/probes/roles/review-<stamp>", "nonce": "a1b2c3", "line": "Agent(subagent_type=\"superlite:package-reviewer\", model=\"sonnet\", description=\"probe review\", prompt=\"...\")"}
  e.g. check(folder) -> {"result": "pass", "step": None} or {"result": "fail", "step": "edit: probe.txt still says PROBE-START"}
**Review Focus:** `test_prepare_writes_files_and_line`; `test_check_pass_records_result`; `test_check_fail_names_step` (read, edit, run); `test_status_by_provider_model_agent`; `test_folder_under_run_dir`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** the task: read probe.txt, replace PROBE-START with PROBE-OK-<nonce>, run `echo ran-<nonce> > ran.txt` in the folder, reply DONE. Folder via `state.path(cwd, "probes")/roles/...`. Results in home `probe-results.json`.

## Package: integration

App type: CLI. Categories: protocol, state. Risks: Claude behaviour drift; an unknown price crashing lint or report.
**Probe entry:** run=bash skills/swarm/scripts/superlite-cli agent_roles status

### T5 roles provider and models · Complexity 5 · Est. context 45k
**Owns:** skills/swarm/scripts/roles.py, tests/scripts/test_roles_provider.py
**Components:** 2
**LOC owned:** 170
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** providers.model_id(profile: dict, value: str, base_url: str | None = None) -> str (T1)
**Produces:** roles.provider(cwd: Path, harness: str = "claude-code") -> dict
  e.g. provider(cwd) -> {"name": "anthropic", "base_url": None, "api_key_env": "ANTHROPIC_API_KEY", "recheck_days": 30, "sources": {"name": "harness", ...}}
  e.g. with project {"provider": {"name": "openai-compatible", "base_url": "http://localhost:11434/v1"}}: provider(cwd)["name"] -> "openai-compatible", ["sources"]["base_url"] -> "project"
**Review Focus:** `test_model_accepts_sizes_aliases_and_ids`; `test_anthropic_refuses_exact_id`; `test_resolve_has_model_id_and_provider` (resolve adds `provider`, `model_id`, `effort_value`); `test_dispatch_suffix_prints_model_id_for_non_anthropic`; `test_no_settings_resolve_unchanged`; `test_provider_layers_and_errors`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `_check_value` model: a size, alias, or printable ASCII id without spaces; profile-dependent refusal at resolve (RolesError wrapping ProviderError, naming the layer). Provider key validated: name in providers.names(), recheck_days int 1..365. `dispatch_suffix` prints `model=<model_id>` (anthropic: unchanged tier name).

### T6 agent_roles CLI · Complexity 4 · Est. context 40k
**Owns:** skills/swarm/scripts/agent_roles.py, tests/scripts/test_agent_roles_provider_cli.py, skills/swarm/scripts/superlite-cli
**Components:** 1
**LOC owned:** 160
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** roles.provider(cwd: Path, harness: str = "claude-code") -> dict (T5) · recheck.findings(provider: str, profile: dict, slots: dict, base_url: str | None = None, days: int = 30) -> list (T3) · probe.prepare(slot: str, resolved: dict, cwd: Path) -> dict (T4) · probe.check(folder: Path) -> dict (T4)
**Review Focus:** `test_set_provider_and_status`; `test_status_prints_recheck_and_probe_lines`; `test_probe_prepare_and_check`; `test_recheck_confirm`; `test_provider_errors_exit2`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** verbs: `set provider name=<p> [base_url=] [api_key_env=] [recheck_days=] [--global]`, `unset provider [--global]`, `probe <slot>` (prints the Agent line and `then: superlite-cli agent_roles probe <slot> --check <folder>`), `probe <slot> --check <folder>`, `recheck [--now]`, `recheck confirm <provider>`. `status` adds `provider:` line, RECHECK lines (when due) and PROBE NEEDED lines (non-default model without a passing probe for that provider/model/agent).

### T7 actual cost · Complexity 4 · Est. context 45k
**Owns:** skills/swarm/scripts/cost.py, skills/swarm/scripts/metrics.py, skills/swarm/config/models.json, tests/scripts/test_cost_live_prices.py
**Components:** 2
**LOC owned:** 120
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** prices.price_for(model: str, profile: dict | None = None, base_url: str | None = None) -> dict | None (T2) · prices.needed_line(model: str, provider: str) -> str (T2)
**Review Focus:** `test_host_usd_used_as_is`; `test_rates_from_price_for_not_file`; `test_unpriced_row_reports_tokens` (usd None, source `not reported by <provider>`); `test_models_json_has_no_prices` (speeds only); `test_existing_cost_tests_pass`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `metrics.load_prices()` returns price tuples only for models price_for knows (by family alias for Claude); callers treat a missing price as unpriced, never `sonnet`. models.json keeps `output_tps` per model and `reference_model`.

### T8 forecasts · Complexity 4 · Est. context 45k
**Owns:** skills/swarm/scripts/predict.py, skills/swarm/scripts/plan_lint.py, skills/swarm/scripts/report.py, tests/scripts/test_forecast_prices.py
**Components:** 2
**LOC owned:** 120
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** prices.price_for(model: str, profile: dict | None = None, base_url: str | None = None) -> dict | None (T2) · prices.needed_line(model: str, provider: str) -> str (T2)
**Review Focus:** `test_forecast_unavailable_prints_price_needed`; `test_lint_line_without_prices`; `test_report_without_prices`; `test_forecast_with_remembered_price`; existing predict/lint/report tests pass.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** `load_models` merges prices from price_for per model name (speeds from models.json); `cost_from` returns usd None when the model has no price; totals sum known parts and carry `unpriced: [models]`. Lint prints `forecast unavailable (no price for: …)` plus one PRICE NEEDED line per model instead of `$x.xx`.

### T9 dispatch and host map · Complexity 3 · Est. context 35k
**Owns:** skills/swarm/scripts/dispatch.py, skills/swarm/scripts/host_models.py, tests/scripts/test_dispatch_providers.py
**Components:** 2
**LOC owned:** 70
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Consumes:** recheck.findings(provider: str, profile: dict, slots: dict, base_url: str | None = None, days: int = 30) -> list (T3)
**Review Focus:** `test_dispatch_prints_recheck_lines_to_stderr_when_due`; `test_dispatch_unchanged_without_settings`; `test_host_job_from_size_or_model_id`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** dispatch prints due RECHECK lines on stderr (never blocks). host_models `_MODEL_JOB` keyed by size; a printed model id maps through T1's `providers.size_of(value)` and the profile's sizes (signature in T1 Produces).

## Package: docs

App type: docs. Categories: none.
**Probe entry:** run=bash skills/swarm/scripts/superlite-cli agent_roles status

### T10 docs · Complexity 2 · Est. context 45k
**Owns:** docs/providers.md, docs/agent-roles.md, skills/swarm/SKILL.md, skills/using-superlite/references/claude-code-tools.md, skills/using-superlite/references/codex-tools.md, skills/using-superlite/references/cursor-tools.md, skills/using-superlite/references/gemini-tools.md, skills/using-superlite/references/hermes-tools.md, skills/using-superlite/references/muse-tools.md, skills/using-superlite/references/antigravity-tools.md, skills/using-superlite/references/pi-tools.md, README.md, tests/scripts/test_providers_docs.py
**Components:** 2
**LOC owned:** 160
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_providers_doc_lists_profiles_and_lines` (structure: a table of the four profiles from the JSON files; the four line prefixes documented); `test_swarm_says_how_to_handle_lines` (PRICE NEEDED, RECHECK, RECHECK ASK, PROBE NEEDED: ask the user in the chat).
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** providers.md: profiles, choosing one, connecting each harness (from the research ledger: Codex `model_providers` base_url/env_key, OpenCode providers baseURL, Pi models.json baseUrl, Hermes model.provider custom, Claude Code needs an Anthropic-format proxy such as LiteLLM, Gemini CLI replaced by Antigravity), cost sources, rechecks, probe, the chat questions. SKILL.md: one short bullet on acting on the four line types.

### T11 existing price tests and profile sources (follow-up) · Complexity 2 · Est. context 30k
**Owns:** tests/scripts/test_run_widget.py, tests/scripts/test_metrics_history.py, tests/scripts/test_cost_live.py, tests/scripts/test_plan_tools.py, tests/scripts/test_project_config.py, tests/scripts/conftest.py, skills/swarm/scripts/routing.py
**Components:** 1
**LOC owned:** 60
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_existing_price_tests_use_remembered_prices`: the existing tests that asserted shipped Claude prices give their prices through `prices.remember` in an isolated `SUPERLITE_HOME` (a shared fixture), keeping their numeric assertions; `test_models_file_has_current_prices` becomes `test_models_file_has_no_prices`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** follow-up fix task: the shipped price file no longer carries prices (T7). The profiles' `sources` placeholders are replaced with the research ledger URLs by the coordinator's fixer under this task.

### T12 forecast lines module (follow-up) · Complexity 1 · Est. context 25k
**Owns:** skills/swarm/scripts/forecast_lines.py, tests/scripts/test_forecast_lines.py
**Components:** 1
**LOC owned:** 50
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_lint_forecast_lines_moved`: plan_lint's forecast-unavailable and PRICE NEEDED helpers live in forecast_lines.py with the same output; plan_lint.py is under 600 lines (`test_no_file_over_600_lines`).
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** follow-up fix task (F-T8-1): plan_lint.py grew to 605 lines with T8; move the provider/forecast helpers (`_run_provider`, `_price_needed` and the forecast-unavailable line) into forecast_lines.py and import them in plan_lint.py.

### T13 bench reference prices and budget test (follow-up) · Complexity 1 · Est. context 25k
**Owns:** bench/harness.py, bench/reference_prices.json, bench/mechanical_ab.py, tests/scripts/test_promises.py, tests/bench/test_real_formats.py
**Components:** 1
**LOC owned:** 40
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `tests/bench` collects again (bench prices from bench/reference_prices.json, dated, bench-only); `test_d37_a_soft_budget_warns_at_70_and_stops_at_100` gets its price through the remembered-price fixture.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** follow-up fix task (F-T7-1): runtime cost never reads a shipped price file; the benchmark harness replays past runs and needs fixed, dated reference prices for comparable results, so it reads its own bench/reference_prices.json (the 340edca table, labelled with its date). Do not touch bench/results.

### T14 deep-review fixes (follow-up) · Complexity 3 · Est. context 40k
**Owns:** skills/swarm/scripts/budget.py, skills/swarm/scripts/history.py, skills/swarm/scripts/rates.py, tests/scripts/test_prices_flow.py, tests/scripts/test_unpriced_flow.py, tests/scripts/test_report.py
**Components:** 2
**LOC owned:** 120
**Tests:** fast
**Kind:** design
**Model:** sonnet
**Review Focus:** `test_budget_unenforceable_when_unpriced`; `test_history_means_skip_unpriced`; `test_unmocked_openrouter_price_flow`.
**Steps:** failing tests, run FAIL, implement, run PASS
**Notes:** follow-up fix task for the deep reviews (fix notes F-Q-1..4): unknown cost is never $0, live prices and local $0 actually apply, budgets say when a cap cannot be enforced.

## Review Focus

Per package above.

Ruling: [scope] plan over the 15k cap - ten tasks with exact line formats and research values; the prime stays slim - a larger prime per agent.
Ruling: [scope] stacked on PR #98 per the user's choice (option 2) - it ships with agent roles - a larger PR to review.
