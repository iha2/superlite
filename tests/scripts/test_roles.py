import json
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import roles  # noqa: E402

CALLS = []


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    CALLS.clear()
    fake = types.ModuleType("agent_tools")

    def check(slot, agent, cwd):
        CALLS.append((slot, agent))
    fake.check = check
    monkeypatch.setitem(sys.modules, "agent_tools", fake)
    return fake


@pytest.fixture
def cwd(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def project(cwd, agents):
    p = cwd / ".superlite" / "agents.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"agents": agents}), encoding="utf-8")


def glob(agents):
    p = roles.agent_specs.preferences_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"agents": agents}), encoding="utf-8")


def test_defaults_golden(cwd):
    got = roles.resolve_all(cwd)
    assert tuple(got) == roles.SLOTS
    for s, r in got.items():
        assert {k: r[k] for k in roles.FIELDS} == roles.DEFAULTS[s]
        assert r["warnings"] == []
        assert set(r["sources"].values()) == {"default"}
    assert roles.DEFAULTS["fix.tier3"] == {"agent": "superlite:fixer-opus", "model": "opus", "effort": "high", "instructions": ""}
    assert not (cwd / ".superlite").exists()


def test_resolve_example(cwd):
    r = roles.resolve("fix.tier1", cwd)
    assert r["agent"] == "superlite:fixer-sonnet" and r["sources"]["agent"] == "default"


def test_alias_project_effort(cwd):
    project(cwd, {"fixer-opus": {"effort": "max"}})
    r = roles.resolve("fix.tier3", cwd)
    assert r["effort"] == "max" and r["sources"]["effort"] == "project"


def test_field_layers_merge_per_field(cwd):
    glob({"fix.tier1": {"model": "opus"}})
    project(cwd, {"fix.tier1": {"effort": "high"}})
    r = roles.resolve("fix.tier1", cwd)
    assert (r["model"], r["sources"]["model"]) == ("opus", "global")
    assert (r["effort"], r["sources"]["effort"]) == ("high", "project")


def test_env_file_wins(cwd, tmp_path, monkeypatch):
    project(cwd, {"review": {"model": "haiku"}})
    f = tmp_path / "e.json"
    f.write_text(json.dumps({"agents": {"review": {"model": "opus"}}}))
    monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(f))
    r = roles.resolve("review", cwd)
    assert (r["model"], r["sources"]["model"]) == ("opus", "env")


def test_env_missing_file_errors(cwd, tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(tmp_path / "nope.json"))
    with pytest.raises(roles.RolesError, match="env .*nope.json"):
        roles.layers(cwd)


def test_corrupt_project_json_errors(cwd):
    (cwd / ".superlite").mkdir()
    (cwd / ".superlite" / "agents.json").write_text("{")
    with pytest.raises(roles.RolesError, match=r"^agent_roles: project \.superlite/agents\.json"):
        roles.resolve("review", cwd)


def test_bom_file_ok(cwd):
    (cwd / ".superlite").mkdir()
    (cwd / ".superlite" / "agents.json").write_bytes(b'\xef\xbb\xbf{"agents": {"review": {"model": "opus"}}}')
    assert roles.resolve("review", cwd)["model"] == "opus"


def test_unknown_slot_lists_slots(cwd):
    project(cwd, {"bogus": {"model": "opus"}})
    with pytest.raises(roles.RolesError) as e:
        roles.resolve("review", cwd)
    assert "bogus" in str(e.value) and "fix.tier3" in str(e.value)


def test_tools_key_rejected(cwd):
    project(cwd, {"review": {"tools": ["Read"]}})
    with pytest.raises(roles.RolesError, match="no tools setting"):
        roles.resolve("review", cwd)


def test_unknown_field_rejected(cwd):
    project(cwd, {"review": {"colour": "red"}})
    with pytest.raises(roles.RolesError, match="review.colour"):
        roles.resolve("review", cwd)


def test_bad_model_lists_allowed(cwd):
    project(cwd, {"review": {"model": "gpt-5"}})
    with pytest.raises(roles.RolesError) as e:
        roles.resolve("review", cwd)
    assert "haiku, sonnet, opus" in str(e.value) and "gpt-5" in str(e.value) and "review.model" in str(e.value)


def test_bad_effort_and_long_instructions(cwd):
    project(cwd, {"review": {"effort": "ultra"}})
    with pytest.raises(roles.RolesError, match="low, medium, high, xhigh, max"):
        roles.resolve("review", cwd)
    project(cwd, {"review": {"instructions": "x" * 2001}})
    with pytest.raises(roles.RolesError, match="2000"):
        roles.resolve("review", cwd)


def test_main_only_for_orchestrate(cwd):
    project(cwd, {"review": {"agent": "main"}})
    with pytest.raises(roles.RolesError, match="orchestrate only"):
        roles.resolve("review", cwd)


def test_main_with_model_errors(cwd):
    project(cwd, {"orchestrate": {"model": "opus"}})
    with pytest.raises(roles.RolesError, match="the main session uses your session model"):
        roles.resolve("orchestrate", cwd)


def test_orchestrate_subagent_defaults(cwd):
    project(cwd, {"orchestrator": {"agent": "superlite:orchestrator"}})
    r = roles.resolve("orchestrate", cwd)
    assert (r["model"], r["effort"]) == ("sonnet", "medium")
    assert CALLS == [("orchestrate", "superlite:orchestrator")]
    assert r["warnings"] == []


