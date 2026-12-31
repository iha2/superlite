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
    rc.confirm = lambda p, models=None, profile=None, base_url=None: calls["confirm"].append(p)
    rc.entry_for = lambda p, profile=None, base_url=None: {}
    monkeypatch.setitem(sys.modules, "recheck", rc)
    pr = types.ModuleType("probe")
    pr.prepare = lambda slot, r, cwd, *a: (calls["prepare"].append(slot) or
                                       {"folder": ".superlite/probes/roles/review-1", "nonce": "a1", "line": 'Agent(model="x")'})
    pr.check = lambda folder: (calls["check"].append(str(folder)) or {"result": "fail", "step": "edit: probe.txt"})
    pr.status = lambda p, m, a, *rest: calls["probe_status"].get((p, m, a))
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


def test_probe_read_only_slot_tells_the_coordinator_to_save_the_reply(capsys, env, fakes, monkeypatch):
    """P103: a read-only probe's instruction line says where to save the agent's reply before --check."""
    sys.modules["probe"].prepare = lambda slot, resolved, cwd, *a: {
        "folder": ".superlite/probes/roles/final_review-1", "nonce": "a1", "line": 'Agent(model="x")',
        "reply": ".superlite/probes/roles/final_review-1/reply.txt"}
    rc, out, _ = run(capsys, "probe", "final_review")
    assert rc == 0 and out.splitlines()[1] == (
        "then: save the agent's reply to .superlite/probes/roles/final_review-1/reply.txt, then: "
        "superlite-cli agent_roles probe final_review --check .superlite/probes/roles/final_review-1")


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


def test_set_provider_validates_before_writing(capsys, env):
    """F-Q-3: a provider change that would refuse a saved model writes nothing, and the error ends with the fix."""
    assert run(capsys, "set", "provider", "name=openai")[0] == 0
    assert run(capsys, "set", "review", "model=gpt-6.2-sol")[0] == 0
    before = pfile(env).read_text()
    rc, out, err = run(capsys, "set", "provider", "name=anthropic")
    assert rc == 2 and out == ""
    assert err.strip().endswith(": superlite-cli agent_roles set review model=<size> or unset review model")
    assert pfile(env).read_text() == before


def test_unset_provider_refused_while_a_slot_holds_an_exact_id(capsys, env):
    assert run(capsys, "set", "provider", "name=openai")[0] == 0
    assert run(capsys, "set", "review", "model=gpt-6.2-sol")[0] == 0
    assert run(capsys, "set", "fix.tier1", "model=gpt-6-luna")[0] == 0
    before = pfile(env).read_text()
    rc, out, err = run(capsys, "unset", "provider")
    assert rc == 2 and out == "" and "review" in err and "fix.tier1" in err
    assert "set review model=<size>" in err and pfile(env).read_text() == before
    assert run(capsys, "set", "review", "model=mid")[0] == 0
    assert run(capsys, "set", "fix.tier1", "model=small")[0] == 0
    assert run(capsys, "unset", "provider")[0] == 0
    assert "provider" not in json.loads(pfile(env).read_text())


def test_recheck_days_bound_and_positional_name(capsys, env):
    for bad in ("0", "366", "-1", "1.5"):
        rc, _, err = run(capsys, "set", "provider", "name=openai", f"recheck_days={bad}")
        assert rc == 2 and "1 to 365" in err and not pfile(env).exists(), bad
    rc, _, err = run(capsys, "set", "provider", "openai-compatible", "base_url=https://example.com/v1", "recheck_days=365")
    assert rc == 0, err
    assert json.loads(pfile(env).read_text())["provider"] == {
        "name": "openai-compatible", "base_url": "https://example.com/v1", "recheck_days": 365}
    assert run(capsys, "set", "provider", "bogus")[0] == 2


def test_model_refusal_from_the_harness_default_says_so(capsys, env):
    rc, _, err = run(capsys, "set", "review", "model=gpt-6.2-sol")
    assert rc == 2 and "provider anthropic is the harness default" in err
    assert err.strip().endswith(": superlite-cli agent_roles set review model=<size> or unset review model")


