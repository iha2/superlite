# Session-scoped coordinator guard: design

PR #84 · branch `fix/session-scoped-run-guard` · 2026-12-14

## Problem

With several superlite sessions on one checkout, the coordinator guard (`hooks/_edits`) blocked every main session
that reached the run's `.superlite/`. Before the fix, a run was active when `stable.json`, `prime.md` or `pool.json`
existed, and every call without an `agent_id` counted as the coordinator. That blocked:

1. a second Claude chat in the same checkout,
2. a session in a worktree nested under `.claude/worktrees/`, which climbs up to the hub's `.superlite/`,
3. the owner after `/superlite:stop`, because `stopped.md` was ignored.

## Goal

The guard blocks only the session that coordinates the run, and only while the run is live.

## Core design (the original fix)

| ID | Rule |
|---|---|
| D1 | **Owner.** `.superlite/run-owner` holds the host session id of the coordinator. Session id comes from `session_id`, else Cursor `conversation_id`, else `$CLAUDE_CODE_SESSION_ID`. |
| D2 | **Claim.** A main-session shell call (Bash, Shell, PowerShell, Monitor) that *invokes* `superlite-cli build_prime`, `dispatch`, `wave0` or `plan_tools lint --stable` claims the run: it writes `run-owner` and moves `stopped.md` to `stopped.prev.md`. |
| D3 | **Claim only on allow.** The claim is written by `claim_run` in `hooks/pre-tool` after every guard has allowed the call. A denied call changes nothing. |
| D4 | **Coordinator.** `coord` = the run is live AND not stopped AND (`run-owner` absent OR equal to this session). The code-write, batch, question and tier rules use `coord`. |
| D5 | **Unchanged.** The human gate, the protected files (`orchestrator.json`, `feature.json`, `human-replies.jsonl`) and `_rewrite` keep using `active` (run state files exist), whoever the owner is. |
| D6 | **Legacy.** A run with no `run-owner` gates every session, as before. |
| D7 | **Stop/resume.** `stopped.md` releases the guard. Resuming (the next claim) re-arms it. |
| D8 | **Claiming call is gated.** A call that claims is checked as the coordinator, so `dispatch; sed -i … src/x` is denied. |

## Claim detection (best effort)

The hook detects an invocation, not a mention.

- It decodes the command with `jdecode` and joins continuations.
- It replaces quoted prose with a placeholder, but keeps a quoted CLI path and single claim words (`"dispatch"`, `"--stable"`, `-h`/`--help`, `ready`/`assign`).
- It anchors at the command start or a separator (`; & | ( newline`), allowing `bash`/`sh`, `VAR=x` prefixes and a path.
- It skips help requests (`-h`, `--help`) and dispatch queries (`dispatch ready`, `dispatch assign`).
- It cuts the invocation's words at the next command boundary.
- It parses only commands that name the CLI and a claim subcommand, up to 8 KB. A longer command, such as a heredoc plan, is not parsed.
- A call with no session id still claims: it moves `stopped.md` but writes no `run-owner`.
- The claim always goes to the run the hook finds (`sd`, from `up_to_run`).

## Out of scope

- Worktrees or subfolders with their own run. During review, rules were added that picked the checked and claimed run by checkout, followed `--plan`, `--out`, `--pool` and `cd`, and protected the hub from worktree runs. They were removed on 2026-12-14 as scope drift: the reported bug only needs D1–D8.
- Reading JSON (for example a pool's plan) from the hook. The hook stays bash-builtins only.
- Protecting `run-owner` itself: the model could edit it, as it could already delete `stable.json`.
- Full shell parsing. Detection is best effort, like the rest of the guard.

## Known limits

- A heredoc line or an escaped quote that looks like an invocation can claim the run.
- The last session to claim becomes the coordinator.
- A session in a nested worktree that starts its own build claims the hub's run, because the claim goes to `sd`. The last claimer wins.

## Alternative not taken (yet)

The CLI scripts could write `run-owner` themselves, from `$CLAUDE_CODE_SESSION_ID`, so the hook only reads it. That
would remove command parsing and with it the claim-detection section. The user chose to keep the hook-side
approach on this PR.

## Verification

- `tests/scripts/test_block_coordinator_edits.py`: one regression test per rule and per review finding. Each failed on the commit before its fix.
- The full suite passes from a Linux-filesystem worktree.
- CI: scan, Linux, macOS bash 3.2 and Windows.
