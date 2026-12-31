"""prices defaults: the session-start instruction to look up the default models' missing prices."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))

import prices  # noqa: E402


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    cwd = tmp_path / "project"
    (cwd / ".superlite").mkdir(parents=True)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("SUPERLITE_HOST", "claude-code")
    monkeypatch.setattr(prices, "fetch_json", lambda *a, **k: pytest.fail("prices defaults must never fetch"))
    return cwd


def _provider(cwd, name):
    (cwd / ".superlite" / "agents.json").write_text(json.dumps({"provider": {"name": name}}), encoding="utf-8")


def test_names_every_unpriced_default_model():
    line = prices.defaults_line()
    assert line.startswith("PRICE DEFAULTS: provider=anthropic models=haiku,sonnet,opus:")
    assert "without asking the user" in line and "official pricing page" in line and "source=<url" in line


def test_set_and_skipped_models_are_left_alone():
    prices.remember("sonnet", 1.0, 2.0, "user")
    prices.skip("opus")
    assert " models=haiku:" in prices.defaults_line()


def test_silent_when_all_are_priced(claude_prices, capsys):
    assert prices.main(["defaults"]) == 0
    assert capsys.readouterr().out == ""


def test_project_price_counts(project):
    (project / "superlite.json").write_text(json.dumps({"version": 1, "models": {"haiku": {"input": 1, "output": 2}}}), encoding="utf-8")
    assert " models=sonnet,opus:" in prices.defaults_line()


def test_other_provider_names_its_real_ids(project):
    _provider(project, "openai")
    want = json.loads((ROOT / "skills/swarm/config/providers/openai.json").read_text(encoding="utf-8"))["sizes"]
    assert f"provider=openai models={want['small']},{want['mid']},{want['large']}:" in prices.defaults_line()


def test_live_price_list_needs_no_lookup(project):
    _provider(project, "openai-compatible")
    assert prices.defaults_line() is None


def test_a_price_set_by_alias_prices_the_full_model_id():
    import metrics
    prices.remember("sonnet", 2.0, 10.0, "https://example.test/pricing")
    tok = dict(metrics._empty(), input=1_000_000)
    assert metrics.spend(tok, metrics.load_prices(), "claude-sonnet-5-6") == (pytest.approx(2.0), None)


HOSTS = {"claude": "CLAUDE_PLUGIN_ROOT", "cursor": "CURSOR_PLUGIN_ROOT", "copilot": "COPILOT_CLI", "muse": "MUSE_PLUGIN_ROOT"}


def _hook(cwd, host):
    env = dict(os.environ, SUPERLITE_PYTHON=sys.executable)
    for k in (*HOSTS.values(), "SUPERLITE_HOST"):  # as in a real session: nothing names the host but its own variable
        env.pop(k, None)
    env[HOSTS[host]] = "1" if host == "copilot" else str(ROOT)
    r = subprocess.run([shutil.which("bash"), str(ROOT / "hooks" / "session-start")], cwd=cwd, env=env, input="",
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("host", sorted(HOSTS))
def test_session_start_injects_the_line_until_priced(project, request, host):
    assert "PRICE DEFAULTS: provider=anthropic models=haiku,sonnet,opus:" in _hook(project, host)
    request.getfixturevalue("claude_prices")
    assert "PRICE DEFAULTS" not in _hook(project, host)
