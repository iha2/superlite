---
name: adversary
description: Use when the user wants a superlite build's pull request held to its plan (or a ticket or doc) until it merges - hands off to the optional adversary plugin, which audits the PR, acts on review-only comments such as Copilot's, pushes fixes and keeps watching.
---

# adversary (bridge)

`adversary` is an optional plugin: superlite does not ship it or need it, and nothing else in superlite depends on it. This skill only hands off to it. Arguments pass through: `[contract source] [PR number] [--push] [--check | --status | --stop] [--approve-contract]`.

1. **Installed?** If `adversary:adversary` is in your skill list, go on. If not, stop and tell the user it is optional and how to add it:
   ```
   /plugin marketplace add iha2/adversary
   /plugin install adversary@adversary
   ```
2. **Contract.** If the user named a source, use it. If not, use this run's plan: the path on the `plan:` line at the top of `.superlite/progress.md`; after `finish`, the `progress.md` in the folder its `run: archived to <dir>` line named. No plan found: ask for the source (plan path, ticket or doc).
3. **Approval.** Run `bash <skill-dir>/../swarm/scripts/superlite-cli orchestrator status`. Human orchestrator: add `--approve-contract`. AI: leave it out.
4. **Hand off.** Invoke `adversary:adversary` with the Skill tool and the arguments from steps 2 and 3, then follow it. Do not add `--push` yourself: only the user grants it.

While a superlite run is open, adversary keeps its notes in `.adversary/` and stays off `.superlite/` and the run's agents.
