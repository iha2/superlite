"""Run previews: `superlite-cli preview`, the feed line, and `o` in the runs TUI."""
import json
import os
import shutil
import subprocess
import sys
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
                          capture_output=True, text=True, env=env)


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


@pytest.mark.parametrize("bad", ["0", "abc", "65536", "-1", "080"])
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
    assert cloud_watch.render(ev, color=False) == f"\u2197 preview dashboard: {URL}"
    ev["data"]["label"] = ""
    assert cloud_watch.render(ev, color=False) == f"\u2197 preview 3000: {URL}"
    assert cloud_watch.render({"kind": "preview", "data": {"port": 3000}}, color=False) is None
    assert "\x1b[36m" in cloud_watch.render({"kind": "preview", "data": {"port": 1, "url": URL}}, color=True)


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
