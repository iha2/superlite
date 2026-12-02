# Cloud agent panel integration (superlite plugin)

**Goal:** `superlite-cli cloud watch <ref>` on a real terminal shows the run's feed scrolling at the top, a pinned agent tree (nested by parent; tier, task, clock, tokens; green running, grey done, red failed) and an editable input line for nudges, `/approve` and `/cancel`. With no tty, or with a dumb terminal, the output is the same plain lines as today.
**Architecture:** `term_io` puts the console in raw mode on POSIX (termios) and Windows (kernel32 console modes with VT input and output), so the same byte stream feeds the editor everywhere. `agent_panel.PanelModel` turns `agent` events into tree rows and feed lines. `line_editor.LineEditor` is a raw-mode line editor. `agent_screen.Screen` is an ANSI scroll-region painter. `cloud_watch.main` opens the Screen and the raw key reader only when `_panel_ok()` holds; otherwise it keeps today's print loop and `_read_input` thread.
**Tech stack:** Python 3.12, pytest (stdlib only: termios on POSIX, ctypes kernel32 on Windows, pty in tests)
**Detail:** contracts
**Full suite:** yes
**Target-min:** 20
**Ignore:** .venv/, .superlite/sandboxes/, 2026-11-27-cloud-agent-panel.feature.md
**Review plan:** docs/plans/2026-11-27-cloud-agent-panel.feature.md

## Global constraints

