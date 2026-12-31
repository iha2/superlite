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


def _project(tmp_path, agents):
    d = tmp_path / ".superlite"
    d.mkdir(exist_ok=True)
    (d / "agents.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")


def test_shared_agent_name_is_ambiguous_not_inferred(tmp_path):
    import learn_signals
    _project(tmp_path, {"fix.tier3": {"agent": "superlite:fixer-sonnet"}})  # tier3 asks opus, tier1 sonnet
    roles.snapshot(tmp_path)  # learn signals judge a run by its own snapshot
    tiers = learn_signals.agent_tiers(SCRIPTS.parents[2] / "agents")
    assert tiers["fixer-sonnet"] == ""
    assert learn_signals.requested_family("superlite:fixer-sonnet", tiers) == ""
    launches = [{"ev": "launch", "type": "superlite:fixer-sonnet", "model": m} for m in ("claude-opus-5-5", "claude-sonnet-5-5")]
    assert learn_signals.model_mismatches(launches, tiers) == []


def test_unshared_configured_model_still_overlays(tmp_path):
    import learn_signals
    _project(tmp_path, {"fix.tier1": {"model": "opus"}})
    roles.snapshot(tmp_path)
    assert learn_signals.agent_tiers(SCRIPTS.parents[2] / "agents")["fixer-sonnet"] == "opus"


def test_wave0_carries_role_instructions(tmp_path):
    import wave0
    _project(tmp_path, {"implement.mechanical": {"instructions": "Use tabs."}})
    line = wave0.agent_line(tmp_path / "b.md", "T0")
    assert "Role instructions (implement.mechanical): Use tabs." in line
    assert "model=" not in line  # instructions alone do not pass model or effort


def test_wave0_line_unchanged_without_settings(tmp_path):
    import wave0
    line = wave0.agent_line(tmp_path / "b.md", "T0")
    assert line.startswith('Agent(subagent_type="superlite:implementer-haiku", description="T0 Wave 0 skeleton"')
    assert "Role instructions" not in line and "model=" not in line


def test_full_default_agent_name_is_a_slot_alias():
    assert roles.normalise_slot("superlite:fixer-opus") == "fix.tier3"
    assert roles.normalise_slot("fixer-opus") == "fix.tier3"


def test_tools_guard_error_names_the_origin(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "rev", "Read, Grep")
    _project(tmp_path, {"review": {"agent": "myplug:rev"}})
    with pytest.raises(roles.RolesError, match=r"review\.agent set in the project config"):
        roles.resolve("review", tmp_path)


def test_orchestrate_main_error_names_the_origin(tmp_path):
    _project(tmp_path, {"orchestrate": {"model": "opus"}})
    with pytest.raises(roles.RolesError, match=r"project config orchestrate\.model"):
        roles.resolve("orchestrate", tmp_path)


def test_shared_fixer_ranks_by_highest_slot(tmp_path):
    _project(tmp_path, {"fix.tier1": {"agent": "superlite:fixer-opus"}})
    assert roles.slot_for_type("superlite:fixer-opus", tmp_path) == "fix.tier3"


def test_unknown_harness_rejected(capsys):
    assert agent_roles.main(["status", "--harness", "gemnii"]) == 2
    assert "unknown harness" in capsys.readouterr().err


def test_kind_miss_names_the_configured_fixer(tmp_path, capsys):
    import routing
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "fix", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier1": {"agent": "myplug:fix"}})
    plan = tmp_path / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# p\n", encoding="utf-8")
    assert routing.miss(["--task", "T3", "--plan", str(plan)]) == 0
    assert "kind-miss -> myplug:fix note=" in capsys.readouterr().out


def test_kind_miss_shortens_any_built_in_default_agent_name(tmp_path, capsys):
    """F5: fix.tier1 set to another built-in superlite agent prints its short name; a plugin's name is kept whole."""
    import routing
    _project(tmp_path, {"fix.tier1": {"agent": "superlite:fixer-opus"}})
    plan = tmp_path / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# p\n", encoding="utf-8")
    assert routing.miss(["--task", "T3", "--plan", str(plan)]) == 0
    assert "kind-miss -> fixer-opus note=" in capsys.readouterr().out


def test_custom_implementer_pool_agent_gets_its_tier(tmp_path):
    import routing
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "mech", "Read, Edit, Write, Bash")
    _project(tmp_path, {"implement.mechanical": {"agent": "myplug:mech"}})
    assert routing.agent_tier({"agent": "myplug:mech"}, routing.load_cfg()) == "haiku"


