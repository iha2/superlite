"""Run previews: `superlite-cli preview`, the feed line, and `o` in the runs TUI."""
import json
import os
import shutil
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_watch  # noqa: E402
import preview  # noqa: E402
import run_previews  # noqa: E402
import runs_app  # noqa: E402
import runs_fake  # noqa: E402

_GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
BASH = _GIT_BASH if os.name == "nt" and os.path.exists(_GIT_BASH) else shutil.which("bash")
TPL = "https://abc123def456-{port}.preview.example.com/"
URL = "https://abc123def456-3000.preview.example.com/"


def cli(*args, template=None):
    env = {k: v for k, v in os.environ.items() if k != "SLCLOUD_PREVIEW_URL"}
    if template is not None:
        env["SLCLOUD_PREVIEW_URL"] = template
    return subprocess.run([BASH, str(SCRIPTS / "superlite-cli"), "preview", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


# --- CLI -------------------------------------------------------------------

def test_cloud_sandbox_prints_template_url():
    r = cli("3000", "dashboard", template=TPL)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"preview: dashboard {URL}"


def test_local_prints_localhost_and_port_as_label():
    r = cli("5173")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "preview: 5173 http://localhost:5173/"


def test_label_of_several_words():
    assert cli("8000", "api", "server", template=TPL).stdout.strip().startswith("preview: api server https://")


@pytest.mark.parametrize("bad", ["0", "abc", "65536", "-1", "080", "\u00b2", "\uff13\uff10\uff10\uff10", "3\u0663"])
def test_bad_port_exits_2(bad):
    r = cli(bad)
    assert r.returncode == 2
    assert "usage" in r.stderr.lower()


def test_template_without_port_placeholder_falls_back_to_localhost():
    assert preview.preview_url(3000, "https://broken.example/") == "http://localhost:3000/"
    assert preview.preview_url(3000, "") == "http://localhost:3000/"
    assert preview.preview_url(3000, TPL) == URL


# --- feed line ---------------------------------------------------------------

def test_feed_renders_preview():
    ev = {"kind": "preview", "data": {"port": 3000, "label": "dashboard", "url": URL}}
    assert cloud_watch.render(ev, color=False) == f"\u2197 preview dashboard \u2192 {URL}"
    ev["data"]["label"] = ""
    assert cloud_watch.render(ev, color=False) == f"\u2197 preview 3000 \u2192 {URL}"
    assert cloud_watch.render({"kind": "preview", "data": {"port": 3000}}, color=False) is None
    assert "\x1b[36m" in cloud_watch.render({"kind": "preview", "data": {"port": 1, "url": URL}}, color=True)


def test_feed_preview_is_escape_safe_and_http_only():
    ev = {"kind": "preview", "data": {"port": 1, "label": "a\x1b[31mb\x1b]8;;x\x07", "url": URL}}
    assert "\x1b" not in cloud_watch.render(ev, color=False)
    for bad in ("javascript:alert(1)", "u", "ftp://x/"):
        assert cloud_watch.render({"kind": "preview", "data": {"port": 1, "url": bad}}, color=False) is None


# The server's detection pattern (superlite-cloud src/slcloud/previews.py); the documented invocation must match it.
# It needs the CLI first in a simple command (the server splits a call at separators first).
SERVER_PATTERN = re.compile(
    r"^\s*(?:(?:[A-Za-z_][A-Za-z0-9_]*=\S*|env|exec|command|nohup|then|do|else|elif|if|while|until|!)\s+)*"
    r"(?:(?:\S*/)?(?:bash|sh|zsh)\s+)?[\"']?(?:[^\s\"';&|]*/)?superlite-cli[\"']?"
    r"\s+preview\s+([1-9][0-9]{0,4})(?![0-9])(?:\s+(.*?))??\s*(?=$|[<>]|\s[0-9]+[<>])",
    re.S,
)


def test_documented_invocations_are_detected_by_the_server():
    doc = (ROOT / "skills" / "swarm" / "implementing.md").read_text(encoding="utf-8")
    examples = re.findall(r"`([^`]*superlite-cli[^`]* preview [^`]*)`", doc)
    assert examples, "implementing.md shows how to announce a preview"
    for ex in examples:
        cmd = ex.replace("<port>", "3000").replace(" [label]", " dashboard")
        assert SERVER_PATTERN.match(cmd), ex


def test_label_follows_server_rules():
    long = "x" * 70
    out = cli("3000", long).stdout.strip()
    assert out == f"preview: {'x' * 60} http://localhost:3000/"
    assert cli("3000", '"my app"').stdout.strip() == "preview: my app http://localhost:3000/"


# --- latest_url ----------------------------------------------------------------

def test_latest_url_newest_http_wins():
    evs = [{"kind": "preview", "data": {"url": "https://old/"}},
           {"kind": "text", "data": {"text": "x"}},
           {"kind": "preview", "data": {"url": URL}},
           {"kind": "preview", "data": {"url": "javascript:alert(1)"}},
           {"kind": "preview", "data": None}]
    assert run_previews.latest_url(evs) == URL
    assert run_previews.latest_url([{"kind": "preview", "data": {"url": "http://x/\x1b[2J"}}]) == ""
    assert run_previews.latest_url([]) == ""
    assert run_previews.latest_url(None) == ""


class _Live:
    """A provider whose events() is a live stream: history, then it blocks like an open SSE connection."""
    def __init__(self, history):
        self.history, self.gate = history, threading.Event()

    def events(self, ref, after=0):
        yield from self.history
        self.gate.wait(30)


def test_fetch_url_does_not_block_on_a_live_stream():
    p = _Live([{"kind": "text", "data": {}}, {"kind": "preview", "data": {"url": URL}}])
    t0 = time.monotonic()
    assert run_previews.fetch_url(p, "r") == URL
    assert time.monotonic() - t0 < 5
    p.gate.set()


def test_fetch_url_on_a_live_stream_without_preview_returns_empty_quickly():
    p = _Live([{"kind": "text", "data": {}}])
    t0 = time.monotonic()
    assert run_previews.fetch_url(p, "r") == ""
    assert time.monotonic() - t0 < 5
    p.gate.set()


class _StreamingClient(run_previews.cloud_client.Client):
    """Like CloudFactory: events() is an endless stream; the base Client.events is one JSON GET."""
    opened = 0

    def events(self, ref, after=0):
        type(self).opened += 1
        while True:
            yield {"kind": "text", "data": {}}
            time.sleep(0.01)

    def _call(self, method, path, body, ref=None):
        assert method == "GET" and path.endswith("/events")
        return [{"kind": "preview", "data": {"url": URL}}]


def test_fetch_url_on_a_cloud_client_reads_history_without_opening_a_stream():
    c = _StreamingClient("http://x", "tok")
    t0 = time.monotonic()
    for _ in range(3):
        assert run_previews.fetch_url(c, "r") == URL
    assert _StreamingClient.opened == 0
    assert time.monotonic() - t0 < 1.0


def test_fetch_url_unwraps_the_tuis_polling_provider():
    """runs_tui wraps the cloud client in _Polling; the wrapped client must still use the history GET."""
    import runs_tui
    c = runs_tui._Polling(_StreamingClient("http://x", "tok"))
    before = _StreamingClient.opened
    t0 = time.monotonic()
    assert run_previews.fetch_url(c, "r") == URL
    assert _StreamingClient.opened == before
    assert time.monotonic() - t0 < 1.0


def test_latest_url_picks_highest_event_id_not_arrival_order():
    old = {"id": 5, "kind": "preview", "data": {"url": "https://old/"}}
    new = {"id": 9, "kind": "preview", "data": {"url": URL}}
    assert run_previews.latest_url([new, old]) == URL
    assert run_previews.latest_url([old, new]) == URL


def test_fetch_url_stops_reading_a_stream_after_the_wait():
    closed = []

    class Endless:
        def events(self, ref, after=0):
            try:
                while True:
                    yield {"kind": "text", "data": {}}
                    time.sleep(0.01)
            finally:
                closed.append(ref)

    assert run_previews.fetch_url(Endless(), "r", wait=0.2) == ""
    for _ in range(100):
        if closed:
            break
        time.sleep(0.02)
    assert closed == ["r"]


def test_fetch_url_swallows_provider_errors():
    class Down:
        def events(self, ref):
            raise run_previews.cloud_client.CloudError("cloud unreachable")
    assert run_previews.fetch_url(Down(), "x") == ""


# --- runs TUI `o` ----------------------------------------------------------------

T0 = 1_000_000.0


@pytest.fixture
def app(tmp_path):
    d = tmp_path / ".superlite" / "runs-tui"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"welcomed": True}))
    fake = runs_fake.FakeFactory(clock=lambda: T0)
    return runs_app.App(fake, tmp_path, lambda: T0, lambda: (100, 30)), fake


