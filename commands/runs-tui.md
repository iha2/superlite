---
description: Open the runs pane beside this session (every run you can see, live), or close it, or switch auto-open.
argument-hint: "[open|close|auto on|off|status|prefer on|off|clean]"
---

Run `superlite-cli runs_tui ${ARGUMENTS:-open}` and print its output only. `open` does nothing when the pane is already open; `close` closes it; `auto on|off|status` switches auto-open (`prefer on|off` sets it for every project). Never run `superlite-cli runs_tui` with no verb inline in this session: it is a full-screen app and would block you. Outside herdr and tmux the command prints the line to run by hand in another terminal. Change nothing else.