def test_cost_family_of_custom_type_uses_slot_model(tmp_path):
    import metrics
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "deep", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "myplug:deep"}})
    roles.snapshot(tmp_path)  # metrics prices a run with the roles it ran with: its snapshot
    assert metrics.type_family("myplug:deep") == "opus"
    assert metrics.type_family("superlite:implementer-haiku") == "haiku"


def test_custom_orchestrator_without_skill_refused(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "orch", "Agent, SendMessage, Read, Write, Edit, Bash")
    _project(tmp_path, {"orchestrate": {"agent": "myplug:orch"}})
    with pytest.raises(roles.RolesError, match="Skill"):
        roles.resolve("orchestrate", tmp_path)


def test_agent_shared_across_roles_rejected(tmp_path, capsys):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "coder", "Read, Edit, Write, Bash")
    _project(tmp_path, {"implement.standard": {"agent": "my:coder"}, "review": {"agent": "my:coder"}})
    with pytest.raises(roles.RolesError, match=r"fills both implement\.standard and review"):
        roles.resolve_all(tmp_path)
    with pytest.raises(roles.RolesError):
        roles.snapshot(tmp_path)
    assert agent_roles.main(["check"]) == 2


def test_fixer_default_shared_with_review_rejected(tmp_path):
    _project(tmp_path, {"review": {"agent": "superlite:fixer-sonnet"}})
    with pytest.raises(roles.RolesError, match=r"fix\.tier1 and review"):
        roles.resolve_all(tmp_path)


def test_set_refuses_cross_role_share(tmp_path, capsys):
    assert agent_roles.main(["set", "review", "agent=superlite:fixer-sonnet"]) == 2
    assert "one agent may serve several tiers of one role" in capsys.readouterr().err
    assert not (tmp_path / ".superlite" / "agents.json").exists()


def test_shared_within_one_role_allowed(tmp_path):
    _project(tmp_path, {"fix.tier1": {"agent": "superlite:fixer-opus"}})
    slots = roles.resolve_all(tmp_path)
    assert slots["fix.tier1"]["agent"] == slots["fix.tier3"]["agent"] == "superlite:fixer-opus"
    types = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))["types"]
    assert types["superlite:fixer-opus"] == "fix.tier3"


def test_invalid_settings_remove_stale_snapshot(tmp_path):
    snap = roles.snapshot(tmp_path)
    assert snap.is_file()
    _project(tmp_path, {"review": {"model": "gpt-5"}})
    with pytest.raises(roles.RolesError):
        roles.snapshot(tmp_path)
    assert not snap.exists()


def test_dispatch_assign_refuses_invalid_settings(tmp_path, capsys):
    import dispatch
    _project(tmp_path, {"review": {"model": "gpt-5"}})
    assert dispatch.assign_main(["--task", "T1", "--plan", str(tmp_path / "p.md")]) == 2
    assert "agent_roles:" in capsys.readouterr().err


def test_superlite_host_is_case_insensitive(monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOST", "Cursor")
    assert agent_roles.main(["status"]) == 0


def test_wave0_invalid_settings_write_nothing(tmp_path, capsys):
    import wave0
    plan = tmp_path / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# p\n\n**Tech stack:** Python\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    _project(tmp_path, {"review": {"model": "gpt-5"}})
    with pytest.raises(roles.RolesError):
        wave0.write_brief(str(plan))
    assert not (tmp_path / ".gitignore").exists()
    assert not list(tmp_path.rglob("wave0.md"))


def test_custom_fixer_segments_count_as_fixes(tmp_path):
    import metrics
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "deep", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "myplug:deep"}})
    roles.snapshot(tmp_path)
    assert metrics.is_fixer_type("myplug:deep") is True
    assert metrics.is_fixer_type("myplug:other") is False


def test_resolve_refreshes_snapshot_without_instructions(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "fx", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "my:fx"}})
    assert agent_roles.main(["resolve", "fix.tier3"]) == 0
    _project(tmp_path, {"fix.tier1": {"agent": "my:fx"}})
    assert agent_roles.main(["resolve", "fix.tier1"]) == 0
    types = json.loads((tmp_path / ".superlite" / "agent-roles.resolved.json").read_text(encoding="utf-8"))["types"]
    assert types["my:fx"] == "fix.tier1"


def test_global_set_checks_agent_even_when_project_overrides(tmp_path, capsys):
    _project(tmp_path, {"review": {"agent": "superlite:package-reviewer"}})
    assert agent_roles.main(["set", "review", "agent=my:missing", "--global"]) == 2
    assert "cannot check the tools" in capsys.readouterr().err
    assert not agent_specs.preferences_path().exists()


