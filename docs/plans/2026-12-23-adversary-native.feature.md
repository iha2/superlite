# Adversary, built into superlite

## Goal

`/superlite:adversary` holds a pull request to its contract (a superlite plan, ticket or document) until it merges or closes, with nothing but superlite installed. For anyone who opens a PR from a superlite build and does not want to babysit reviewers.

## What changes

- **`/superlite:adversary [source] [PR] [--push] [--check | --status | --stop]`** does the work itself instead of handing off to a plugin. Same arguments as before.
- **`superlite-cli adversary <verb>`** is new and does every step that has a definite answer: `sync`, `contract`, `audit`, `reviewers`, `reply`, `mark`, `push`, `ready`, `watch`, `status`. The skill keeps the judgement: is this comment right, and what is the fix.
- **One checklist per PR**, `.superlite/adversary/<host>-<owner>-<repo>-<n>.md` in the main checkout. A line per criterion (`C1`) and per comment (`P1`), each `open`, `fixed`, `answered` or `needs me`. It survives `finish`, worktree cleanup and a new session.
- **Ready is computed, never claimed.** `ready` exits 0 only when every criterion was checked at the PR's current commit, every comment is handled, and checks are green. Otherwise it lists what is left.
- **GitHub and Bitbucket Cloud**, one adapter each.
- **AI reviewers are requested at the start and after every push.**
- **The old plugin is retired**: the marketplace drops it and marks it removed.

### What a host cannot do

| | GitHub | Bitbucket Cloud |
|---|---|---|
| Read comments, reviews, checks | yes | yes, and PR tasks |
| Reply and resolve | inline threads; review bodies and PR comments get a linked PR comment, GitHub cannot resolve those | every comment thread |
| Request an AI review | Copilot by API; others by their trigger comment | no documented API for Atlassian's Code Reviewer: set it to "Every commit", or the PR author presses "Review code". CodeRabbit by comment |
| Read failed check logs | GitHub Actions, through `gh` | link only |
| Merge conflicts | yes | not reported; said so in `ready` |

GitHub Enterprise Server works through `gh`, without Copilot review. Bitbucket Data Center gets a clear "not supported".

## Acceptance checks

- With a plan as the source, the checklist has the goal, every global constraint, every task and every acceptance check, with none skipped.
- `ready` says NOT READY, and names the item, while any criterion is unchecked, unmet or was checked at an older commit; while any comment is open or `needs me`; and while a check is failing or pending.
- A comment that contradicts the contract is answered with the criterion it breaks, and the code does not change.
- Copilot is requested on the first pass without being asked, and again after a push. With no AI reviewer, one line says so and the audit goes on.
- A new comment, review, commit or check result on the PR produces one event line within about a minute; the watch ends on merge or close, and restarting it misses nothing.
- Every handled comment has a reply naming the fix commit or the reason it was not changed. Running the same reply twice posts once.
- Close the session, start another, run `--status`: the same list, with nothing worked out again.
- A comment holding `<!-- adversary -->` from someone else is still treated as an open comment.
- A push without recorded consent is refused. No verb can merge, force-push, approve or close.
- The same flow passes against a fake Bitbucket server.

## Code map

- **Entry:** `skills/swarm/scripts/superlite-cli <tool>` runs `<tool>.py`; a skill calls it as `bash <skill-dir>/../swarm/scripts/superlite-cli`.
- **Reuse:** `base.git`, `base.locked_update` and the lock beside it, `state.hub_root` and `state.DIR_NAME`, `planfile.read` (goal, constraints, tasks), the error and scrub style of `cloud_client.Client`, the HTTP fake style of `tests/scripts/cloud_fake.py`.
- **Touched:** `run_archive.KEEP` and `session_registry.STATIONARY` (or `finish` and session switches would carry the checklist away), `skills/adversary/SKILL.md`, `skills/shipping/SKILL.md` (one line), `.claude-plugin/marketplace.json`, `README.md`, `assets/help.txt`, `docs/tools.md`, `docs/skills-and-agents.md`, the harness tool references, `tests/scripts/test_adversary_bridge.py` (replaced).
- **Must not change:** every existing tool's arguments and output, `planfile`, `base`, `state`.
- **Conventions:** stdlib only, Python 3.10+, nesting at most 3, 600 lines a file, broad `except` only in `main`/`cmd_*`, `.superlite` spelled only in `state.py`, every documented CLI call must parse (`test_doc_contract.py`), no tests that only grep markdown.
- **No UI component set** (a CLI).

## Decisions

- Decided: AI orchestrator; affected tests only; Bitbucket Cloud only; the plugin is retired with a notice.
- Ruling: retire through the marketplace's `renames: {"adversary": null}` (Claude Code then drops the old plugin's setting and shows one notice; `forceRemoveDeletedPlugins` would hit every future removal).
- Ruling: the checklist is one markdown file that the tool also reads back (one source of truth, readable by a person).
- Ruling: a criterion counts only at the commit it was checked at (a later push could break it).
- Ruling: the marker counts only on posts by the signed-in account (otherwise a commenter could hide a comment by pasting it).
- Ruling: watch events carry ids and names, never comment text (PR text is untrusted).
- Ruling: a bot's summary that asks for nothing is recorded on the list without a reply (a reply to each would be noise).
- Ruling: an AI review still missing after 30 minutes stops blocking `ready` and is named in its output (a reviewer that never answers would block forever).
- Ruling: the 7-day limit goes; watching ends at merge, close or `--stop`. It needs a live session: a closed one resumes from the list.
- Assumption: Bitbucket credentials come from `BITBUCKET_TOKEN`, with `BITBUCKET_EMAIL` for API tokens used with Basic auth.

## Prototype scope

L1, a CLI. Keep: the GitHub reads, the checklist, `ready` and `watch`, run read-only against real merged and open PRs of this repo. Stub: everything that posts. Leave out: Bitbucket, docs, retirement. It answers two questions: do the real API shapes fit one normalised snapshot, and does the list round-trip.

## Integration outline

Contract parser; checklist store; GitHub adapter; Bitbucket adapter; reviewers; watch; the CLI; archive and session keep-lists; the skill; docs and marketplace; an end-to-end test over both fakes.
