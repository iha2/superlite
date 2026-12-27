import json
import os
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import agent_roles  # noqa: E402
import roles  # noqa: E402

REAL = os.environ.get("SUPERLITE_REAL") == "1"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    d = tmp_path / "proj"
    d.mkdir()
    monkeypatch.chdir(d)
    tools = types.ModuleType("agent_tools")
    tools.check = lambda slot, agent, cwd: None
    monkeypatch.setitem(sys.modules, "agent_tools", tools)
    return d


@pytest.fixture
def fakes(monkeypatch):
    """Fake recheck, probe and roles.provider unless SUPERLITE_REAL=1; the dict records calls."""
    calls = {"findings": [], "confirm": [], "prepare": [], "check": [], "probe_status": {}}
    if REAL:
        return calls
    rc = types.ModuleType("recheck")
    rc.findings = lambda p, prof, slots, base_url=None, days=30: (
        calls["findings"].append((p, dict(slots), base_url, days)) or ["RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"])
    rc.confirm = lambda p, models=None: calls["confirm"].append(p)
    monkeypatch.setitem(sys.modules, "recheck", rc)
    pr = types.ModuleType("probe")
    pr.prepare = lambda slot, r, cwd: (calls["prepare"].append(slot) or
                                       {"folder": ".superlite/probes/roles/review-1", "nonce": "a1", "line": 'Agent(model="x")'})
    pr.check = lambda folder: (calls["check"].append(str(folder)) or {"result": "fail", "step": "edit: probe.txt"})
    pr.status = lambda p, m, a: calls["probe_status"].get((p, m, a))
    monkeypatch.setitem(sys.modules, "probe", pr)
    monkeypatch.setattr(roles, "provider", lambda cwd, harness="claude-code": {
        "name": "openai", "base_url": None, "api_key_env": "OPENAI_API_KEY", "recheck_days": 30,
        "sources": {"name": "project", "base_url": "profile", "api_key_env": "profile", "recheck_days": "default"}})
    return calls


def run(capsys, *argv):
    rc = agent_roles.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def pfile(cwd):
    return cwd / ".superlite" / "agents.json"


def test_set_provider_and_status(capsys, env, fakes):
    rc, out, _ = run(capsys, "set", "provider", "name=openai", "recheck_days=7")
    assert rc == 0 and "set provider" in out
    assert json.loads(pfile(env).read_text())["provider"] == {"name": "openai", "recheck_days": 7}
    run(capsys, "set", "provider", "base_url=http://localhost:11434/v1")
    assert json.loads(pfile(env).read_text())["provider"]["name"] == "openai"
    rc, out, _ = run(capsys, "status")
    assert rc == 0
    assert any(line.startswith("provider: name=openai") for line in out.splitlines())
    rc, out, _ = run(capsys, "unset", "provider")
    assert rc == 0 and "provider" not in json.loads(pfile(env).read_text())


def test_set_provider_global_and_keeps_agents(capsys, env, fakes):
    run(capsys, "set", "review", "model=sonnet")
    run(capsys, "set", "provider", "name=google")
    doc = json.loads(pfile(env).read_text())
    assert doc["provider"] == {"name": "google"} and "agents" in doc


def test_status_prints_recheck_and_probe_lines(capsys, env, fakes):
    run(capsys, "set", "provider", "name=openai")
    run(capsys, "set", "review", "model=large")
    rc, out, _ = run(capsys, "status")
    lines = out.splitlines()
    assert "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)" in lines
    assert any(l.startswith("PROBE NEEDED: review model ") and l.endswith("superlite-cli agent_roles probe review")
               for l in lines)
    assert not any(l.startswith("PROBE NEEDED: fix.") for l in lines)  # defaults need no probe
    assert fakes["findings"][0][3] == 30


def test_probe_passing_silences_needed(capsys, env, fakes):
    run(capsys, "set", "review", "model=sonnet")
    r = roles.resolve("review", env, "claude-code")
    mid = r.get("model_id") or r["model"]
    fakes["probe_status"][("openai", mid, r["agent"])] = {"result": "pass"}
    _rc, out, _ = run(capsys, "status")
    assert "PROBE NEEDED: review" not in out


def test_probe_prepare_and_check(capsys, env, fakes):
    rc, out, _ = run(capsys, "probe", "review")
    assert rc == 0
    assert out.splitlines() == ['Agent(model="x")',
                                "then: superlite-cli agent_roles probe review --check .superlite/probes/roles/review-1"]
    rc, out, _ = run(capsys, "probe", "review", "--check", "somewhere")
    assert rc == 1 and out.strip() == "probe review: fail (edit: probe.txt)"
    assert fakes["check"] == ["somewhere"]


def test_recheck_confirm(capsys, env, fakes):
    rc, out, _ = run(capsys, "recheck", "confirm", "openai")
    assert rc == 0 and fakes["confirm"] == ["openai"]
    rc, _o, err = run(capsys, "recheck", "confirm", "nope")
    assert rc == 2 and err.startswith("agent_roles: ")


def test_recheck_now_forces_due(capsys, env, fakes):
    rc, out, _ = run(capsys, "recheck", "--now")
    assert rc == 0 and out.startswith("RECHECK: openai no longer lists")
    assert fakes["findings"][0][3] == 0


def test_provider_errors_exit2(capsys, env, fakes):
    for argv in (("set", "provider", "name=bogus"), ("set", "provider", "recheck_days=x"),
                 ("set", "provider", "colour=red"), ("unset", "provider", "name"),
                 ("recheck", "later")):
        rc, out, err = run(capsys, *argv)
        assert rc == 2 and err.startswith("agent_roles: ") and out == "", argv
    assert not pfile(env).exists()


def test_set_model_validates_against_the_project_provider(capsys, env):
    """F-T5-1: a model of the provider this project resolves to is accepted, one of another provider refused."""
    assert run(capsys, "set", "provider", "name=openai")[0] == 0
    rc, _, err = run(capsys, "set", "review", "model=gpt-6.2-sol")
    assert rc == 0, err
    assert json.loads(pfile(env).read_text())["agents"]["review"]["model"] == "gpt-6.2-sol"
    assert run(capsys, "set", "review", "model=small")[0] == 0
    assert run(capsys, "unset", "review", "model")[0] == 0
    assert run(capsys, "set", "provider", "name=anthropic")[0] == 0
    rc, _, err = run(capsys, "set", "review", "model=gpt-6.2-sol")
    assert rc == 2 and "anthropic" in err


def test_set_model_follows_the_host_harness(capsys, env, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOST", "codex")
    rc, _, err = run(capsys, "set", "review", "model=gpt-6.2-sol")
    assert rc == 0, err