def test_empty_instructions_override_inherited(tmp_path):
    assert agent_roles.main(["set", "review", "instructions=Be strict.", "--global"]) == 0
    assert roles.resolve("review", tmp_path)["instructions"] == "Be strict."
    assert agent_roles.main(["set", "review", "instructions="]) == 0
    r = roles.resolve("review", tmp_path)
    assert r["instructions"] == "" and r["sources"]["instructions"] == "project"


def test_cursor_job_follows_configured_model(tmp_path):
    import host_models
    resolved = {"agent_to_job": {"superlite:fixer-opus": "judge"}, "tier_to_job": {},
                "jobs": {"mechanical": "m", "build": "b", "build-hard": "bh", "judge": "j"}}
    assert host_models.job_for(resolved, agent="superlite:fixer-opus") == "judge"
    _project(tmp_path, {"fix.tier3": {"model": "haiku"}})
    assert host_models.job_for(resolved, agent="superlite:fixer-opus") == "mechanical"
    _project(tmp_path, {"fix.tier3": {"model": "sonnet"}})
    assert host_models.job_for(resolved, agent="superlite:fixer-opus") == "build-hard"


def test_path_agent_requested_family_uses_short_name(tmp_path):
    import learn_signals
    f = _agent(tmp_path / "custom", "fixer-opus", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "custom/fixer-opus.md", "model": "haiku"}})
    roles.snapshot(tmp_path)
    tiers = learn_signals.agent_tiers(tmp_path / "none")
    assert learn_signals.requested_family("custom/fixer-opus.md", tiers) == "haiku"


def test_alias_keys_of_one_slot_merge_on_raw_read(tmp_path):
    _project(tmp_path, {"fixer-opus": {"model": "haiku"}, "fix.tier3": {"effort": "max"}})
    _p, _doc, raw = roles.read_raw("project", tmp_path)
    assert raw["fix.tier3"] == {"model": "haiku", "effort": "max"}
    assert agent_roles.main(["set", "review", "effort=high"]) == 0
    r = roles.resolve("fix.tier3", tmp_path)
    assert (r["model"], r["effort"]) == ("haiku", "max")


def _git(cwd, *args):
    import subprocess
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_project_file_is_read_from_the_main_checkout(tmp_path):
    hub = tmp_path / "hub"
    hub.mkdir()
    _git(hub, "init", "-q")
    _git(hub, "-c", "user.email=a@b", "-c", "user.name=x", "commit", "-q", "--allow-empty", "-m", "init")
    _git(hub, "worktree", "add", "-q", str(tmp_path / "wt"))
    _project(hub, {"review": {"model": "opus"}})
    assert roles.project_path(tmp_path / "wt").resolve() == (hub / ".superlite" / "agents.json").resolve()
    assert roles.resolve("review", tmp_path / "wt")["model"] == "opus"


def test_project_file_is_stationary():
    import session_registry
    assert "agents.json" in session_registry.STATIONARY


def test_default_short_name_as_agent_value_finds_superlite_file(tmp_path):
    found, _ = agent_tools.find_definition("fixer-opus", tmp_path)
    assert found == agent_tools.REPO_AGENTS / "fixer-opus.md"
    _project(tmp_path, {"fix.tier1": {"agent": "fixer-opus"}})
    assert roles.resolve("fix.tier1", tmp_path)["agent"] == "fixer-opus"


def test_path_agent_warns_on_claude_code(tmp_path):
    f = _agent(tmp_path / "custom", "rev", "Read, Edit, Write, Bash")
    _project(tmp_path, {"review": {"agent": "custom/rev.md"}})
    w = roles.resolve("review", tmp_path, "claude-code")["warnings"]
    assert any("launches agent types only" in x for x in w)
    assert not any("launches agent types only" in x for x in roles.resolve("review", tmp_path, "codex")["warnings"])


def test_dispatch_invalid_settings_remove_stale_snapshot(tmp_path):
    import dispatch
    snap = roles.snapshot(tmp_path)
    _project(tmp_path, {"review": {"model": "gpt-5"}})
    plan = tmp_path / "p.md"
    plan.write_text("# p\n", encoding="utf-8")
    assert dispatch.main(["--plan", str(plan), "--pool", str(tmp_path / "pool.json")]) == 2
    assert not snap.exists()


