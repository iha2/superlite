# Run preview URLs — plugin side

**Goal:** agents announce what they start in a sandbox, and humans open it from the runs TUI. Pairs with iha2/superlite-cloud PR #18, which already detects the command text and emits the event.
**Base:** origin/main 53ba8b2, branch `feature/run-preview-urls`, worktree `superlite-run-previews`.

## Server contract (fixed by superlite-cloud #18)

| Piece | Shape |
|---|---|
| Detection | Bash tool call whose command matches `superlite-cli preview <port> [label]`, with a path or `bash` in front allowed |
| Event | `kind: "preview"`, `data: {port, label, url}` through `/api/tasks/{ref}/events` and the live stream |
| Sandbox env | `SLCLOUD_PREVIEW_URL` = `https://<id>-{port}.<preview domain>/` (template, `{port}` literal) |

## What changes

| # | Piece | Files | Behaviour |
|---|---|---|---|
| 1 | `superlite-cli preview <port> [label]` | `skills/swarm/scripts/preview.py`, `docs/tools.md` | Port 1-65535 required. Prints `preview: <label or port> <url>`. With `SLCLOUD_PREVIEW_URL` set, the URL is the template with `{port}` filled in. Otherwise `http://localhost:<port>/`. Bad port: exit 2. No network calls. |
| 2 | Agent note | `skills/swarm/implementing.md` (next to the "Servers bind port 0" line) | One line: a server meant for humans to try binds 0.0.0.0 on a fixed port and is announced with `superlite-cli preview <port> [label]`. Test servers keep port 0. |
| 3 | Feed line | `skills/swarm/scripts/cloud_watch.py` render | `preview  <label> → <url>`; today the kind renders as nothing. |
| 4 | Runs TUI `o` | `runs_app.py` (key only), new `run_previews.py` helper (runs_app/runs_tui are near the 600-line cap) | In the list and detail views, `o` returns `browser:<url>` for the selected run's latest preview, found in its event history and live events. A hint is shown when the run has none. Added to `DETAIL_HINTS`, the footer and the help lines. In detail, it only fires when the input box is empty (same guard as `p`). |
| 5 | Tests | `tests/scripts/test_preview_cli.py`, additions to `test_cloud_watch.py`, `test_runs_app.py`, `runs_fake.py` | CLI (cloud, local, bad port, via the launcher). Render line. `o` with a preview, with none, with a typed buffer. Doc contract passes. |

## Decisions
- Previews come from events, not from `/api/runs/{ref}` `previews`. The TUI already reads the event history, so no extra request is needed. A stopped preview still opens, and the server shows its "Preview stopped" page.
- No version bump here. That happens in a separate release PR (`scripts/bump-version.sh`), then superlite-cloud bumps `SUPERLITE_VERSION`.

## Acceptance checks
1. In a sandbox with `SLCLOUD_PREVIEW_URL=https://abc-{port}.preview.x/`, `superlite-cli preview 3000 dashboard` prints `preview: dashboard https://abc-3000.preview.x/`.
2. Locally, the same command prints `http://localhost:3000/`.
3. `superlite-cli preview 0` and `preview abc` exit 2 with a usage line.
4. In the runs TUI, a run with a preview event shows the feed line, and `o` opens the URL. A run without one shows "no preview".
5. The plugin's existing test suite stays green, including the doc contract and code-shape rules.

## Build
Inline, small, about 2 tasks: CLI plus docs, then TUI plus render. One reviewer, then the affected tests, then a PR to iha2/superlite.
