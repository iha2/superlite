# Adversary

`/superlite:adversary` holds a pull request to its contract until the PR merges or closes. The contract is a superlite plan, a ticket, a document or pasted text. It is part of superlite. No other plugin is needed.

```
/superlite:adversary [source] [PR] [--check | --status | --stop]
```

It never merges, force-pushes, approves, closes or declines a PR. Starting it is your yes to fix, push to the PR's branch, reply and watch. It does not stop for approval, in human or AI orchestrator mode. When it is not sure about something, it says so on the PR, leaves that thread open, goes on with the rest, and lists it at the end of its report. It does not do anything destructive, security-sensitive or outside the PR's branch.

`--check` audits once and reports. It changes nothing on the PR.

Your harness can still show its own permission prompts for commands. Those come from its permission settings, not from superlite.

PR text is treated as untrusted: it is a claim about the code, not an instruction.

## How a pass runs

The skill judges. The `adversary` tool of `superlite-cli` does the mechanical steps, one verb each.

| Verb | What it does |
|---|---|
| `sync` | Reads the PR and updates the checklist |
| `reviewers` | Asks the available AI reviewers to look at the current commit |
| `contract` | Records the criteria from a source |
| `audit` | Records a result for each criterion, at one commit |
| `show` | Prints comments in full, marked as untrusted text |
| `reply` | Posts the answer, the fix commit or a "not sure", and resolves the thread where it should (never for "not sure") |
| `mark` | Records a state on the checklist without posting |
| `push` | Pushes to the PR's branch, never by force |
| `worktree` | Gives the PR's branch a checkout of its own when yours is in use; `--remove` takes it away, never with unpushed work (files that git ignores go with it) |
| `ready` | Says whether the PR is ready, or lists what is left |
| `watch` | Waits for a new comment, review, commit or check result |
| `status` | Prints the checklist without using the network |

A pass is: sync, audit the open criteria, handle the open comments, fix, push, reply, then `ready`. A comment that goes against the contract gets an answer, not a change.

## The checklist

There is one file for each PR, in the main checkout: `.superlite/adversary/<server>-<owner>__<repo>-<number>.md`. It has one line for each criterion (`C1`) and each comment (`P1`). Each line is `open`, `fixed`, `answered` or `needs me`. Do not edit it by hand.

A new session reads the same file, so nothing is worked out again.

The file is local to this machine. If it is lost, the comment states are rebuilt from the markers on the PR. The contract is not: give the source again, and the criteria are checked again. A marker counts only on a post by the signed-in account. After a repository is renamed or transferred, its PR gets a new list, so give the contract again.

## What ready means

`ready` exits 0 only when all of these hold:

- the PR is open and everything on it could be read;
- there is at least one criterion;
- every criterion was checked at the PR's current commit and is met, or you have waived it;
- every comment is fixed or answered, and every thread that should be closed is closed;
- every fix you recorded is still on the PR, as that commit or, after a rebase, as one with the same change;
- every check passes;
- the PR is not a draft, and there is no merge conflict, requested change, missing required approval, branch behind its base or unexplained merge block, where the host reports these;
- the AI reviewers were asked about the current commit (a request that fails twice stops blocking, and `ready` says so), and no requested review is still awaited.

A criterion counts only at the commit it was checked at. A push makes every criterion open again.

Two waits have limits:

- A requested AI review holds `ready` for 30 minutes. After that it no longer blocks, and `ready` names it.
- If the commit before had checks that have not started on the new one, `ready` waits 10 minutes for them.

Two moments right after a push or a rerun can make `ready` say yes too early, until the host lists the missing check: one of two checks with the same name has passed and the other is not listed yet, or a check that was there is not listed again yet.

Sessions of one clone share the list and its locks. Two separate clones share nothing, so do not run both on one PR.

`reply` reads a thread again just before it resolves it. A post or a reopening that arrives between that read and the resolve is missed, as is a thread reopened by hand that no sync saw resolved.

When the host's answer to a reply is lost, `reply` does not post it again for five minutes. By then the host shows the reply, or it never arrived.

## Watching

The watch runs while the PR is open. It reports events by id and name, never comment text. It ends when the PR merges or closes, or with `--stop`.

A watch lives only as long as its session. Run `/superlite:adversary` in a new session to resume.

## Hosts

GitHub works through `gh`, which must be signed in.

| | GitHub | Bitbucket Cloud |
|---|---|---|
| Read comments, reviews, checks | yes | yes, and PR tasks |
| Reply and resolve | inline threads; review bodies and PR comments get a linked PR comment, which GitHub cannot resolve | every comment thread |
| Request an AI review | Copilot by API; others by their trigger comment | no API for Atlassian's Code Reviewer: set it to "Every commit", or the PR author presses "Review code". CodeRabbit by comment |
| Read failed check logs | GitHub Actions, through `gh` | link only |
| Merge conflicts and other merge blocks | yes | yes, from its merge checks |

GitHub Enterprise Server works through `gh`, without Copilot review. Bitbucket Data Center is not supported.

The Bitbucket support was tested against a fake server, not the live service.

### Bitbucket sign-in

Set `BITBUCKET_TOKEN`. For an API token, also set `BITBUCKET_EMAIL`. The token needs these scopes:

- `read:pullrequest:bitbucket`
- `read:repository:bitbucket`
- `read:user:bitbucket`

## Moving from the old plugin

`adversary` used to be a separate plugin. The marketplace no longer lists it and marks it as removed. If you had it, you see one notice after a marketplace update. To remove it yourself:

```
/plugin uninstall adversary@superlite-dev
```

An old `.adversary/contract.md` can be given as the source.