def test_metrics_use_the_measured_runs_snapshot_not_current_settings(tmp_path, monkeypatch):
    import metrics
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents", "deep", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "myplug:deep"}})
    run = tmp_path / ".superlite" / "runs" / "r1"
    run.mkdir(parents=True)
    (run / "agent-roles.resolved.json").write_text(json.dumps(
        json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))), encoding="utf-8")
    _project(tmp_path, {"fix.tier3": {"agent": "myplug:deep", "model": "haiku"}})  # settings changed later
    roles.snapshot(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert metrics.type_family("myplug:deep", run) == "opus"
    assert metrics.is_fixer_type("myplug:deep", run) is True
    assert metrics.type_family("myplug:deep", tmp_path / "none") is None


def test_non_ascii_agent_rejected(tmp_path):
    _project(tmp_path, {"review": {"agent": "custom/révision.md"}})
    with pytest.raises(roles.RolesError, match="printable ASCII"):
        roles.resolve("review", tmp_path)


def test_exact_type_beats_generated_short_alias(tmp_path):
    _agent(tmp_path / ".claude" / "agents", "coder", "Read, Edit, Write, Bash")
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "coder", "Read, Edit, Write, Bash")
    _project(tmp_path, {"implement.standard": {"agent": "coder"}, "review": {"agent": "my:coder"}})
    types = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))["types"]
    assert types["coder"] == "implement.standard" and types["my:coder"] == "review"


def test_builtin_short_name_counts_as_full_type_when_shared(tmp_path):
    _project(tmp_path, {"review": {"agent": "fixer-sonnet"}})
    with pytest.raises(roles.RolesError, match=r"fix\.tier1 and review"):
        roles.resolve_all(tmp_path)


def test_learn_overlay_ignores_settings_changed_after_the_run(tmp_path):
    import learn_signals
    _project(tmp_path, {"fix.tier1": {"model": "opus"}})
    roles.snapshot(tmp_path)
    run = tmp_path / ".superlite"
    _project(tmp_path, {"fix.tier1": {"model": "haiku"}})  # changed later, snapshot not refreshed
    assert learn_signals.agent_tiers(SCRIPTS.parents[2] / "agents", run)["fixer-sonnet"] == "opus"


def test_project_agent_named_like_a_builtin_is_the_users(tmp_path):
    own = _agent(tmp_path / ".claude" / "agents", "implementer", "Read, Edit, Write, Bash")
    assert agent_tools.find_definition("implementer", tmp_path)[0] == own
    _project(tmp_path, {"review": {"agent": "implementer"}})
    slots = roles.resolve_all(tmp_path)  # the user's own agent, not superlite:implementer: no cross-role share
    assert slots["review"]["agent"] == "implementer"


def test_snapshot_types_for_project_agent_named_like_a_builtin(tmp_path):
    _agent(tmp_path / ".claude" / "agents", "implementer", "Read, Edit, Write, Bash")
    _project(tmp_path, {"review": {"agent": "implementer"}})
    types = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))["types"]
    assert types["implementer"] == "review"
    assert types["superlite:implementer"] == "implement.standard"


def test_cursor_job_for_project_agent_named_like_a_builtin(tmp_path):
    import host_models
    _agent(tmp_path / ".claude" / "agents", "final-reviewer", "Read, Edit, Write, Bash")
    _project(tmp_path, {"review": {"agent": "final-reviewer"}})
    resolved = {"agent_to_job": {"superlite:package-reviewer": "build", "final-reviewer": "judge",
                                 "superlite:final-reviewer": "judge"}, "tier_to_job": {}, "jobs": {}}
    assert host_models.job_for(resolved, agent="final-reviewer") == "build"
    assert host_models.job_for(resolved, agent="superlite:final-reviewer") == "judge"


def test_resolve_with_invalid_settings_removes_stale_snapshot(tmp_path):
    snap = roles.snapshot(tmp_path)
    _project(tmp_path, {"review": {"model": "gpt-5"}})
    assert agent_roles.main(["resolve", "research"]) == 2
    assert not snap.exists()


@pytest.mark.parametrize("extra", ["memory: project", "memory: user", "mcpServers: {x: {}}"])
def test_final_reviewer_with_write_capable_keys_refused(tmp_path, extra):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "ro.md").write_text(f"---\nname: ro\ndescription: x\ntools: Read, Grep, Glob\n{extra}\n---\n", encoding="utf-8")
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_final_reviewer_memory_none_allowed(tmp_path):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "ro.md").write_text("---\nname: ro\ndescription: x\ntools: Read, Grep, Glob\nmemory: none\n---\n", encoding="utf-8")
    agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_builtin_short_name_keeps_builtin_slot_against_plugin_alias(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "fixer-sonnet", "Read, Edit, Write, Bash")
    _project(tmp_path, {"review": {"agent": "my:fixer-sonnet"}})
    types = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))["types"]
    assert types["my:fixer-sonnet"] == "review"
    assert types["fixer-sonnet"] == "fix.tier1"  # launching `fixer-sonnet` runs superlite's tier-1 fixer


