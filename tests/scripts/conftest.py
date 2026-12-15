"""Keep the user's real ~/.superlite history out of the script tests: lint, schedule and predict read it."""
import sys

import pytest

# The developer's terminal multiplexer: a test that inherits these reaches real herdr/tmux and opens real panes.
MUX_VARS = ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "TMUX", "TMUX_PANE")


@pytest.fixture(autouse=True)
def _isolated_superlite_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "_sl_home"))


@pytest.fixture(autouse=True)
def _not_under_claude_code(monkeypatch):
    """Claude Code sets CLAUDECODE=1; tests that exercise the `session: enter` line set it themselves."""
    monkeypatch.delenv("CLAUDECODE", raising=False)


@pytest.fixture(autouse=True)
def _claude_session(monkeypatch):
    """Attachment is per session (<home>/attach/<session>.json): tests run as the session `test-session`."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "test-session")
    hook = sys.modules.get("cloud_hook")
    if hook is not None:  # a hook/status-line main in an earlier test pins the session for its process
        hook.set_session(None)


@pytest.fixture(autouse=True)
def _no_runs_pane(monkeypatch):
    """factory send opens a runs_tui pane under tmux/herdr: no test may; the open-path tests delenv this."""
    monkeypatch.setenv("SUPERLITE_NO_RUNS_PANE", "1")


@pytest.fixture(autouse=True)
def _no_multiplexer(monkeypatch):
    """No test sees the developer's herdr/tmux; tests that need one set it (and inject run= or a fake binary)."""
    for k in MUX_VARS:
        monkeypatch.delenv(k, raising=False)
