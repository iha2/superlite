# Run preview URLs — plugin side

**Goal:** agents announce what they start in a sandbox, and humans open it from the runs TUI. Pairs with iha2/superlite-cloud PR #18, which already detects the command text and emits the event.
**Base:** origin/main 53ba8b2, branch `feature/run-preview-urls`, worktree `superlite-run-previews`.

## Server contract (fixed by superlite-cloud #18)

| Piece | Shape |
|---|---|
| Detection | A command position in a shell tool call (first in a simple command, after only `VAR=val`, `env`/`exec`/`command`/`nohup`, shell keywords or `bash`/`sh`; comments and heredoc bodies dropped, `sh -c '…'` bodies opened; `echo`/`printf`/`grep` arguments never match; the command is masked for secrets first) of a shell tool call (`bash`, `shell`, `run_shell_command`, `command_execution`, Cursor `shellToolCall`, Gemini `execute`) matching `superlite-cli preview <port> [label]`, several per call (`a; b` announces both, in order). The CLI is a bare `superlite-cli` or a path ending in it, quoted or not (`bash "$SUPERLITE/skills/swarm/scripts/superlite-cli" preview ...`). A path held in a variable (`bash "$CLI" preview 3000`) is not seen. Port: ASCII digits 1-65535, no leading zero. The label ends at the end of its command or at a redirect (`< >`, or a space then an fd digit: `dashboard 2>&1` gives `dashboard`), then is cleaned (control characters dropped, one quote pair stripped, cut to 60 chars). One event per announce. |
| Event | `kind: "preview"`, `data: {port, label, url}` through `/api/tasks/{ref}/events` and the live stream |
| Sandbox env | `SLCLOUD_PREVIEW_URL` = `<scheme of SLCLOUD_URL>://<id>-{port}.<preview domain>[:port]/` (template, `{port}` literal; the host port only when the public URL has one). Locally `http://<id>-{port}.preview.localhost:8787/`. |

## What changes

| # | Piece | Files | Behaviour |
|---|---|---|---|
| 1 | `superlite-cli preview <port> [label]` | `skills/swarm/scripts/preview.py`, `skills/swarm/scripts/superlite-cli` (tool list), `docs/tools.md` | Port required: ASCII digits 1-65535, no leading zero (`0`, `abc`, `03000`, `70000`, non-ASCII digits: exit 2 with a usage line). Label: the remaining words joined, cleaned as the server does (control characters dropped, one quote pair stripped, 60 chars); default the port. Prints `preview: <label> <url>`. With `SLCLOUD_PREVIEW_URL` set and holding `{port}`, the URL is the template with `{port}` filled in; otherwise `http://localhost:<port>/`. No network calls. |
| 2 | Agent note | `skills/swarm/implementing.md` (the "Servers bind port 0" line) | A server meant for humans to try binds 0.0.0.0 on a fixed port and is announced with `superlite-cli preview <port> [label]`. On superlite-cloud `superlite-cli` is on PATH; elsewhere use the quoted `bash "$SUPERLITE/skills/swarm/scripts/superlite-cli" preview <port> [label]` path, never `$CLI` (the server cannot see it). Test servers keep port 0. |
| 3 | Feed line | `skills/swarm/scripts/cloud_watch.py` render | `↗ preview <label or port> → <url>`, cyan, only for an http(s) URL with no space; any other preview event renders as nothing (as the kind did before). |
| 4 | Runs TUI `o` | `runs_app.py` (key only), new `run_previews.py` helper (runs_app/runs_tui are near the 600-line cap), `run_detail.py` (`events()`: a copy of the feed's events), `runs_render.py` (list footer), `plan_view.py` (help lines) | `o` returns `browser:<url>` for the selected run's newest preview URL (http(s), no space or control character). History comes from one JSON `GET /api/tasks/{ref}/events` (the base `cloud_client.Client.events`, never the SSE stream; the TUI's polling wrapper is unwrapped via `_inner`), read in a daemon thread and capped at 1.5 s. In the list it reads history only; in detail it merges the feed (`events()`) with history, since the feed may be partial. Newest = highest server event id (position breaks ties and orders events without one). With none, the hint "no preview for this run" (toast in the list, flash in detail). In `DETAIL_HINTS`, the list footer and the help lines. In detail it only fires when the input box is empty (same guard as `p`). |
| 5 | Tests | `tests/scripts/test_preview.py` (all of them) | CLI (cloud, local, port as label, several-word label, bad ports, template without `{port}`). Feed line (render, escape-safe, http only). A sync test: the documented invocations in `implementing.md` match a copy of the server's detection pattern; label rules match the server's. `latest_url` (newest http wins, highest id over arrival order). `fetch_url` (no block on a live stream, reads history without opening a stream, unwraps the polling provider, stops after the wait, swallows provider errors). `o` in list and detail: with a preview, with none, with a typed buffer, with no run selected, newer history over a partial feed. Doc contract passes. |

## Decisions
- Previews come from events, not from `/api/runs/{ref}` `previews`. `o` reads the run's event history with one JSON `GET /api/tasks/{ref}/events`, never the SSE stream (it never ends), in a daemon thread capped at 1.5 s so a slow server cannot block the key handler. A stopped preview still opens, and the server shows its "Preview stopped" page.
- The label is optional (the port names the preview) and stays for runs with more than one preview.
- No version bump here. That happens in a separate release PR (`scripts/bump-version.sh`), then superlite-cloud bumps `SUPERLITE_VERSION`.

## Acceptance checks
1. In a sandbox with `SLCLOUD_PREVIEW_URL=https://abc-{port}.preview.x/`, `superlite-cli preview 3000 dashboard` prints `preview: dashboard https://abc-3000.preview.x/`.
2. Locally, the same command prints `preview: dashboard http://localhost:3000/`.
3. `superlite-cli preview 0`, `preview abc` and `preview 03000` exit 2 with a usage line.
4. In the runs TUI, a run with a preview event shows the feed line, and `o` opens the URL. A run without one shows "no preview for this run".
5. The plugin's existing test suite stays green, including the doc contract and code-shape rules.

## Build
Inline, small, about 2 tasks: CLI plus docs, then TUI plus render. One reviewer, then the affected tests, then a PR to iha2/superlite.