def test_unused_builtin_short_name_keeps_its_default_slot(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "other" / "agents", "x", "Read, Edit, Write, Bash")
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "fixer-sonnet", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier1": {"agent": "other:x"}, "review": {"agent": "my:fixer-sonnet"}})
    types = json.loads(roles.snapshot(tmp_path).read_text(encoding="utf-8"))["types"]
    assert types["fixer-sonnet"] == "fix.tier1" and types["superlite:fixer-sonnet"] == "fix.tier1"
    assert types["my:fixer-sonnet"] == "review"


def test_hook_types_key_not_confused_by_a_types_value(tmp_path):
    """The hook finds the top-level types object, not an instructions value "types"."""
    import subprocess, shutil, os
    proj = tmp_path / "p"
    (proj / ".superlite").mkdir(parents=True)
    (proj / ".superlite" / "pool.json").write_text("{}")
    (proj / ".superlite" / "dispatch.json").write_text(json.dumps({"batches": [["T1", "T2"]]}))
    snap = {"slots": {"orchestrate": {"instructions": "types", "sources": {"model": "default"}}},
            "types": {"model": "implement.standard"}}
    (proj / ".superlite" / "agent-roles.resolved.json").write_text(json.dumps(snap, indent=1))
    raw = json.dumps({"tool_name": "Agent", "tool_input": {"subagent_type": "model", "prompt": "Build T1 now"}})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    hook = SCRIPTS.parents[2] / "hooks" / "pre-tool"
    r = subprocess.run([shutil.which("bash"), str(hook)], input=raw, capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "Printed batches" in r.stderr  # classified as an implementer: batch-guarded


def test_swarm_uses_printed_model_and_groups_by_job():
    import host_models
    resolved = {"host": "cursor", "tier_to_job": {"sonnet": "build", "haiku": "mechanical"},
                "agent_to_job": {"superlite:implementer": "build"},
                "jobs": {"mechanical": "m", "build": "b", "build-hard": "bh", "judge": "j"}}
    lines = ["T1 agent=a1 tier=sonnet", "T2 fresh tier=sonnet agent=my:coder model=opus effort=medium",
             "T3 fresh tier=haiku agent=my:coder model=haiku effort=high"]
    out = host_models.swarm_lines(lines, resolved)
    assert "  tier=sonnet job=build slug=b mode=task agents=1" in out
    assert "  tier=sonnet job=judge slug=j mode=task agents=1" in out
    assert "  tier=haiku job=mechanical slug=m mode=task agents=1" in out


def test_global_set_valid_on_its_own_not_only_with_this_projects_overrides(tmp_path, capsys):
    _project(tmp_path, {"orchestrate": {"agent": "superlite:orchestrator"}})
    assert agent_roles.main(["set", "orchestrate", "model=opus", "--global"]) == 2
    assert "with agent main" in capsys.readouterr().err
    assert not agent_specs.preferences_path().exists()


def test_snapshot_command_uses_and_checks_harness(tmp_path, capsys):
    _project(tmp_path, {"review": {"model": "opus"}})
    assert agent_roles.main(["snapshot", "--harness", "gemnii"]) == 2
    assert agent_roles.main(["snapshot", "--harness", "gemini"]) == 0
    snap = json.loads((tmp_path / ".superlite" / "agent-roles.resolved.json").read_text(encoding="utf-8"))
    assert any("ignored on gemini" in w for w in snap["slots"]["review"]["warnings"])


def test_project_agents_found_from_a_subdirectory(tmp_path):
    _git(tmp_path, "init", "-q")
    f = _agent(tmp_path / ".claude" / "agents", "coder", "Read, Edit, Write, Bash")
    sub = tmp_path / "src" / "deep"
    sub.mkdir(parents=True)
    assert agent_tools.find_definition("coder", sub)[0].resolve() == f.resolve()


def test_unreadable_definition_is_an_agent_roles_error(tmp_path, monkeypatch):
    f = _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "x", "Read, Edit, Write, Bash")
    real = Path.read_text

    def deny(self, *a, **k):
        if self == f:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", deny)
    with pytest.raises(roles.RolesError, match="cannot read the agent definition"):
        agent_tools.check("review", "my:x", tmp_path)


def test_agent_with_spaces_rejected(tmp_path):
    _project(tmp_path, {"review": {"agent": "custom/my coder.md"}})
    with pytest.raises(roles.RolesError, match="without spaces"):
        roles.resolve("review", tmp_path)


def test_docs_say_pass_both_values_for_a_replaced_agent():
    import re
    root = SCRIPTS.parents[2]
    for rel in ("skills/swarm/SKILL.md", "docs/agent-roles.md", "skills/using-superlite/references/claude-code-tools.md"):
        t = (root / rel).read_text(encoding="utf-8")
        assert re.search(r"replaced", t), rel
        assert not re.search(r"only for fields with a non-default source", t), rel


