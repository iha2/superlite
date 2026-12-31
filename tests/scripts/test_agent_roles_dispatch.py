"""Agent roles in routing, dispatch and wave0: slots, fresh-line suffix, errors, snapshot. roles is faked."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch  # noqa: E402
import roles  # noqa: E402
import state  # noqa: E402
import routing  # noqa: E402
import wave0  # noqa: E402
from test_dispatch_swarm import PLAN_PLAIN  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No global preferences, no env layer; cwd is the temp project."""
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    monkeypatch.delenv(roles.ENV, raising=False)
    monkeypatch.chdir(tmp_path)


def settings(tmp_path, agents):
    d = tmp_path / ".superlite"
    d.mkdir(exist_ok=True)
    (d / "agents.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")


def define(tmp_path, name, tools="Read, Edit, Write, Bash"):
    """A plugin agent `my:<name>`: a plugin-qualified type resolves only inside that plugin's agents/."""
    d = tmp_path / "claude-config" / "plugins" / "cache" / "my" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(f"---\nname: {name}\ndescription: x\ntools: {tools}\n---\nbody\n", encoding="utf-8")


@pytest.fixture
def cfg():
    return routing.load_cfg()


def fresh_line(tmp_path):
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    lines, _ = dispatch.plan_dispatch(str(p), {"agents": []}, [], [], 10)
    return p, lines


def run_main(tmp_path):
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    pool = tmp_path / "pool.json"
    pool.write_text('{"agents": []}', encoding="utf-8")
    return dispatch.main(["--plan", str(p), "--pool", str(pool), "--ledger", str(tmp_path / "l.jsonl")])


def test_tier_slot():
    assert routing.tier_slot("haiku") == "implement.mechanical"
    assert routing.tier_slot("sonnet") == "implement.standard"
    assert routing.tier_slot("opus") == "implement.standard"


def test_no_settings_dispatch_unchanged(tmp_path):
    _, lines = fresh_line(tmp_path)
    assert lines and lines[0][1].endswith("agent=superlite:implementer"), lines
    assert "model=" not in lines[0][1] and "effort=" not in lines[0][1]
    assert routing.tier_suffix("haiku") == ""


def test_custom_implementer_in_fresh_line(tmp_path):
    define(tmp_path, "coder")
    settings(tmp_path, {"implement.standard": {"agent": "my:coder"}})
    _, lines = fresh_line(tmp_path)
    assert lines[0][1].endswith("agent=my:coder model=sonnet effort=medium"), lines
    assert lines[0][1].count("agent=") == 1


def test_suffix_after_agent_never_doubles_agent(tmp_path):
    settings(tmp_path, {"implement.standard": {"model": "opus", "instructions": "be terse"}})
    _, lines = fresh_line(tmp_path)
    assert lines[0][1].endswith(
        "agent=superlite:implementer model=opus effort=medium instructions=.superlite/agent-roles/implement.standard.md")
    assert lines[0][1].count("agent=") == 1


def test_tier_agent_custom_and_default(tmp_path, cfg):
    assert routing.tier_agent(cfg, "sonnet") == "superlite:implementer"
    define(tmp_path, "mech")
    settings(tmp_path, {"implement.mechanical": {"agent": "my:mech"}})
    assert routing.tier_agent(cfg, "haiku") == "my:mech"
    assert routing.tier_agent(cfg, "sonnet") == "superlite:implementer"  # other slot untouched


def test_model_only_setting_keeps_routing_agent(tmp_path, cfg):
    settings(tmp_path, {"implement.standard": {"model": "opus"}})
    assert routing.tier_agent(cfg, "sonnet") == "superlite:implementer"
    assert routing.tier_suffix("sonnet") == " model=opus effort=medium"


def test_wave0_uses_mechanical_slot(tmp_path):
    define(tmp_path, "mech")
    settings(tmp_path, {"implement.mechanical": {"agent": "my:mech", "model": "haiku", "effort": "low"}})
    line = wave0.agent_line(tmp_path / "b.md", "T0")
    assert line.startswith('Agent(subagent_type="my:mech", model="haiku", effort="low", description="T0 Wave 0 skeleton"')
    assert 'prompt="Build T0. SUPERLITE=' in line


def test_wave0_no_settings_has_no_model(tmp_path):
    line = wave0.agent_line(tmp_path / "b.md", "T0")
    assert line.startswith('Agent(subagent_type="superlite:implementer-haiku", description="T0 Wave 0 skeleton"')
    assert "model=" not in line.split("prompt=")[0]


def test_wave0_dispatch_line_has_suffix(tmp_path, monkeypatch):
    settings(tmp_path, {"implement.mechanical": {"effort": "low"}})
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    monkeypatch.setattr(wave0, "synth_info", lambda plan: True)
    lines, _ = dispatch.run(str(p), str(tmp_path / "nope.json"), str(tmp_path / "l.jsonl"))
    t0 = [line for tid, line in lines if tid == "T0"]
    assert t0 and t0[0].startswith("wave0 tier=haiku agent=superlite:implementer-haiku model=haiku effort=low"), t0