def test_resolve_and_status_show_the_concrete_model_id(capsys, env, monkeypatch):
    rc_stub = types.ModuleType("recheck")  # no network: nothing is due
    rc_stub.findings = lambda *a, **k: []
    rc_stub.entry_for = lambda *a, **k: {}
    monkeypatch.setitem(sys.modules, "recheck", rc_stub)
    rc, out, _ = run(capsys, "resolve", "review")
    assert out.splitlines()[0] == "review agent=superlite:package-reviewer model=sonnet effort=medium"
    assert run(capsys, "set", "provider", "name=openai")[0] == 0
    assert run(capsys, "set", "review", "model=mid")[0] == 0
    _rc, out, _ = run(capsys, "resolve", "review")
    assert "model=gpt-6.2-sol (mid)" in out.splitlines()[0]
    _rc, out, _ = run(capsys, "status")
    assert any(l.startswith("review ") and "model=gpt-6.2-sol (mid) (project)" in l for l in out.splitlines())


def test_status_hides_a_key_that_would_not_be_sent(capsys, env):
    assert run(capsys, "set", "provider", "name=openai-compatible", "base_url=http://localhost:11434/v1")[0] == 0
    _rc, out, _ = run(capsys, "status")
    line = next(l for l in out.splitlines() if l.startswith("provider: "))
    assert "api_key_env" not in line
    assert run(capsys, "set", "provider", "api_key_env=MY_LOCAL_KEY")[0] == 0  # both from the project file: no key
    _rc, out, _ = run(capsys, "status")
    line = next(l for l in out.splitlines() if l.startswith("provider: "))
    assert "api_key_env" not in line
    assert ("api_key_env ignored for localhost: set base_url and api_key_env in your global settings "
            "to send a key there") in out.splitlines()
    assert run(capsys, "set", "provider", "base_url=http://localhost:11434/v1", "api_key_env=MY_LOCAL_KEY", "--global")[0] == 0
    assert run(capsys, "unset", "provider")[0] == 0  # the project file no longer overrides the global one
    _rc, out, _ = run(capsys, "status")
    assert "api_key_env=MY_LOCAL_KEY (global)" in out and "api_key_env ignored" not in out
    assert run(capsys, "set", "provider", "base_url=https://openrouter.ai/api/v1")[0] == 0
    assert run(capsys, "unset", "provider")[0] == 0
    assert run(capsys, "unset", "provider", "--global")[0] == 0
    assert run(capsys, "set", "provider", "name=openai-compatible")[0] == 0
    _rc, out, _ = run(capsys, "status")
    assert "api_key_env=OPENROUTER_API_KEY (profile)" in out


def test_status_rechecks_only_configured_models(capsys, env, fakes, monkeypatch):
    real = roles.provider
    monkeypatch.setattr(roles, "provider", lambda cwd, harness="claude-code": dict(
        real(cwd, harness), name="anthropic"))
    run(capsys, "status")
    assert fakes["findings"][-1][1] == {}  # Claude with no settings: the default aliases are not rechecked
    run(capsys, "set", "review", "model=large")
    run(capsys, "status")
    assert list(fakes["findings"][-1][1]) == ["review"]
    monkeypatch.setattr(roles, "provider", real)
    run(capsys, "unset", "review")
    run(capsys, "status")
    assert fakes["findings"][-1][1]["fix.tier1"] == "gpt-6.2-sol"  # a non-Claude provider's default ids are rechecked


def test_default_open_models_need_a_probe(capsys, env):
    run(capsys, "set", "provider", "name=openai-compatible")
    _rc, out, _ = run(capsys, "status")
    needed = [l for l in out.splitlines() if l.startswith("PROBE NEEDED: ")]
    assert any(l.startswith("PROBE NEEDED: fix.tier1 model ") and "tool calling unverified" in l for l in needed)
    assert not any(l.startswith("PROBE NEEDED: orchestrate") for l in needed)


def test_resolve_prints_due_recheck_lines(capsys, env, fakes):
    run(capsys, "set", "review", "model=large")
    rc, out, _ = run(capsys, "resolve", "review")
    assert rc == 0 and out.splitlines()[-1].startswith("RECHECK: openai no longer lists")
    rc, out, _ = run(capsys, "resolve", "review", "--json")
    assert json.loads(out)["slot"] == "review"  # json stays parseable