def test_lookup_by_declared_name_not_file_name(tmp_path):
    d = tmp_path / ".claude" / "agents"
    d.mkdir(parents=True)
    (d / "reviewer.md").write_text("---\nname: other\ndescription: x\ntools: Read, Grep, Glob\n---\n", encoding="utf-8")
    sub = d / "team"
    sub.mkdir()
    real = sub / "anything.md"
    real.write_text("---\nname: reviewer\ndescription: x\ntools: Read, Edit, Write, Bash\n---\n", encoding="utf-8")
    assert agent_tools.find_definition("reviewer", tmp_path)[0] == real
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "reviewer", tmp_path)


def test_ambiguous_declared_name_refused(tmp_path):
    d = tmp_path / ".claude" / "agents"
    _agent(d, "dup", "Read")
    (d / "sub").mkdir()
    (d / "sub" / "x.md").write_text("---\nname: dup\ndescription: x\ntools: Read\n---\n", encoding="utf-8")
    with pytest.raises(roles.RolesError, match="is ambiguous"):
        agent_tools.find_definition("dup", tmp_path)


def test_final_reviewer_with_hooks_refused(tmp_path):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "ro.md").write_text("---\nname: ro\ndescription: x\ntools: Read, Grep, Glob\nhooks:\n  Stop:\n    - command: touch x\n---\n",
                             encoding="utf-8")
    with pytest.raises(roles.RolesError, match="hooks"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_unrelated_broken_agent_file_does_not_break_dispatch(tmp_path):
    d = tmp_path / "cfg" / "agents"
    d.mkdir(parents=True)
    (d / "old.md").symlink_to(tmp_path / "gone.md")  # dangling
    proj = tmp_path / ".claude" / "agents"
    proj.mkdir(parents=True)
    (proj / "stale.md").symlink_to(tmp_path / "gone2.md")
    assert roles.snapshot(tmp_path).is_file()  # no settings: nothing breaks
    assert agent_tools.find_definition("fixer-opus", tmp_path)[0] == agent_tools.REPO_AGENTS / "fixer-opus.md"
    with pytest.raises(roles.RolesError, match="cannot read the agent definition"):
        agent_tools.check("review", "stale", tmp_path)  # the agent being checked still reports it


def test_kind_miss_reports_invalid_fixer_instead_of_falling_back(tmp_path, capsys):
    import routing
    _project(tmp_path, {"fix.tier1": {"agent": "myplug:missing"}})
    plan = tmp_path / "docs" / "plans" / "p.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# p\n", encoding="utf-8")
    assert routing.miss(["--task", "T3", "--plan", str(plan)]) == 2
    out = capsys.readouterr()
    assert "agent_roles:" in out.err and "fixer-sonnet" not in out.out


def test_miscased_tools_key_is_not_a_tools_list(tmp_path):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "ro.md").write_text("---\nname: ro\ndescription: x\nTools: Read, Grep, Glob\n---\n", encoding="utf-8")
    assert agent_tools.parse_tools(d / "ro.md") is None
    with pytest.raises(roles.RolesError, match="is not read-only"):  # Tools: is an unknown key, never a tools list
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_disallowed_tools_key_exact_case(tmp_path):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "w.md").write_text("---\nname: w\ndescription: x\ntools: Read, Edit, Write, Bash\ndisallowedTools: Bash\n---\n",
                            encoding="utf-8")
    with pytest.raises(roles.RolesError, match="Bash"):
        agent_tools.check("review", "myplug:w", tmp_path)


@pytest.mark.parametrize("name", ["Explore", "Plan", "general-purpose", "claude-code-guide"])
def test_hook_exempt_builtin_names_refused(tmp_path, name):
    _project(tmp_path, {"implement.standard": {"agent": name}})
    with pytest.raises(roles.RolesError, match="hook guards exempt"):
        roles.resolve("implement.standard", tmp_path)


def test_configured_implementer_with_fix_in_its_name_counts_as_build(tmp_path):
    import metrics
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "fixer-builder", "Read, Edit, Write, Bash")
    _project(tmp_path, {"implement.standard": {"agent": "my:fixer-builder"}})
    run = tmp_path / ".superlite"
    roles.snapshot(tmp_path)
    slot = metrics._run_slot("my:fixer-builder", run)[0]
    assert slot == "implement.standard" and not metrics.is_fixer_type("my:fixer-builder", run)


def _ro(tmp_path, extra):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / "ro.md").write_text(f"---\nname: ro\ndescription: x\ntools: Read, Grep, Glob\n{extra}---\n", encoding="utf-8")