def test_non_claude_harness_without_settings_names_the_profile_model(tmp_path, monkeypatch):
    """F-A-2: under codex with no settings the fresh lines and wave0 carry the provider's own model ids."""
    monkeypatch.setenv("SUPERLITE_HOST", "codex")
    _, lines = fresh_line(tmp_path)
    assert lines[0][1].endswith("agent=superlite:implementer model=gpt-6.2-sol effort=medium"), lines
    assert routing.tier_suffix("haiku").startswith(" model=gpt-6-luna")
    line = wave0.agent_line(tmp_path / "b.md", "T0")
    assert line.startswith('Agent(subagent_type="superlite:implementer-haiku", model="gpt-6-luna", effort="high",'), line
    monkeypatch.setenv("SUPERLITE_HOST", "claude-code")  # Claude with no settings stays as it was
    _, lines = fresh_line(tmp_path)
    assert lines[0][1].endswith("agent=superlite:implementer") and routing.tier_suffix("haiku") == ""


def test_invalid_settings_dispatch_exit2(tmp_path, capsys):
    settings(tmp_path, {"fix.tier1": {"model": "gpt"}})
    assert run_main(tmp_path) == 2
    err = capsys.readouterr().err
    assert err.startswith("agent_roles: ") and "gpt" in err


def test_invalid_settings_wave0_exit2(tmp_path, capsys):
    settings(tmp_path, {"fix.tier1": {"model": "gpt"}})
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    rc = wave0.main(["--plan", str(p), "--out", str(tmp_path / "w0")])
    assert rc == 2
    assert capsys.readouterr().err.startswith("agent_roles: ")


def test_custom_agent_without_definition_exit2(tmp_path, capsys):
    settings(tmp_path, {"implement.standard": {"agent": "my:ghost"}})
    assert run_main(tmp_path) == 2
    assert "agent_roles:" in capsys.readouterr().err


def test_custom_agent_missing_tools_exit2(tmp_path, capsys):
    define(tmp_path, "weak", tools="Read")
    settings(tmp_path, {"implement.standard": {"agent": "my:weak"}})
    assert run_main(tmp_path) == 2
    assert "agent_roles:" in capsys.readouterr().err


def test_dispatch_writes_snapshot(tmp_path, capsys):
    assert run_main(tmp_path) == 0, capsys.readouterr().err
    snap = state.path(tmp_path, "agent-roles.resolved.json")
    assert snap.is_file()
    data = json.loads(snap.read_text(encoding="utf-8"))
    assert set(data["slots"]) == set(roles.SLOTS)
    assert data["slots"]["implement.standard"]["agent"] == "superlite:implementer"


def idle_pool(**extra):
    return {"agents": [{"id": "old", "tasks": ["T0"], "context_k": 5, "idle_min": 1, "busy": False, "tier": "sonnet", **extra}]}


def test_idle_session_of_old_configuration_is_not_reused(tmp_path):
    """After implement.standard changes, an idle session launched before it starts fresh with the new configuration."""
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    plain, _ = dispatch.plan_dispatch(str(p), idle_pool(), [], [], 10)
    assert "old" in plain[0][1] and "fresh" not in plain[0][1], plain  # no settings: an entry without `launch` is reused
    define(tmp_path, "coder")
    settings(tmp_path, {"implement.standard": {"agent": "my:coder", "model": "opus"}})
    for pool in (idle_pool(), idle_pool(launch="agent=superlite:implementer")):  # older pool entry; recorded old launch
        lines, _ = dispatch.plan_dispatch(str(p), pool, [], [], 10)
        assert lines[0][1] == "fresh tier=sonnet agent=my:coder model=opus effort=medium", lines
    now = routing.tier_launch(routing.load_cfg(), "sonnet")[0]
    lines, _ = dispatch.plan_dispatch(str(p), idle_pool(launch=now), [], [], 10)  # launched as the slot resolves now
    assert "old" in lines[0][1] and "fresh" not in lines[0][1], lines


def test_provider_setting_stops_reuse_of_session_without_launch(tmp_path):
    p = tmp_path / "plan.md"
    p.write_text(PLAN_PLAIN, encoding="utf-8")
    lines, _ = dispatch.plan_dispatch(str(p), idle_pool(), [], [], 10)
    assert "old" in lines[0][1] and "fresh" not in lines[0][1], lines  # no settings: reused
    d = tmp_path / ".superlite"
    d.mkdir(exist_ok=True)
    (d / "agents.json").write_text(json.dumps({"provider": {"name": "openai"}}), encoding="utf-8")
    lines, _ = dispatch.plan_dispatch(str(p), idle_pool(), [], [], 10)
    assert lines[0][1].startswith("fresh"), lines
