# Review plan: reopen ended runs by messaging them

Two repos:
- **superlite-cloud**, server and worker: cut a worktree from `main`.
- **superlite-feed-scroll**, the runs TUI: cut a worktree from `feat/runs-pane-question-picker`.

The human orchestrator approves this plan before anything is built.

## Goal

Today, typing into a run that has ended does nothing: the TUI blanks its input box, and the server answers `409 has ended`. After this change, a message to a **done** or **failed** run reopens that same run. The run keeps its id, name and event log, and an agent picks the work back up with the message as its next instruction. **Cancelled** runs stay final.

## What you will see

| Where | Before | After |
|---|---|---|
| TUI, run done or failed | dim box "run ended", no cursor | box "reopen" with the hint "type an instruction to reopen this run ⏎" |
| TUI, after sending | n/a | flash "→ reopened", status goes to queued, the feed keeps streaming the same run |
| TUI, run cancelled | dim box | the same dim box, with the hint "cancelled runs are final · start a new run" |
| `POST /api/runs/{ref}/nudge` on a done or failed run | 409 | 202 `{"status":"reopened"}` |
| The same call on a cancelled run | 409 | 409 `"<name> was cancelled; cancelled runs are final"` |
| Older cloud, newer TUI | n/a | flash "✗ this cloud can't reopen runs yet" |

## How a reopen works

```mermaid
flowchart TD
  M[message to done/failed run] --> R[engine.reopen: status-guarded UPDATE to queued,<br/>answer=message, reopens+1, events: status + reopened]
  R --> W[worker claims run]
  W --> K{workspace + session<br/>still retained? <=12h}
  K -->|yes| RES[claude --resume session<br/>prompt = message]
  K -->|no| REB[re-clone at refs/final/id,<br/>fallback: pushed branch, then base ref<br/>prompt = reopen brief + message]
  RES --> RUN[normal run: nudges, waits, done/failed]
  REB --> RUN
  RUN --> END[on done/failed: keep run dir + session,<br/>retain_until = now + 12h]
  END --> SW[sweeper every 900s deletes expired<br/>retained dirs, clears session]
```

**The reopen brief** is used when the 12-hour window has passed. It holds:
- the original request
- the plan path, if there is one
- the final status and why the run ended (the last `failed`/`error` event)
- the last 20 feed events, trimmed to about 4k characters
- the user's message

## Changes by repo

**superlite-cloud**
1. **Schema:** in `migrate.py`, add the columns `tasks.retain_until` (text, nullable) and `tasks.reopens` (integer, default 0).
2. **Engine:**
   - `ALLOWED` gains `done → queued` and `failed → queued`.
   - New `reopen(task_id, member, text)`: a compare-and-set on status, so it can't race `delete_run`.
   - If a live run has taken the name since this run ended, return 409 "name in use".
3. **Nudge route:** `stream.nudge` sends done or failed runs to `reopen` and returns 409 for cancelled ones. All three nudge routes call it, so they all change together.
4. **Retention:**
   - On done or failed, the worker saves `task.session` and sets `retain_until` instead of running `rmtree`.
   - The existing 900 s sweep deletes expired run folders and agent state, and clears `session`.
   - `SLCLOUD_RETAIN_HOURS` sets the window (default 12, and 0 turns retention off).
5. **Worker start path:**
   - The resume branch already handles `session + answer + run dir`.
   - New rebuild branch: clone from `refs/final/<id>`, then build the reopen brief.
6. **The five terminal-status copies** (`TERMINAL`, `_TERMINAL`, both `DEAD`s, `_ENDED`): each keeps meaning "ended right now". The only change is that a status can now leave done or failed. Each one is checked, and none is redefined.
7. **Docs:** update `run/lifecycle.mdx` (diagram and notes), `reference/rest.md` (nudge on an ended run, and the edit permission, which the docs currently get wrong), `run/live-events.mdx` (stream reconnect after a reopen) and `use/commands.mdx`.

**superlite-feed-scroll (TUI)**

8. **`run_detail`:** a new mode `reopen`, used for done and failed runs.
   - `submit` sends the nudge. On `reopened`, it sets the status to queued and resumes the stream.
   - Cancelled runs keep the mode `ended`.
   - `/cancel` on an ended run still answers "run ended".
9. **`runs_app`:** the box title, hint and cursor follow the reopen mode. The stream thread already reconnects after a clean end; a test will confirm it picks up the reopened run.

## Acceptance checks

1. Type into a **failed** run in the TUI and press ⏎. The flash shows "→ reopened", the status goes to queued and then running, and the agent's reply appears in the same feed.
2. Do the same within 12 hours of a **done** run. The agent resumes with its memory, so asking "what did you just change?" gets a specific answer.
3. Do the same more than 12 hours after a run ends (or with `SLCLOUD_RETAIN_HOURS=0`). The agent starts on the run's final commit with the reopen brief, and its first reply says why the run ended last time.
4. Type into a **cancelled** run. Nothing is sent, and the hint says cancelled runs are final.
5. Reopen a run whose name is now used by a live run. The server returns 409 "name in use" and the TUI shows it.
6. A retained run folder is gone after the window ends plus one sweep, and its `session` is cleared.
7. Deleting a run and reopening it at the same moment leaves exactly one outcome: it's either deleted or reopened.
8. Tests pass in both repos:
   - superlite-cloud: `.venv/bin/python -m pytest -q -m "not slow"`
   - TUI: the `tests/scripts/test_run_detail.py`, `test_runs_app.py` and `test_runs_tui.py` suites

## Decisions

- Decided: reopen the same run, rather than starting a follow-up run.
- Decided: done and failed runs can be reopened; cancelled runs are final.
- Decided: keep the run folder and session for 12 hours after the run ends, then fall back to rebuilding.
- Decided: the TUI change is based on `feat/runs-pane-question-picker`.
- Assumption: the `/api` response shapes are frozen, so only the nudge response gains the new status value `"reopened"` and no fields change.
- Assumption: keeping run folders for 12 hours fits the worker host's disk. The sweep bounds it, and `SLCLOUD_RETAIN_HOURS=0` turns it off.
- Ruling: run affected tests only at finish, plus the cloud repo's quick suite (`-m "not slow"`).

## Out of scope

- The defect-dashboard run's actual failure. Once this ships, it can be reopened through the rebuild path.
- Reopening from the web UI. The API already supports it, but no button is added.

## Build outline (machine plan after approval)

1. Cloud: migration and engine `reopen` with tests
2. Cloud: nudge route and permissions with tests
3. Cloud: retention on end, sweeper and settings with tests
4. Cloud: the worker's rebuild branch and reopen brief with tests
5. Cloud: terminal-copy audit and the docs pages
6. TUI: `run_detail` reopen mode with tests
7. TUI: the `runs_app` box, cursor and stream reconnect, with tests
8. Seam check: the TUI against a local cloud (`slcloud` dev server), running acceptance checks 1, 3 and 4
