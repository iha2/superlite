---
description: First-run check: toolchain, test command, model tiers, and conflicts with other plugins.
argument-hint: ""
---

Check and report, changing nothing without a yes:
- the project language and test command (`superlite-cli testcmd`, `test-cmd.json` or detection) and that it runs;
- Python 3.10+ for the `superlite-cli` tools;
- the model tiers in `config/models.json` and `config/routing.json`;
- agent roles: `superlite-cli agent_roles check` (overrides, required tools); set with `agent_roles set <slot> key=value... [--global]`, remove with `unset <slot> [key...] [--global]`;
- whether a superlite run has superpowers suspended (`.superlite/peers.json`); it stays suspended until `superlite-cli finish`, then superpowers can be used again;
- whether `.superlite/` is gitignored;
- whether `innomd` is on PATH (recommended: the runs pane reads plans with it). If it is missing, offer `uv tool install innomd==0.5.1` and run it only on a yes; otherwise the built-in plan viewer is used.
Give a pass or fix line for each.