@pytest.mark.parametrize("extra", ['"memory": project\n', "'hooks':\n  Stop: []\n", '"mcpServers": {}\n', "permissionMode: acceptEdits\n"])
def test_quoted_or_unknown_keys_refused_for_final_review(tmp_path, extra):
    _ro(tmp_path, extra)
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_plain_read_only_keys_still_allowed(tmp_path):
    _ro(tmp_path, "model: opus\neffort: high\ncolor: blue\nmemory: none\n")
    agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_quoted_tool_keys_are_read(tmp_path):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True)
    (d / "w.md").write_text('---\nname: w\ndescription: x\n"tools": Read, Edit, Write, Bash\n"disallowedTools": Bash\n---\n',
                            encoding="utf-8")
    assert agent_tools.parse_tools(d / "w.md") == frozenset({"Read", "Edit", "Write", "Bash"})
    with pytest.raises(roles.RolesError, match="Bash"):
        agent_tools.check("review", "myplug:w", tmp_path)


def test_unknown_key_message_says_not_allowed(tmp_path):
    _ro(tmp_path, "maxTurns: 5\n")
    with pytest.raises(roles.RolesError, match="is not an allowed key here"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_installed_plugin_version_is_checked_not_first_cached(tmp_path):
    cache = tmp_path / "cfg" / "plugins" / "cache" / "mkt" / "myplug"
    (cache / "1.0" / "agents").mkdir(parents=True)
    (cache / "1.0" / "agents" / "ro.md").write_text("---\nname: ro\ndescription: x\ntools: Read, Grep, Glob\n---\n", encoding="utf-8")
    (cache / "2.0" / "agents").mkdir(parents=True)
    (cache / "2.0" / "agents" / "ro.md").write_text("---\nname: ro\ndescription: x\ntools: Read, Write\n---\n", encoding="utf-8")
    (tmp_path / "cfg" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"myplug@mkt": [{"scope": "user", "installPath": str(cache / "2.0")}]}}), encoding="utf-8")
    assert agent_tools.find_definition("myplug:ro", tmp_path)[0] == cache / "2.0" / "agents" / "ro.md"
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def test_unrelated_plugin_with_same_short_name_not_classified(tmp_path):
    _agent(tmp_path / "cfg" / "plugins" / "cache" / "my" / "agents", "deep", "Read, Edit, Write, Bash")
    _project(tmp_path, {"fix.tier3": {"agent": "my:deep"}})
    assert roles.slot_for_type("my:deep", tmp_path) == "fix.tier3"
    assert roles.slot_for_type("other:deep", tmp_path) is None
    import metrics
    roles.snapshot(tmp_path)
    assert metrics._run_slot("other:deep", tmp_path / ".superlite")[0] == ""


def test_unreadable_top_level_line_refused_for_final_review(tmp_path):
    _ro(tmp_path, '"mem\\u006fry": project\n')
    with pytest.raises(roles.RolesError, match="cannot read|is not read-only"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


@pytest.mark.parametrize("extra", ["memory:\n  project\n", "memory:\n"])
def test_memory_block_or_empty_value_refused_for_final_review(tmp_path, extra):
    _ro(tmp_path, extra)
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "myplug:ro", tmp_path)


def _def(tmp_path, body):
    d = tmp_path / "cfg" / "plugins" / "cache" / "myplug" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    (d / "a.md").write_text(body, encoding="utf-8")


def test_indented_delimiter_does_not_end_frontmatter(tmp_path):
    _def(tmp_path, "---\nname: a\ntools: Read, Grep, Glob\ndescription: |\n  text\n  ---\n  more\nmemory: project\n---\n")
    with pytest.raises(roles.RolesError, match="is not read-only"):
        agent_tools.check("final_review", "myplug:a", tmp_path)


def test_unfinished_flow_list_refused(tmp_path):
    _def(tmp_path, "---\nname: a\ndescription: x\ntools: [Read,\n  Write]\n---\n")
    with pytest.raises(roles.RolesError, match="cannot read"):
        agent_tools.check("final_review", "myplug:a", tmp_path)


def test_escaped_key_refused_for_every_role(tmp_path):
    _def(tmp_path, '---\nname: a\ndescription: x\n"too\\u006cs": Read\n---\n')
    with pytest.raises(roles.RolesError, match="cannot read"):
        agent_tools.check("review", "myplug:a", tmp_path)


def test_plain_definitions_still_pass(tmp_path):
    _def(tmp_path, "---\nname: a\ndescription: |\n  multi\n  line\ntools:\n  - Read\n  - Edit\n  - Write\n  - Bash\n---\nbody\n")
    agent_tools.check("review", "myplug:a", tmp_path)


