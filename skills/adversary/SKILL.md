---
name: adversary
description: Use when the user wants a superlite build's pull request held to its plan (or a ticket or doc) until it merges - hands off to the optional adversary plugin, which audits the PR, acts on review-only comments such as Copilot's, pushes fixes and keeps watching.
---

# adversary (bridge)

`adversary` is an optional plugin: superlite does not ship it or need it, and nothing else in superlite depends on it. This skill only hands off to it. Arguments pass through: `[contract source] [PR number] [--push] [--check | --status | --stop] [--approve-contract]`.

1. **Installed?** If `adversary:adversary` is in your skill list, go on. If not, stop and tell the user it is optional and how to add it:
   ```
   /plugin install adversary@superlite-dev
   ```
2. **Pass-through modes.** `--status` or `--stop`: skip steps 3 and 4. No source while `.adversary/contract.md` exists: skip them too only if that contract was made for this PR (its source or log names this repository's PR number; a branch name is not enough, since a new PR can reuse a branch); otherwise go on to step 3.
3. **Contract.** If the user named a source, use it. If not, use this run's plan: the `plan` field of `.superlite/checkpoints.json` while the run is live; after `finish`, the `plan` field of `run.json` in the run's archive folder. Find that folder from the `run: archived to <dir>` line `finish` printed; else among `.superlite/runs/*/run.json` in the main checkout, the newest whose `checkout` is this checkout or whose `slug` matches the PR's head branch (`superlite/sessions/<slug>`; shipping removes the feature worktree, so `checkout` may name a folder that is gone). No match, or several runs that fit equally: ask which run. A recorded plan under `.superlite/` was moved into the archive with the run: read the same file name in the archive folder. Field missing or null (no checkpoint yet, or `finish` ran without `--plan`): use `.superlite/plan.md` for a live run, `<archive>/plan.md` for an archived one, if it exists. No plan found: ask for the source (plan path, ticket or doc).
4. **Approval.** Live run: `bash <skill-dir>/../swarm/scripts/superlite-cli orchestrator status`. Archived run: read `mode` from the `orchestrator.json` in that same archive folder (`finish` moves it there, so live status says "not set"); if the archive has none (`finish` keeps it live while a feature prototype is open), use live `orchestrator status`. Human: add `--approve-contract`. AI or not set: leave it out.
5. **Hand off.** Invoke `adversary:adversary` with the Skill tool and the arguments from steps 2 to 4, then follow it. Do not add `--push` yourself: only the user grants it.

While a superlite run is open, adversary keeps its notes in `.adversary/` and stays off `.superlite/` and the run's agents.