def test_status_keeps_showing_a_recorded_recheck_failure_during_backoff(capsys, env, monkeypatch):
    import datetime
    rc = types.ModuleType("recheck")
    today = datetime.date.today().isoformat()
    rc.findings = lambda *a, **k: []  # backoff: no new fetch
    rc.entry_for = lambda p, profile=None, base_url=None: {"confirmed": "2020-01-01", "models": [], "error": "timed out",
                                                           "tried": today}
    rc._due = lambda entry, days: True
    monkeypatch.setitem(sys.modules, "recheck", rc)
    monkeypatch.setattr(roles, "provider", lambda cwd, harness="claude-code": {
        "name": "openai", "base_url": None, "api_key_env": "OPENAI_API_KEY", "recheck_days": 30,
        "sources": {"name": "project", "base_url": "profile", "api_key_env": "profile", "recheck_days": "default"}})
    run(capsys, "set", "provider", "name=openai")
    run(capsys, "set", "review", "model=large")
    _rc, out, _ = run(capsys, "status")
    assert "RECHECK: openai could not check models (timed out), last confirmed 2020-01-01" in out.splitlines()


def test_status_and_resolve_show_due_price_rechecks(capsys, env, monkeypatch):
    """F-A-2: a remembered price past its recheck interval shows up outside the lint, for the resolved ids only."""
    import prices
    rc_stub = types.ModuleType("recheck")  # no model-list network
    rc_stub.findings = lambda *a, **k: []
    rc_stub.entry_for = lambda *a, **k: {}
    monkeypatch.setitem(sys.modules, "recheck", rc_stub)
    assert run(capsys, "set", "provider", "name=openai")[0] == 0
    assert run(capsys, "set", "review", "model=large")[0] == 0
    prices.remember("gpt-6.3-astra", 1.0, 2.0, "user")
    prices.remember("gpt-unused", 1.0, 2.0, "user")
    path = Path(os.environ["SUPERLITE_HOME"]) / "model-prices.json"
    data = json.loads(path.read_text())
    for m in data:
        data[m]["date"] = "2020-01-01"
    path.write_text(json.dumps(data))
    _rc, out, _ = run(capsys, "status")
    got = [l for l in out.splitlines() if l.startswith("PRICE RECHECK: ")]
    assert got and all("model=gpt-6.3-astra " in l for l in got) and "gpt-unused" not in out
    _rc, out, _ = run(capsys, "resolve", "review")
    assert "PRICE RECHECK: model=gpt-6.3-astra old=1/2" in out
    prices.remember("gpt-6.3-astra", 1.0, 2.0, "user")  # fresh again: silent
    assert "PRICE RECHECK" not in run(capsys, "status")[1]


def test_global_agent_edit_is_checked_without_the_project_provider(capsys, env):
    """P111: a project provider override cannot mask a global model id the global provider refuses."""
    assert run(capsys, "set", "provider", "name=openai")[0] == 0  # project: openai accepts the id below
    rc, _, err = run(capsys, "set", "review", "model=gpt-6.2-sol", "--global")
    assert rc == 2 and "agent_roles: " in err
    assert not agent_roles.agent_specs.preferences_path().exists()


def test_global_provider_edit_is_checked_without_the_project_provider(capsys, env):
    """P111: unsetting or changing the global provider is refused when the global agents need it, project or not."""
    assert run(capsys, "set", "provider", "name=openai", "--global")[0] == 0
    assert run(capsys, "set", "review", "model=gpt-6.2-sol", "--global")[0] == 0
    assert run(capsys, "set", "provider", "name=openai")[0] == 0  # the project override would mask the check
    rc, _, err = run(capsys, "unset", "provider", "--global")
    assert rc == 2 and "unset provider refused" in err
    rc, _, err = run(capsys, "set", "provider", "name=anthropic", "--global")
    assert rc == 2 and "agent_roles: " in err
    assert json.loads(agent_roles.agent_specs.preferences_path().read_text())["provider"] == {"name": "openai"}
