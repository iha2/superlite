"""Regression tests for the PR #98 review fixes: BOM-safe global writes, plugin-scoped lookup, YAML comments
in tools, configured agents winning in the snapshot, repairing a bad saved value, and non-UTF-8 instructions."""
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import agent_roles  # noqa: E402
import agent_tools  # noqa: E402
import roles  # noqa: E402
import agent_specs  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv(roles.ENV, raising=False)
    monkeypatch.chdir(tmp_path)


def _agent(path: Path, name: str, tools: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    f = path / f"{name}.md"
    f.write_text(f"---\nname: {name}\ndescription: x\ntools: {tools}\n---\nbody\n", encoding="utf-8")
    return f


def test_global_set_keeps_other_prefs_in_bom_file(tmp_path):
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_bytes(b"\xef\xbb\xbf" + json.dumps({"agent_specs": True, "open_in_harness": False}).encode())
    assert agent_roles.main(["set", "review", "model=opus", "--global"]) == 0
    doc = json.loads(prefs.read_text(encoding="utf-8-sig"))
    assert doc["agent_specs"] is True and doc["open_in_harness"] is False
    assert doc["agents"] == {"review": {"model": "opus"}}


def test_plugin_name_never_resolves_project_agent(tmp_path):
    _agent(tmp_path / ".claude" / "agents", "strict", "Read, Edit, Write, Bash")
    found, _ = agent_tools.find_definition("myplug:strict", tmp_path)
    assert found is None


def test_plugin_name_never_resolves_other_plugin(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "otherplug" / "agents", "strict", "Read, Edit, Write, Bash")
    found, _ = agent_tools.find_definition("myplug:strict", tmp_path)
    assert found is None
    mine = _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "strict", "Read")
    assert agent_tools.find_definition("myplug:strict", tmp_path)[0] == mine


def test_unqualified_name_still_finds_project_agent(tmp_path):
    f = _agent(tmp_path / ".claude" / "agents", "strict", "Read")
    assert agent_tools.find_definition("strict", tmp_path)[0] == f


def test_inline_comment_is_not_a_tool(tmp_path):
    f = _agent(tmp_path / "a", "x", "Read, Edit, Write # Bash")
    assert agent_tools.parse_tools(f) == frozenset({"Read", "Edit", "Write"})
    with pytest.raises(roles.RolesError, match="Bash"):
        agent_tools.check("review", str(f), tmp_path)


def test_bracket_list_with_comment(tmp_path):
    f = _agent(tmp_path / "a", "x", "[Read, Edit, Write, Bash] # all four")
    assert agent_tools.parse_tools(f) == frozenset({"Read", "Edit", "Write", "Bash"})


def test_yaml_list_item_comment(tmp_path):
    d = tmp_path / "a"
    d.mkdir()
    f = d / "x.md"
    f.write_text("---\nname: x\ntools:\n  - Read  # reading\n  - Grep\n---\n", encoding="utf-8")
    assert agent_tools.parse_tools(f) == frozenset({"Read", "Grep"})


def test_hash_inside_quotes_is_kept(tmp_path):
    assert agent_tools._uncomment("'a # b', Read") == "'a # b', Read"


def test_configured_agent_beats_another_slots_default(tmp_path):
    d = tmp_path / ".superlite"
    d.mkdir()
    (d / "agents.json").write_text(json.dumps({"agents": {"fix.tier3": {"agent": "superlite:fixer-sonnet"}}}))
    assert roles.slot_for_type("superlite:fixer-sonnet", tmp_path) == "fix.tier3"
    assert roles.slot_for_type("fixer-sonnet", tmp_path) == "fix.tier3"
    assert roles.slot_for_type("superlite:fixer-opus", tmp_path) == "fix.tier3"


def test_bad_saved_value_can_be_unset(tmp_path):
    d = tmp_path / ".superlite"
    d.mkdir()
    (d / "agents.json").write_text(json.dumps({"agents": {"review": {"model": "gpt-5"}}}))
    assert agent_roles.main(["unset", "review", "model"]) == 0
    assert roles.resolve("review", tmp_path)["model"] == "sonnet"


def test_bad_saved_value_can_be_overwritten(tmp_path):
    d = tmp_path / ".superlite"
    d.mkdir()
    (d / "agents.json").write_text(json.dumps({"agents": {"review": {"model": "gpt-5"}}}))
    assert agent_roles.main(["set", "review", "model=opus"]) == 0
    assert roles.resolve("review", tmp_path)["model"] == "opus"


def test_set_other_slot_still_refuses_bad_saved_value(tmp_path, capsys):
    d = tmp_path / ".superlite"
    d.mkdir()
    (d / "agents.json").write_text(json.dumps({"agents": {"review": {"model": "gpt-5"}}}))
    assert agent_roles.main(["set", "research", "effort=high"]) == 2
    assert "review.model" in capsys.readouterr().err
    assert json.loads((d / "agents.json").read_text())["agents"] == {"review": {"model": "gpt-5"}}


def test_lone_surrogate_instructions_rejected(tmp_path):
    d = tmp_path / ".superlite"
    d.mkdir()
    (d / "agents.json").write_text('{"agents": {"review": {"instructions": "x\\ud800"}}}', encoding="utf-8")
    with pytest.raises(roles.RolesError, match="UTF-8"):
        roles.snapshot(tmp_path)
    assert not (d / "agent-roles.resolved.json").exists()