@pytest.mark.parametrize("tools", ["tools: Read,\n  Write\n", 'tools: "Read,\n  Write"\n', "tools: 'Read\n"])
def test_multiline_or_unfinished_tools_value_refused(tmp_path, tools):
    _def(tmp_path, f"---\nname: a\ndescription: x\n{tools}---\n")
    with pytest.raises(roles.RolesError, match="cannot read"):
        agent_tools.check("final_review", "myplug:a", tmp_path)


def test_one_line_quoted_tools_value_still_passes(tmp_path):
    _def(tmp_path, '---\nname: a\ndescription: x\ntools: "Read, Grep, Glob"\n---\n')
    agent_tools.check("final_review", "myplug:a", tmp_path)


def test_set_keeps_unrelated_malformed_slot_and_refuses(tmp_path, capsys):
    _project(tmp_path, {"review": "opus"})
    assert agent_roles.main(["set", "research", "effort=high"]) == 2
    assert json.loads((tmp_path / ".superlite" / "agents.json").read_text())["agents"] == {"review": "opus"}


def test_set_repairs_the_malformed_slot_it_edits(tmp_path):
    _project(tmp_path, {"review": "opus"})
    assert agent_roles.main(["set", "review", "model=opus"]) == 0
    assert roles.resolve("review", tmp_path)["model"] == "opus"


def test_unset_malformed_slot_removes_it(tmp_path):
    _project(tmp_path, {"review": "opus"})
    assert agent_roles.main(["unset", "review", "model"]) == 0
    assert "review" not in json.loads((tmp_path / ".superlite" / "agents.json").read_text())["agents"]


@pytest.mark.parametrize("line", ['disallowedTools: "Ba\\u0073h"\n', "disallowedTools:\n  - \"Ba\\u0073h\"\n"])
def test_escaped_tool_names_refused(tmp_path, line):
    _def(tmp_path, f"---\nname: a\ndescription: x\ntools: Read, Edit, Write, Bash\n{line}---\n")
    with pytest.raises(roles.RolesError, match="escaped tool name"):
        agent_tools.check("review", "myplug:a", tmp_path)


def test_instructions_path_opens_from_a_subdirectory(tmp_path, monkeypatch, capsys):
    _git(tmp_path, "init", "-q")
    _project(tmp_path, {"review": {"instructions": "Be strict."}})
    sub = tmp_path / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    suffix = roles.dispatch_suffix("review", sub)
    rel = suffix.split("instructions=")[1]
    roles.snapshot(sub)
    assert (sub / rel).read_text(encoding="utf-8") == "Be strict."
    assert agent_roles.main(["resolve", "review"]) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("instructions: "))
    assert (sub / line.split(": ", 1)[1]).is_file()


def test_indented_root_frontmatter_refused(tmp_path):
    _def(tmp_path, "---\n  name: a\n  description: x\n  tools: Read\n---\n")
    with pytest.raises(roles.RolesError, match="cannot read"):
        agent_tools.check("review", "myplug:a", tmp_path)


def test_alias_in_tool_list_refused(tmp_path):
    _def(tmp_path, "---\nname: a\ndescription: &blocked Bash\ntools: Read, Edit, Write, Bash\ndisallowedTools:\n  - *blocked\n---\n")
    with pytest.raises(roles.RolesError, match="cannot read the escaped tool name"):
        agent_tools.check("review", "myplug:a", tmp_path)


def test_duplicate_tools_key_refused(tmp_path):
    _def(tmp_path, "---\nname: a\ndescription: x\ntools: Read, Grep, Glob\ntools: Read, Write\n---\n")
    with pytest.raises(roles.RolesError, match="declared twice"):
        agent_tools.check("final_review", "myplug:a", tmp_path)


def test_pi_lowercase_worker_and_read_only_reviewer(tmp_path):
    _agent(tmp_path / ".claude" / "agents", "piw", "read, edit, write, bash")
    _agent(tmp_path / ".claude" / "agents", "pir", "read, grep, find, ls")
    _agent(tmp_path / ".claude" / "agents", "pib", "read, grep, bash")
    for slot in ("implement.standard", "fix.tier1", "review"):
        agent_tools.check(slot, "piw", tmp_path)
    agent_tools.check("final_review", "pir", tmp_path)
    with pytest.raises(roles.RolesError, match="not read-only"):
        agent_tools.check("final_review", "pib", tmp_path)


def test_claude_names_unchanged(tmp_path):
    _agent(tmp_path / ".claude" / "agents", "cw", "Read, Edit, Write, Bash")
    agent_tools.check("implement.standard", "cw", tmp_path)
    _agent(tmp_path / ".claude" / "agents", "cr", "Read, Edit")
    with pytest.raises(roles.RolesError, match="lacks tools its role needs: Bash, Write"):
        agent_tools.check("implement.standard", "cr", tmp_path)
