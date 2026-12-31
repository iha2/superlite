import json
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import agent_roles  # noqa: E402
import roles  # noqa: E402


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    d = tmp_path / "proj"
    d.mkdir()
    monkeypatch.chdir(d)
    fake = types.ModuleType("agent_tools")
    fake.check = lambda slot, agent, cwd: None
    monkeypatch.setitem(sys.modules, "agent_tools", fake)
    return d


def run(capsys, *argv):
    rc = agent_roles.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def pfile(cwd):
    return cwd / ".superlite" / "agents.json"


def test_status_all_default(capsys, env):
    rc, out, _ = run(capsys)
    lines = out.splitlines()
    assert rc == 0 and len(lines) == len(roles.SLOTS) + 1
    assert lines[3] == "fix.tier1 agent=superlite:fixer-sonnet (default) model=sonnet (default) effort=medium (default)"
    g = roles.agent_specs.preferences_path()
    assert lines[-1] == f"files: global {g} (absent) · project .superlite/agents.json (absent)"
    assert not (env / ".superlite").exists()


def test_set_project_then_global(capsys, env):
    assert run(capsys, "set", "implement.mechanical", "model=sonnet", "--global")[0] == 0
    assert run(capsys, "resolve", "implement.mechanical")[1].split()[2] == "model=sonnet"
    assert run(capsys, "set", "implement.mechanical", "model=opus")[0] == 0
    rc, out, _ = run(capsys, "resolve", "implement.mechanical")
    assert "model=opus" in out
    assert "implement.mechanical" in run(capsys, "status")[1]
    assert "model=opus (project)" in run(capsys, "status")[1]


def test_set_invalid_writes_nothing(capsys, env):
    rc, out, err = run(capsys, "set", "fix.tier2", "model=gpt-5")
    assert rc == 2 and "haiku, sonnet, opus" in err and err.startswith("agent_roles: ")
    assert not (env / ".superlite").exists()
    rc, _, err = run(capsys, "set", "fix.tier2", "tools=Read")
    assert rc == 2 and "no tools setting" in err and not (env / ".superlite").exists()
    assert run(capsys, "set", "fix.tier2", "bogus")[0] == 2
    assert run(capsys, "set", "nope", "model=opus")[0] == 2


def test_set_alias_normalised(capsys, env):
    assert run(capsys, "set", "fixer-opus", "effort=max")[0] == 0
    assert json.loads(pfile(env).read_text()) == {"agents": {"fix.tier3": {"effort": "max"}}}


def test_instructions_takes_rest(capsys, env):
    assert run(capsys, "set", "review", "instructions=a=b c")[0] == 0
    assert json.loads(pfile(env).read_text())["agents"]["review"]["instructions"] == "a=b c"


def test_unset_field_and_slot(capsys, env):
    run(capsys, "set", "review", "model=opus", "effort=high")
    assert run(capsys, "unset", "review", "model")[0] == 0
    assert json.loads(pfile(env).read_text())["agents"] == {"review": {"effort": "high"}}
    assert run(capsys, "unset", "review", "effort")[0] == 0
    assert json.loads(pfile(env).read_text())["agents"] == {}
    run(capsys, "set", "review", "model=opus")
    assert run(capsys, "unset", "review")[0] == 0
    assert json.loads(pfile(env).read_text())["agents"] == {}
    assert run(capsys, "unset", "review", "bogus")[0] == 2


def test_resolve_json(capsys, env):
    rc, out, _ = run(capsys, "resolve", "fix.tier1", "--json")
    d = json.loads(out)
    assert rc == 0 and d["agent"] == "superlite:fixer-sonnet" and d["warnings"] == []
    rc, out, _ = run(capsys, "resolve", "fix.tier1")
    assert out == "fix.tier1 agent=superlite:fixer-sonnet model=sonnet effort=medium\n"


def test_resolve_prints_warn_and_instructions_lines(capsys, env):
    run(capsys, "set", "review", "model=opus", "instructions=be terse")
    rc, out, _ = run(capsys, "resolve", "review", "--harness", "gemini")
    lines = out.splitlines()
    assert rc == 0
    assert "instructions: .superlite/agent-roles/review.md" in lines
    assert any(x.startswith("warn: ") and "gemini" in x for x in lines)
    assert (env / ".superlite" / "agent-roles" / "review.md").read_text() == "be terse"


def test_check_reports_every_error(capsys, env):
    assert run(capsys, "check")[0] == 0
    pfile(env).parent.mkdir(exist_ok=True)
    pfile(env).write_text('{"agents": {"orchestrate": {"model": "opus"}, "review": {"agent": "main"}}}')
    rc, _, err = run(capsys, "check")
    assert rc == 2 and err.startswith("agent_roles: ")
    pfile(env).write_text("{")
    assert run(capsys, "check")[0] == 2


def test_set_writes_snapshot(capsys, env):
    run(capsys, "set", "review", "model=opus")
    doc = json.loads((env / ".superlite" / "agent-roles.resolved.json").read_text())
    assert doc["slots"]["review"]["model"] == "opus"
    rc, out, _ = run(capsys, "snapshot")
    assert rc == 0 and out.strip().endswith("agent-roles.resolved.json")


def test_global_keeps_other_preferences(capsys, env):
    g = roles.agent_specs.preferences_path()
    g.parent.mkdir(parents=True)
    g.write_text(json.dumps({"agent_specs": True, "open_in_harness": False}))
    assert run(capsys, "set", "review", "model=opus", "--global")[0] == 0
    d = json.loads(g.read_text())
    assert d["agent_specs"] is True and d["open_in_harness"] is False and d["agents"] == {"review": {"model": "opus"}}
    assert run(capsys, "unset", "review", "--global")[0] == 0
    assert json.loads(g.read_text()) == {"agent_specs": True, "open_in_harness": False}


def test_usage_error_exit_2(capsys, env):
    assert run(capsys, "frobnicate")[0] == 2
