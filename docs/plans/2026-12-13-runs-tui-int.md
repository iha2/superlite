# Runs TUI integration (superlite plugin)

**Goal:** `superlite-cli runs_tui` ships: an auto-opened side pane (herdr/tmux) listing every run you can see, live, with filters, symbols+words, a run view with the bordered nudge box (nudge/answer/approve/cancel-confirm), a plan view (innomd or built-in), and six ways to close.
**Architecture:** Port the approved prototype module by module into `skills/swarm/scripts/` (`runs_model`, `runs_render`, `runs_pane`, `plan_view`, `run_detail`, `runs_app`, `runs_tui`), wire the real factory through additive `cloud_client`/`CloudFactory` verbs, then hooks (SessionStart open, new SessionEnd close, open after `factory send`) and docs.
**Tech stack:** Python 3.12 stdlib, pytest, bash hooks
**Detail:** contracts
**Target-min:** 25
**Ignore:** .venv/, .superlite/sandboxes/
**Review plan:** docs/plans/2026-12-13-runs-tui.feature.md

## Global constraints

- Port, never merge. Reference `S` = `/Users/iheatuwogu/Projects/supers/superlite/.superlite/sandboxes/runs-tui/runs-tui/` (modules + `tests/`). Read it; never import from it; nothing under `S` is in any Owns. Fakes stay behind: no `--factory fake` in the product; the fake becomes a test helper.
- Test command: `uv run pytest -q`. No network (use `tests/scripts/cloud_fake.py` for HTTP/SSE).
- FROZEN: `cloud_watch.*` (handle_input, WatchState, render, use_color), every existing `cloud_client.Client` method, the factory provider verbs and `factory_api`, `hooks/_watch`, `term_io`, `line_editor`, `agent_screen`. Every existing test passes unchanged.
- Renames on port: `app.py` -> `runs_app.py`; `fake_factory.py` -> `tests/scripts/runs_fake.py`. Fix imports accordingly.
- Writes only under `<root>/.superlite/runs-tui/` (pane.json, state.json, plans/). Auto-open toggle in `state.json` key `auto` and `preferences.json` key `runs_tui_auto`; env `SUPERLITE_NO_RUNS_PANE=1` wins.
- New cloud routes (superlite-cloud, separate PR): `GET /api/runs`, `GET /api/events` (SSE), `GET /api/runs/{ref}/plan`. A 404 means an older cloud: fall back (runs(all=False) + 10 s poll; plan view message).

```mermaid
flowchart LR
  T0[test fake]
  T1[runs_model]
  T2[runs_render]
  T3[runs_pane]
  T4[plan_view]
  T5[run_detail]
  T6[runs_app]
  T7[runs_tui runtime]
  T8[cloud verbs]
  T9[hooks + send]
  T10[docs + command]
  %% taskgraph
  T0 --> T5
  T0 --> T6
  T1 --> T2
  T1 --> T6
  T2 --> T6
  T4 --> T6
  T5 --> T6
  T3 --> T7
  T6 --> T7
  T8 --> T7
  T3 --> T9
  T7 --> T10
  T9 --> T10
  T9 --> T11
  T9 --> T12
  T9 --> T13
```