- Port, never merge. The reference is `S` = `/private/tmp/claude-501/-Users-iheatuwogu-Projects-supers/b25c9915-e772-40b6-9639-114d5f98e50b/scratchpad/proto-ref/`: `S/src/agent_panel.py`, `S/src/screen.py`, `S/src/replay.py` (main-loop shape: `raw_fd`, `read_keys`, ticker, SIGWINCH, SIGTERM) and `S/tests/test_panel.py`, `S/tests/test_screen.py`, `S/tests/test_replay.py`. Read it. Never import from it. Nothing under `S` is in any Owns.
- Test command: `uv run pytest -q`. No network.
- Wire shape (frozen, produced by superlite-cloud PR #6): `cloud_stream.events` yields `{"id": <stream id>, "kind": "agent", "data": {"step", "id", "parent", "type", "tier", "task", "state", "tokens"}}`. Only `kind`, `data.id` and `data.state` are guaranteed, and consumers tolerate missing keys. The agent id is `data["id"]`, never the stream id.
- Frozen: `cloud_watch.render`, `clean`, `use_color`, `handle_input`, `_finished`, `_is_terminal`, and the argparse flags. Every existing test in `tests/scripts/test_cloud_watch.py` passes unchanged. That includes `test_a_terminal_streams_even_under_an_agent`: a StringIO whose isatty is True must still get exactly the plain lines.
- Examples come from `tests/fixtures/agent_events.json`: A = `toolu_01CCzTk6ChrKFXqbJGzyq8AH` and B = `toolu_013vSWEaVAkM9DRxP7amjwkR`, both `general-purpose`, tier `haiku`. A ends done at 17875 tokens.

```mermaid
flowchart LR
  T1[agent_panel model]
  T2[line editor]
  T5[agent screen]
  T6[term io posix + windows]
  T3[cloud_watch wiring]
  T4[docs]
  %% taskgraph
  T1 --> T3
  T2 --> T3
  T5 --> T3
  T6 --> T3
```

## File structure

scripts/agent_panel.py model · scripts/line_editor.py editor · scripts/agent_screen.py screen · scripts/term_io.py raw input · scripts/cloud_watch.py wiring · tests/fixtures/agent_events.json seam copy · README.md watch bullet

## Core

### T1 agent panel model · Complexity 3 · Est. context 16k
**Owns:** skills/swarm/scripts/agent_panel.py, tests/scripts/test_agent_panel.py, tests/fixtures/agent_events.json
**Components:** 1
**LOC owned:** 230
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** agent_panel.PanelModel(run: str) · PanelModel.apply(event: dict, at: float, color: bool = False) -> str | None · PanelModel.finish_all(at: float) -> None · PanelModel.running() -> int · PanelModel.rows(now: float, width: int, max_rows: int, color: bool) -> list[str] · agent_panel.flatten(wire: dict) -> dict | None
e.g. flatten({"id": 7, "kind": "agent", "data": {"step": 3, "id": A, "state": "start", "type": "general-purpose", "tier": "haiku", "task": "Foreground ok reply"}}) -> {"kind": "agent", "id": A, "state": "start", "type": "general-purpose", "tier": "haiku", "task": "Foreground ok reply"}; flatten({"kind": "text", "data": {}}) -> None; flatten({"kind": "agent", "data": None}) -> None
e.g. apply(start A, 0.0) -> "▶ general-purpose (haiku) started Foreground ok reply"; apply(done A tokens 17875, 4.0) -> "■ general-purpose finished Foreground ok reply"
e.g. rows(5.0, 80, 10, False)[0] starts "agents · <run> · 1 running"
**Review Focus:** test_seam_fixture_replays (every event in tests/fixtures/agent_events.json applies without error: A ends done, B ends done, tokens add up); test_flatten; plus the ported S/tests/test_panel.py cases (nesting, unknown parent goes to the root, duplicate start ignored, overflow keeps running agents and shows "+N more", colors, width truncation)
**Test code (contracts):** port `S/tests/test_panel.py` into tests/scripts/test_agent_panel.py, add test_flatten and test_seam_fixture_replays
**Probe entry:** none - library module, covered by its tests
**Notes:** Port `S/src/agent_panel.py` as is and add `flatten`. Copy `S/../agent_events.json` (the scratchpad root file) byte for byte to tests/fixtures/agent_events.json. The model is total: bad input returns None and never raises. Rows never exceed `width` visible characters, ANSI excluded.

### T2 line editor · Complexity 3 · Est. context 30k
**Owns:** skills/swarm/scripts/line_editor.py, tests/scripts/test_line_editor.py
**Components:** 1
**LOC owned:** 220
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** line_editor.LineEditor() · LineEditor.feed(data: bytes) -> list[tuple[str, str | None]] (actions "submit", "exit", "redraw") · attributes buf: str, cur: int, history: list[str]
e.g. LineEditor().feed(b"hi\r") -> [("submit", "hi")]; feed(b"\x03") on an empty buffer -> [("exit", None)]; feed(b"\x1b[1;5D") moves one word left; feed(b"\x0c") -> [("redraw", None)]
**Review Focus:** the ported LineEditor cases from S/tests/test_screen.py (ctrl keys, word motion, history, UTF-8 split across feeds, unknown CSI and SS3 swallowed, control bytes never inserted)
**Test code (contracts):** port the LineEditor tests of `S/tests/test_screen.py` into tests/scripts/test_line_editor.py
**Probe entry:** none - library module, covered by its tests
**Notes:** Port the `LineEditor` class of `S/src/screen.py` as is. Stdlib only.

### T5 agent screen · Complexity 3 · Est. context 28k
**Owns:** skills/swarm/scripts/agent_screen.py, tests/scripts/test_agent_screen.py
**Components:** 1
**LOC owned:** 200
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** agent_screen.Screen(out, size: Callable[[], tuple[int, int]], rows: Callable[[float, int, int], list[str]]) · Screen.start() · Screen.feed(line: str) · Screen.redraw(now: float) · Screen.refresh(now: float) · Screen.set_input(buf: str, cur: int) · Screen.close()
e.g. Screen.start() writes a scroll region "\x1b[1;<bottom>r"; Screen.close() writes "\x1b[r" and shows the cursor
**Review Focus:** the ported Screen cases from S/tests/test_screen.py (layout, resize clears old panel rows, input row and cursor park, close restores the scroll region); test_feed_multiline (a feed line with "\n" scrolls each part)
**Test code (contracts):** port the Screen tests of `S/tests/test_screen.py` into tests/scripts/test_agent_screen.py
**Probe entry:** none - library module, covered by its tests
**Notes:** Port the `Screen` class of `S/src/screen.py` as is. Stdlib only. All writes go through the lock.

### T6 terminal io: POSIX and Windows raw input · Complexity 4 · Est. context 28k
**Owns:** skills/swarm/scripts/term_io.py, tests/scripts/test_term_io.py
**Components:** 1
**LOC owned:** 220
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** term_io.supported(stdin, stdout) -> bool · term_io.RawInput(stdin) context manager (enter: raw mode on; exit: the saved mode restored, even after an exception) · RawInput.read() -> bytes (blocking; b"" on EOF or after close) · term_io.enable_vt(stdout) -> bool · term_io.watches_resize() -> bool (True when SIGWINCH exists; else the caller polls the size)
e.g. POSIX: supported(<pty slave>, <pty slave>) with TERM=xterm-256color -> True; TERM=dumb -> False; io.StringIO -> False
e.g. Windows: supported() -> True when both handles are consoles (GetConsoleMode succeeds) and enable_vt(stdout) succeeds; TERM is not required on Windows, but TERM=dumb still turns the panel off
e.g. Windows: inside RawInput, typing Left arrow yields b"\x1b[D" and Ctrl-C yields b"\x03" (VT input on, processed input off), so line_editor.LineEditor needs no Windows branch
**Review Focus:** test_posix_raw_roundtrip (pty: mode changed inside, restored after, restored after an exception); test_posix_read_bytes; test_supported_matrix; test_windows_backend_with_fake_kernel32 (a fake kernel32 records SetConsoleMode flags: VT processing on stdout; VT input on and line, echo, processed input off on stdin; the original modes restored on exit); test_windows_read_utf8 (fake ReadConsoleW returning "é\x1b[D" -> b"\xc3\xa9\x1b[D"); real-console tests marked skipif not Windows or not a console
**Test code (contracts):** new tests/scripts/test_term_io.py
**Probe entry:** none - library module, covered by its tests
**Notes:** POSIX backend: termios/tty, the flags of `raw_fd` in `S/src/replay.py`, then os.read(fd, 1024). Windows backend: ctypes `windll.kernel32` GetStdHandle, GetConsoleMode and SetConsoleMode with ENABLE_VIRTUAL_TERMINAL_PROCESSING (0x0004) on stdout and ENABLE_VIRTUAL_TERMINAL_INPUT (0x0200) on stdin with ENABLE_LINE_INPUT, ENABLE_ECHO_INPUT and ENABLE_PROCESSED_INPUT cleared; read with ReadConsoleW into a wide buffer and encode it as UTF-8. Import ctypes and termios lazily inside each backend so both modules import on every OS. Make the kernel32 object injectable for tests. Stdlib only.

### T3 cloud_watch panel wiring · Complexity 5 · Est. context 30k
**Owns:** skills/swarm/scripts/cloud_watch.py, tests/scripts/test_cloud_watch_panel.py
**Components:** 1
**LOC owned:** 330
**Tests:** fast
**Model:** sonnet
**Consumes:** PanelModel, flatten, LineEditor, Screen, term_io.supported, term_io.RawInput, term_io.enable_vt, term_io.watches_resize
**Produces:** cloud_watch._panel_ok(stdin, stdout) -> bool · cloud_watch.main(argv) unchanged signature: panel mode when `_panel_ok(sys.stdin, sys.stdout)`, plain mode otherwise
e.g. _panel_ok(io.StringIO(), _Tty()) -> False (no real fd, so the frozen test still gets plain lines on every OS); _panel_ok on a pty pair with TERM=xterm-256color -> True; the same with TERM=dumb -> False; NO_COLOR alone does not disable the panel (rows are just uncolored)
e.g. plain mode with agent events in the stream: each agent event prints its PanelModel.apply line ("▶ general-purpose (haiku) started …") through print, and render() output for other kinds is unchanged
**Review Focus:** test_plain_mode_unchanged_for_stringio_tty (the frozen test shape); test_plain_agent_lines; test_panel_ok_matrix; test_panel_mode_in_pty (fork a pty and run main with patched cloud_config/cloud_stream: the output holds the scroll region, the "agents ·" header and the "✓ login_fix done" feed line, and ends with "\x1b[r"; the tty is restored); test_panel_input_submits (bytes "hello\r" then "/approve\r" written to the pty master reach client.nudge and client.respond); test_ctrl_c_exits_cleanly (rc 0, terminal restored); the pty tests skip on Windows, where test_term_io's fake-kernel32 cases and the windows-latest CI job cover the backend; test_cloud_error_masks_token_in_panel_mode
**Test code (contracts):** new tests/scripts/test_cloud_watch_panel.py; reuse the patching shape of tests/scripts/test_cloud_watch.py `_main`
**Probe entry:** `superlite-cli cloud watch <ref>` (`cloud_watch.main`)
**Notes:** `_panel_ok(stdin, stdout)` returns `term_io.supported(stdin, stdout)`; it never imports termios itself. Panel mode follows `S/src/replay.py` main: Screen(sys.stdout, shutil size, rows under a model lock), a ticker thread redrawing once a second, plus on SIGWINCH when `term_io.watches_resize()` (the handler only sets an Event; on Windows the ticker compares the size each tick and redraws on change), a key reader thread looping `RawInput.read()` into LineEditor; a submit calls handle_input(client, a.ref, text) and shows "→ sent" or the cleaned CloudError on the feed; "exit" calls `_thread.interrupt_main()`. Each stream event: `flatten` then `model.apply` for agent events (feed line when it returns text), else `render(ev, color=use_color(sys.stdout))` to `screen.feed`. A terminal status calls `model.finish_all` then `redraw`. On `_finished` return 0. `finally`: stop threads, `screen.close()`, exit RawInput (restores the console mode), restore the SIGTERM and SIGWINCH handlers. Plain mode: today's loop, plus agent events print their apply line (uncolored when `use_color` is False).

### T4 docs · Complexity 1 · Est. context 8k
**Owns:** README.md
**Components:** 1
**LOC owned:** 30
**Tests:** none
**Kind:** mechanical
**Model:** haiku
**Consumes:** none
**Produces:** one bullet in README.md "### Watch a run" (after the `/superlite:tail` bullet) for `/superlite:watch` on a cloud run
e.g. it says: feed on top, agent tree pinned above the input line, colors, the keys (Enter, Ctrl-C/Ctrl-D on an empty line exits, Ctrl-L redraws, arrows and Ctrl-A/E/W/U/K, history), `/approve`, `/cancel`, and the plain fallback (no tty, TERM=dumb, or piped)
**Review Focus:** none
**Test code (contracts):** none
**Probe entry:** none - docs
**Notes:** One bullet of at most 3 sentences in the README's existing style; change nothing else in README.md. Do not edit commands/watch.md.
