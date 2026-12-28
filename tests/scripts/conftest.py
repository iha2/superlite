"""Keep the user's real ~/.superlite history out of the script tests: lint, schedule and predict read it."""
import sys

import pytest

# The developer's terminal multiplexer: a test that inherits these reaches real herdr/tmux and opens real panes.
MUX_VARS = ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "TMUX", "TMUX_PANE")


@pytest.fixture(autouse=True)
def _isolated_superlite_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "_sl_home"))


@pytest.fixture(autouse=True)
def _no_remembered_price_list_failures():
    """prices remembers a failed live list per process: a test must not inherit another test's failure."""
    mod = sys.modules.get("prices")
    if mod is not None and hasattr(mod, "_FAILED"):
        mod._FAILED.clear()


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


@pytest.fixture
def claude_prices(_isolated_superlite_home):
    """Remember the old shipped Claude prices (USD/Mtok) in the isolated home: opus 4/20/0.2, sonnet 2/10/0.1, haiku 0.1/0.5/0.01."""
    from pathlib import Path
    scripts = str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import prices
    prices.remember("opus", 4.0, 20.0, "test", cache_read=0.2)
    prices.remember("sonnet", 2.0, 10.0, "test", cache_read=0.1)
    prices.remember("haiku", 0.1, 0.5, "test", cache_read=0.01)


def pytest_configure(config):
    config.addinivalue_line("markers", "network_ok: the test may make real HTTP requests (no offline guard)")


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    """Tests never make real requests: real HTTP (prices.fetch_json, also used by recheck) fails as a network error does, and
    subprocess CLIs get a dead proxy so their fetches fail fast. A test that patches fetch_json itself overrides this."""
    if request.node.get_closest_marker("network_ok"):
        return
    import urllib.error
    import urllib.parse
    import urllib.request

    real_open = urllib.request.OpenerDirector.open

    def _offline(self, req, data=None, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if (urllib.parse.urlparse(url).hostname or "").lower() in ("127.0.0.1", "localhost", "::1"):
            return real_open(self, req, data, timeout) if timeout is not None else real_open(self, req, data)
        raise urllib.error.URLError("network disabled in tests")

    # prices.fetch_json (also used by recheck) opens through this, so it fails as a network error does; a test that
    # patches fetch_json or this method itself overrides it.
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _offline)
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
