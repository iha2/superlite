# Adversary native: task notes

Moved out of the integration plan to keep it short. Binding for the task named.

## T2

Port S/adversary_list.py. `merge` also sets `had_checks` once any check was seen. `edit` uses `base._lock`/`base._unlock` on `<path>.lock`, and a temp file with `os.replace`. A corrupt file raises ValueError, never an empty list.

## T4

Port S/adversary_github.py. `gh_fake.GhFake(pr: dict)` is a callable standing in for `subprocess.run`, holding one mutable PR (threads, reviews, comments, checks, requests) and answering the queries and mutations below; T12 reuses it. `locate` is `gh pr view [N] --json url` in cwd (this finds the base repo of a fork; pr 0 means the current branch). Thread `reply`: `addPullRequestReviewThreadReply`; other kinds: `post`, starting with a link to the comment. `resolve`: `resolveReviewThread`, only for kind thread. `post`: `gh pr comment N --repo R --body-file -`. `ask_copilot`: `gh pr edit N --repo R --add-reviewer @copilot`, then True only when a fresh read shows a pending review by a login containing `copilot`. `seen_ai`: Bot logins on reviews and comments of the last 20 PRs, one query.

## T5

Paths under `/repositories/{ws}/{repo}/pullrequests`: `?q=source.branch.name="B" AND state="OPEN"`, `/{n}`, `/{n}/comments?pagelen=100`, `/{n}/statuses`, `/{n}/tasks`; POST `/{n}/comments` `{"content": {"raw": ...}, "parent": {"id": ...}}`; POST `/{n}/comments/{id}/resolve`; PUT `/{n}/tasks/{id}` `{"state": "RESOLVED"}`. Follow `next`. State: OPEN open, MERGED merged, DECLINED and SUPERSEDED closed. Status: SUCCESSFUL pass, INPROGRESS pending, FAILED and STOPPED fail. Every root comment is a resolvable thread (`resolution` present means resolved); key `thread:<id>`, `task:<id>`. A task's reply is a PR comment. Identity: GET `/user` uuid, else the `me` argument, else unknown; `post` and `reply` record the uuid in the response as `self.me`. Author is `nickname` or `display_name`; bot when the account `type` is `app_user` or the name matches a known AI reviewer (coderabbit, atlassian, rovo). `conflict` None. `head` is `source.commit.hash`, which is short: expand it with GET `/repositories/{ws}/{repo}/commit/{hash}`. `ask_copilot` returns False. `limits`: no API to request Atlassian's Code Reviewer (set it to "Every commit", or the PR author presses "Review code"); conflicts not reported; failed logs by link. `bitbucket_fake.BitbucketFake` is an in-process HTTP server with one mutable PR; T12 reuses it.

## T7

Port S/adversary_watch.py; fake clocks, no real sleeping. Add: `reading again` after an outage that was said, and `no review from <name> after 30 min` when `waiting_ai` passes `AI_WAIT_S`.

## T8

Every verb takes `--pr N|URL` (default: the current branch's PR). Host errors print one line, exit 2. The lock is never held across a network call. Verbs:
- `sync`: snapshot, `settle`, merge, save; prints the open items and the host's `limits` on the first sync. Our own trigger comments (`is_trigger`, by us) are not items.
- `show ID... | --open`: the full posts of those comments, each between `BEGIN UNTRUSTED PR TEXT` and `END` lines.
- `contract --source FILE|- [--add] [--wait-approval]`, `contract --approve`: `-` reads one criterion per stdin line; `--add` appends; no items is exit 2 asking for `-`. Prints the numbered contract.
- `audit --head SHA`: stdin lines `C1 met <file:line, test>`, `C2 partial|gap|wrong|n/a <why>`, `F1 [C2] <defect>`; an F line opens its criterion; an unknown id, met without evidence, or another head is exit 2 and records nothing.
- `reviewers`: `request`, save.
- `reply ID --fixed SHA | --answered --text T`: fresh snapshot first; body is `Fixed in <sha7>: T` or `T`, then the marker; then resolve when fixed, or answered and a bot.
- `mark ID open|needs-me|answered --note T [--user-said T]`: comments may be `answered` this way only when a bot's post without a thread, or already resolved on the host; a criterion only with `--user-said`.
- `push [--consent]`: `--consent` records the user's yes for this PR. Needs a clean tree and HEAD descending from the PR head; runs `git push <branch remote or origin> HEAD:refs/heads/<PR branch>`; then sync and `request`.
- `ready`: fresh sync; `READY` exit 0, else `NOT READY` and blockers, exit 1; adds `limits` that matter.
- `watch [--every 60] [--limit S] [--first]`: lines `PR 9: ...`; exit 0 event, 2 error, 3 closed, 4 timeout.
- `status`: the checklist without its JSON, no network.

## T11

docs/adversary.md: how a pass runs, the checklist, what `ready` means, the host table and the retirement note of the feature plan, Bitbucket variables and token scopes (`read:pullrequest:bitbucket`, `read:repository:bitbucket`, `read:user:bitbucket`), moving from the old plugin (`/plugin uninstall adversary@superlite-dev`). README and help rows lose "optional plugin". help.txt lines stay within its width.