def test_orchestrate_nested_warning(cwd):
    project(cwd, {"orchestrate": {"agent": "superlite:orchestrator"}})
    w = roles.resolve("orchestrate", cwd, "gemini")["warnings"]
    assert any("falls back to the main session" in x for x in w)


def test_custom_agent_calls_tools_check(cwd, env):
    project(cwd, {"review": {"agent": "strict"}})
    roles.resolve("review", cwd)
    assert CALLS == [("review", "strict")]

    def boom(slot, agent, cwd):
        raise roles.RolesError("agent_roles: lacks tools")
    env.check = boom
    with pytest.raises(roles.RolesError, match="lacks tools"):
        roles.resolve("review", cwd)


def test_builtin_agent_skips_tools_check(cwd):
    project(cwd, {"review": {"agent": "superlite:package-reviewer", "model": "opus"}})
    roles.resolve("review", cwd)
    roles.resolve("fix.tier1", cwd)
    assert CALLS == []


def test_harness_warnings(cwd):
    project(cwd, {"review": {"model": "opus"}})
    w = roles.resolve("review", cwd, "gemini")["warnings"]
    assert len(w) == 1 and "gemini" in w[0] and "model" in w[0]
    project(cwd, {"review": {"effort": "max"}})
    w = roles.resolve("review", cwd, "codex")["warnings"]
    assert len(w) == 1 and "codex maps max to high" in w[0]
    assert roles.resolve("review", cwd, "claude-code")["warnings"] == []
    assert roles.resolve("fix.tier1", cwd, "gemini")["warnings"] == []


def test_normalise_slot():
    assert roles.normalise_slot("fixer-opus") == "fix.tier3"
    assert roles.normalise_slot("orchestrator") == "orchestrate"
    assert roles.normalise_slot("implementer-haiku") == "implement.mechanical"
    with pytest.raises(roles.RolesError):
        roles.normalise_slot("nope")


def test_slot_for_type(cwd):
    assert roles.slot_for_type("superlite:fixer-opus", cwd) == "fix.tier3"
    assert roles.slot_for_type("fixer-sonnet", cwd) == "fix.tier1"
    assert roles.slot_for_type("Explore", cwd) is None
    project(cwd, {"fix.tier3": {"agent": "myplug:big"}})
    assert roles.slot_for_type("myplug:big", cwd) == "fix.tier3"
    assert roles.slot_for_type("big", cwd) == "fix.tier3"
    assert roles.slot_for_type("superlite:fixer-opus", cwd) == "fix.tier3"


def test_dispatch_suffix(cwd):
    assert roles.dispatch_suffix("implement.standard", cwd) == ""
    project(cwd, {"implement.standard": {"model": "opus"}})
    assert roles.dispatch_suffix("implement.standard", cwd) == " model=opus effort=medium"
    project(cwd, {"implement.standard": {"model": "opus", "instructions": "be terse"}})
    assert roles.dispatch_suffix("implement.standard", cwd) == (
        " model=opus effort=medium instructions=.superlite/agent-roles/implement.standard.md")


def test_snapshot_shape(cwd):
    project(cwd, {"review": {"instructions": "héllo"}, "research": {"instructions": "r"}})
    out = roles.snapshot(cwd)
    assert out == cwd / ".superlite" / "agent-roles.resolved.json"
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert list(doc["slots"]) == list(roles.SLOTS)
    assert doc["types"]["superlite:fixer-opus"] == "fix.tier3" and doc["types"]["fixer-opus"] == "fix.tier3"
    d = cwd / ".superlite" / "agent-roles"
    assert (d / "review.md").read_text(encoding="utf-8") == "héllo"
    assert sorted(p.name for p in d.glob("*.md")) == ["research.md", "review.md"]
    project(cwd, {"review": {"instructions": "x"}})
    roles.snapshot(cwd)
    assert sorted(p.name for p in d.glob("*.md")) == ["review.md"]


def test_dispatch_suffix_never_emits_agent(cwd):
    project(cwd, {"implement.standard": {"agent": "my:coder"}})
    assert roles.dispatch_suffix("implement.standard", cwd) == " model=sonnet effort=medium"
    assert CALLS == []  # suffix skips the tools check


def test_corrupt_global_raises(cwd):
    p = roles.agent_specs.preferences_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{")
    with pytest.raises(roles.RolesError, match="^agent_roles: global"):
        roles.resolve("review", cwd)


def test_resolve_all_with_uses_given_layers_without_state(cwd):
    lays = roles.layers_replacing(cwd, "project", roles.validate_agents("t", {"review": {"effort": "high"}}))
    got = roles.resolve_all_with(lays, cwd)
    assert got["review"]["effort"] == "high" and got["review"]["sources"]["effort"] == "project"
    assert roles.resolve("review", cwd)["sources"]["effort"] == "default"  # disk untouched
    bad = roles.layers_replacing(cwd, "project", roles.validate_agents("t", {"orchestrate": {"model": "opus"}}))
    with pytest.raises(roles.RolesError):  # cross-slot rule only visible when resolving
        roles.resolve_all_with(bad, cwd)
    with pytest.raises(roles.RolesError):
        roles.validate_agents("t", {"review": {"model": "nope"}})


def test_layers_override_is_private_and_keyword_only(cwd):
    with pytest.raises(TypeError):
        roles.resolve("review", cwd, "claude-code", [])
    with pytest.raises(TypeError):
        roles.resolve("review", cwd, lays=[])
    r = roles.resolve("review", cwd, _lays=[("project", cwd, {"review": {"model": "opus"}})])
    assert r["model"] == "opus"