### T0 runs test fake · Complexity 2 · Est. context 14k
**Owns:** tests/scripts/runs_fake.py, tests/scripts/test_runs_fake.py
**Components:** 1
**LOC owned:** 140
**Tests:** fast
**Model:** haiku
**Kind:** mechanical
**Consumes:** none
**Produces:** runs_fake.FakeFactory(clock=time.time, script=True) -> FakeFactory
e.g. runs_fake.FakeFactory(clock=lambda: 1000.0) -> FakeFactory with 61 seeded runs, plans on 4 runs, tick/expire/last_event_id, CloudError 401/409 as in S/fake_factory.py
**Review Focus:** `test_handle_input_accepts_fake`; `test_401_after_expire`
**Test code (contracts):** port S/tests/test_fake_factory.py
**Notes:** Port S/fake_factory.py as a test helper (imports `cloud_client` from skills/swarm/scripts the way other tests do).
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T1 runs_model · Complexity 3 · Est. context 18k
**Owns:** skills/swarm/scripts/runs_model.py, tests/scripts/test_runs_model.py
**Components:** 1
**LOC owned:** 150
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** runs_model.RunsModel(now: float, idle_s: float = 1200) -> RunsModel
e.g. runs_model.RunsModel(1000.0) -> RunsModel; load(runs, now); visible() newest first within 7d; filters window/live/needs_you/status combine
**Review Focus:** ported tests plus the status-filter tests from S/tests/test_f_proto_4.py
**Test code (contracts):** port S/tests/test_runs_model.py and the model parts of S/tests/test_f_proto_4.py
**Notes:** Port S/runs_model.py as is.
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T2 runs_render · Complexity 4 · Est. context 30k
**Owns:** skills/swarm/scripts/runs_render.py, tests/scripts/test_runs_render.py
**Components:** 1
**LOC owned:** 390
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** runs_render.list_screen(model, now: float, cols: int, rows: int, opts: dict) -> list
e.g. runs_render.list_screen(model, 1000.0, 100, 30, {"conn": "live", "color": False}) -> header "superlite runs · 7d · …", filter bar, rows with "▸", footer with "? help"
**Review Focus:** no line over cols (ANSI excluded) at 30/52/100 cols; NO_COLOR no ESC; every status has its word; input box helper
**Test code (contracts):** port S/tests/test_runs_render.py and the render parts of S/tests/test_f_proto_4.py, S/tests/test_f_proto_5.py
**Notes:** Port S/runs_render.py as is (reads T1's RunsModel; `superlite-cli task T1`).
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T3 runs_pane · Complexity 3 · Est. context 20k
**Owns:** skills/swarm/scripts/runs_pane.py, tests/scripts/test_runs_pane.py
**Components:** 1
**LOC owned:** 190
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** runs_pane.verb(root, argv: list, cmd: str, owner_pid: int, env=None, run=None) -> str
e.g. runs_pane.verb(tmp, ["auto", "status"], cmd, 4242) -> "auto: on (default)"; ["open"] under HERDR_ENV=1 -> "opened <id>"; no multiplexer -> "no multiplexer: run superlite-cli runs_tui"
**Review Focus:** open idempotent; stale record reopens; subprocess failures never raise; `auto` honours env > state.json > preferences.json (`runs_tui_auto`) > default on; `open --if-auto` exits fast (< 1 s) and never raises
**Test code (contracts):** port S/tests/test_runs_pane.py; add test_auto_precedence, test_if_auto_respects_env_opt_out
**Notes:** Port S/runs_pane.py; add the preferences.json layer using `agent_specs.preferences_path()`; herdr split targets `$HERDR_PANE_ID` when set.
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T4 plan_view · Complexity 3 · Est. context 22k
**Owns:** skills/swarm/scripts/plan_view.py, tests/scripts/test_plan_view.py
**Components:** 1
**LOC owned:** 220
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** plan_view.fetch(provider, ref: str) -> tuple
e.g. plan_view.fetch(fake, "me/cost-report-rework") -> (docs, None); 404 -> (None, "plan view needs a newer superlite-cloud · o open in browser")
**Review Focus:** names never escape plans/; innomd pinned install; help/welcome list the one key map
**Test code (contracts):** port S/tests/test_plan_view.py
**Notes:** Port S/plan_view.py as is.
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T5 run_detail · Complexity 4 · Est. context 26k
**Owns:** skills/swarm/scripts/run_detail.py, tests/scripts/test_run_detail.py
**Components:** 1
**LOC owned:** 200
**Tests:** fast
**Model:** sonnet
**Consumes:** runs_fake.FakeFactory(clock=time.time, script=True) -> FakeFactory (T0)
**Produces:** run_detail.Detail(provider, run: dict) -> Detail
e.g. run_detail.Detail(fake, run) -> Detail; submit("/cancel") asks y/N first; routes through cloud_watch.handle_input
**Review Focus:** routing via the frozen handle_input (spy); cancel needs y; 401 message; start() accepts iterators
**Test code (contracts):** port S/tests/test_run_detail.py and the detail parts of S/tests/test_f_proto_5.py
**Notes:** Port S/run_detail.py as is.
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T6 runs_app · Complexity 5 · Est. context 36k
**Owns:** skills/swarm/scripts/runs_app.py, tests/scripts/test_runs_app.py
**Components:** 1
**LOC owned:** 430
**Tests:** fast
**Model:** sonnet
**Consumes:** runs_render.list_screen(model, now: float, cols: int, rows: int, opts: dict) -> list (T2) · run_detail.Detail(provider, run: dict) -> Detail (T5)
**Produces:** runs_app.App(provider, root, clock, size) -> App
e.g. runs_app.App(fake, tmp, lambda: 1000.0, lambda: (100, 30)) -> App with view "welcome"; key("right") opens; key("left") goes back; key("q") -> "quit"
**Review Focus:** ← → navigation; `?` only with empty input; `s` status filter; plan toast "no plan for this run yet"; innomd asked once
**Test code (contracts):** port S/tests/test_app.py and the app parts of S/tests/test_f_proto_4.py, S/tests/test_f_proto_5.py
**Notes:** Port S/app.py as runs_app.py.
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T7 runs_tui runtime · Complexity 6 · Est. context 40k
**Owns:** skills/swarm/scripts/runs_tui.py, tests/scripts/test_runs_tui.py
**Components:** 1
**LOC owned:** 380
**Tests:** fast
**Model:** sonnet
**Consumes:** runs_app.App(provider, root, clock, size) -> App (T6) · runs_pane.verb(root, argv: list, cmd: str, owner_pid: int, env=None, run=None) -> str (T3)
**Produces:** runs_tui.main(argv: list) -> int
e.g. runs_tui.main(["close"]) -> 0 printing "nothing open"; main([]) without a tty -> 1 "runs_tui needs an interactive terminal"
**Review Focus:** terminal restored on every exit; owner-PID, idle, q and Ctrl-C close the pane; 401 stops retries; 404 falls back to polling; real provider from `factory_registry` (active factory), missing verbs -> fallback; not logged in -> "not logged in: run /superlite:factory login"
**Test code (contracts):** port S/tests/test_runtime.py and S/tests/test_integrated.py (with runs_fake), plus test_real_provider_fallback (a provider without visible_runs/workspace_events uses runs() + polling)
**Notes:** Port S/runs_tui.py; drop `--factory fake`; the pane command is `bash <superlite-cli> runs_tui --owner-pid <pid>`; `--idle` takes minutes (default 20). Uses T8's verbs when present (`superlite-cli task T8`).
**Steps:** 1 port tests, 2 run: FAIL, 3 port, 4 run: PASS

### T8 cloud verbs · Complexity 4 · Est. context 28k
**Owns:** skills/swarm/scripts/cloud_client.py, skills/swarm/scripts/cloud_factory.py, tests/scripts/test_cloud_runs_api.py
**Components:** 1
**LOC owned:** 120
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** cloud_client.Client.visible_runs() -> list[dict] · cloud_client.Client.workspace_events(after: int = 0) -> Iterator · cloud_client.Client.plan(ref: str) -> list[dict] · cloud_client.Client.last_event_id() -> int
e.g. cloud_client.Client.visible_runs() -> GET /api/runs list; 404 -> CloudError status 404
e.g. cloud_client.Client.workspace_events(5) -> SSE GET /api/events with Last-Event-ID 5, yields {"id", "kind", "data"} (reuse cloud_stream's reader)
e.g. cloud_client.Client.plan("me/x") -> GET /api/runs/me/x/plan -> list of {path, kind, markdown}
**Review Focus:** additive only (existing methods/tests untouched); CloudFactory exposes the same four verbs; 401/404 status kept on CloudError
**Test code (contracts):** test_visible_runs · test_visible_runs_404 · test_workspace_events_sse_after · test_plan · test_401_status · test_cloud_factory_exposes_verbs (all against cloud_fake.serve)
**Steps:** 1 failing tests, 2 run: FAIL, 3 implement, 4 run: PASS

### T9 hooks and send wiring · Complexity 4 · Est. context 26k
**Owns:** hooks/session-end, hooks/hooks.json, hooks/hooks-cursor.json, hooks/session-start, skills/swarm/scripts/factory.py, tests/scripts/test_runs_hooks.py
**Components:** 1
**LOC owned:** 90
**Tests:** fast
**Model:** sonnet
**Consumes:** runs_pane.verb(root, argv: list, cmd: str, owner_pid: int, env=None, run=None) -> str (T3)
**Produces:** hooks.session_end_close() -> None
e.g. hooks.session_end_close() -> `hooks/session-end` runs `superlite-cli runs_tui close` (fail-open, exit 0, silent)
e.g. session-start: when a factory is logged in and auto is on, starts `superlite-cli runs_tui open --if-auto --owner-pid $PPID` in the background (no wait), else under no multiplexer adds one hint line; factory.cmd_send calls the same open after printing (non-fatal)
**Review Focus:** session-start time unchanged (backgrounded, < 50 ms added); fail-open everywhere; SUPERLITE_NO_RUNS_PANE=1 skips; existing hook tests pass
**Test code (contracts):** test_session_end_closes · test_session_end_fail_open · test_session_start_backgrounds_open · test_session_start_opt_out · test_send_opens_pane (fake superlite-cli on PATH)
**Steps:** 1 failing tests, 2 run: FAIL, 3 implement, 4 run: PASS

### T10 docs and command · Complexity 2 · Est. context 16k
**Owns:** commands/runs-tui.md, docs/tools.md, docs/hooks.md, README.md, skills/swarm/scripts/superlite-cli, commands/setup.md
**Components:** 1
**LOC owned:** 90
**Tests:** fast
**Model:** haiku
**Kind:** mechanical
**Consumes:** none
**Produces:** docs.runs_tui_row() -> str
e.g. docs.runs_tui_row() -> "| `runs_tui` | run, open, close, auto on/off/status/prefer, clean: the runs pane |" in docs/tools.md
**Review Focus:** command .md frontmatter; setup lists innomd (recommended, `uv tool install innomd==0.5.1` on a yes); tool header comment lists runs_tui
**Test code (contracts):** existing tests/scripts/test_*commands_md.py pass
**Steps:** 1 edit, 2 run tests: PASS

### T11 hook contract and test isolation · Complexity 1 · Est. context 10k
**Owns:** tests/scripts/conftest.py, tests/scripts/test_hooks_contract.py, tests/scripts/test_human_gate.py
**Components:** 1
**LOC owned:** 10
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** none
**Notes:** Follow-up fix F-T9-1: SessionEnd registered in the hook contract lists; autouse SUPERLITE_NO_RUNS_PANE=1 so no test opens a pane.
**Steps:** 1 edit, 2 run: PASS

### T12 e2e harness isolation · Complexity 1 · Est. context 10k
**Owns:** tests/scripts/factory_e2e.py
**Components:** 1
**LOC owned:** 6
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** none
**Notes:** Follow-up fix F-FR-3: the e2e env strips HERDR_*/TMUX* and sets SUPERLITE_NO_RUNS_PANE=1 so `factory send` never opens a real pane.
**Steps:** 1 edit, 2 run: PASS

### T13 runs-tui state dir helper · Complexity 1 · Est. context 10k
**Owns:** skills/swarm/scripts/state.py
**Components:** 1
**LOC owned:** 5
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** state.runs_tui_dir(root) -> Path
e.g. state.runs_tui_dir("/r") -> Path("/r/.superlite/runs-tui")
**Notes:** Follow-up fix F-FR-5: the repo rule keeps `.superlite` spelled only in state.py.
**Steps:** 1 edit, 2 run: PASS