def _announce(fake, a):
    run = fake._get(a.model.selected()["ref"])
    fake._emit("preview", run, port=3000, label="dashboard", url=URL)


def test_o_in_list_opens_selected_runs_preview(app):
    a, fake = app
    _announce(fake, a)
    assert a.key("o") == f"browser:{URL}"


def test_o_in_list_without_preview_says_so(app):
    a, _ = app
    assert a.key("o") is None
    assert run_previews.NONE in "\n".join(a.screen())


def test_o_in_detail_opens_preview_and_types_when_input_has_text(app):
    a, fake = app
    _announce(fake, a)
    assert a.key("enter") is None
    assert a.view == "detail"
    assert a.key("o") == f"browser:{URL}"
    a.key("h")
    assert a.key("o") is None
    assert a.editor.buf.endswith("o")


def test_o_in_detail_without_preview_flashes(app):
    a, _ = app
    a.key("enter")
    assert a.key("o") is None
    assert run_previews.NONE in "\n".join(a.screen())


def test_o_in_list_with_no_run_selected_does_not_crash(app):
    a, _ = app
    a.model.selected = lambda: None
    assert a.key("o") is None
    assert run_previews.NONE in "\n".join(a.screen())


def test_o_in_detail_prefers_newer_history_over_a_partial_feed(app, monkeypatch):
    a, fake = app
    _announce(fake, a)
    a.key("enter")
    newer = "https://abc123def456-4000.preview.example.com/"
    monkeypatch.setattr(a.detail, "events", lambda: [{"id": 1, "kind": "preview", "data": {"url": URL}}])
    monkeypatch.setattr(run_previews, "fetch_events",
                        lambda p, ref, wait=run_previews.HISTORY_S: [{"id": 7, "kind": "preview", "data": {"url": newer}}])
    assert a.key("o") == f"browser:{newer}"
