"""Agent roles in learn_signals and host_models. roles is faked unless SUPERLITE_REAL=1."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import host_models as hm  # noqa: E402
import learn_signals as ls  # noqa: E402
import roles  # noqa: E402

SLOT_AGENT = {s: d["agent"] for s, d in getattr(roles, "DEFAULTS", {}).items()} or {
    "fix.tier1": "superlite:fixer-sonnet", "fix.tier3": "superlite:fixer-opus"}


@pytest.fixture
def fake(monkeypatch):
    st = {"over": {}, "types": {}, "err": False}
    if os.environ.get("SUPERLITE_REAL") == "1":
        return st
    slots = ("fix.tier1", "fix.tier3")
    monkeypatch.setattr(roles, "SLOTS", slots, raising=False)
    monkeypatch.setattr(roles, "DEFAULTS", {"fix.tier1": {"agent": "superlite:fixer-sonnet"},
                                            "fix.tier3": {"agent": "superlite:fixer-opus"}}, raising=False)
    base = {"fix.tier1": ("superlite:fixer-sonnet", "sonnet"), "fix.tier3": ("superlite:fixer-opus", "opus")}

    def resolve(slot, cwd, harness="claude-code"):
        if st["err"]:
            raise roles.RolesError("agent_roles: bad")
        a, m = base[slot]
        a, m = st["over"].get(slot, (a, m))
        return {"slot": slot, "agent": a, "model": m, "effort": "medium"}
    monkeypatch.setattr(roles, "resolve", resolve)
    monkeypatch.setattr(roles, "slot_for_type", lambda t, cwd: st["types"].get(t))
    return st


def agents_dir(tmp_path):
    d = tmp_path / "agents"
    d.mkdir(exist_ok=True)
    (d / "fixer-sonnet.md").write_text("---\nmodel: sonnet\n---\n", encoding="utf-8")
    (d / "fixer-opus.md").write_text("---\nmodel: opus\n---\n", encoding="utf-8")
    return d


def _snap(tmp_path, slots):
    """A run folder whose agent-roles snapshot holds the given {slot: (agent, model, agent_src, model_src)}."""
    import json
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    body = {s: {"agent": a, "model": m, "sources": {"agent": sa, "model": sm}} for s, (a, m, sa, sm) in slots.items()}
    (run / "agent-roles.resolved.json").write_text(json.dumps({"slots": body, "types": {}}), encoding="utf-8")
    return run


def test_overridden_model_is_requested(tmp_path, fake):
    run = _snap(tmp_path, {"fix.tier1": ("superlite:fixer-sonnet", "opus", "default", "project"),
                           "fix.tier3": ("superlite:fixer-opus", "opus", "default", "default")})
    tiers = ls.agent_tiers(agents_dir(tmp_path), run)
    assert tiers["fixer-sonnet"] == "opus"
    assert ls.model_mismatches([{"ev": "launch", "type": "superlite:fixer-sonnet", "model": "claude-opus-4"}], tiers) == []


def test_custom_type_model(tmp_path, fake):
    run = _snap(tmp_path, {"fix.tier3": ("my:fix", "haiku", "project", "project")})
    tiers = ls.agent_tiers(agents_dir(tmp_path), run)
    assert tiers["fix"] == "haiku"


def test_roles_error_falls_back(tmp_path, fake):
    """A run without a snapshot (invalid settings remove it) keeps the agent files' tiers."""
    tiers = ls.agent_tiers(agents_dir(tmp_path), tmp_path / "no-run")
    assert tiers == {"fixer-sonnet": "sonnet", "fixer-opus": "opus"}


def test_custom_type_job(fake):
    fake["types"]["my:fix"] = "fix.tier3"
    resolved = {"agent_to_job": {"superlite:fixer-opus": "judge", "fixer-opus": "judge"}, "tier_to_job": {}}
    assert hm.job_for(resolved, agent="my:fix") == "judge"


def test_unknown_agent_no_slot_is_none(fake):
    resolved = {"agent_to_job": {"fixer-opus": "judge"}}
    assert hm.job_for(resolved, agent="Explore") is None


def test_unconfigured_slots_leave_agent_tiers_a_pure_read(tmp_path, monkeypatch):
    """No settings: every slot is default, so agent_tiers(dir) is exactly the files' models."""
    monkeypatch.setattr(roles, "SLOTS", ("fix.tier1",), raising=False)
    monkeypatch.setattr(roles, "resolve", lambda slot, cwd, harness="claude-code": {
        "slot": slot, "agent": "superlite:fixer-sonnet", "model": "opus",
        "sources": {"agent": "default", "model": "default", "effort": "default"}})
    d = tmp_path / "agents"
    d.mkdir()
    (d / "final-reviewer.md").write_text("---\nmodel: opus\n---\n", encoding="utf-8")
    assert ls.agent_tiers(d) == {"final-reviewer": "opus"}


def test_job_for_slot_default_without_job_falls_to_tier(monkeypatch):
    """A custom/default type whose slot agent has no agent_to_job entry still resolves by its tier."""
    monkeypatch.setattr(roles, "slot_for_type", lambda t, cwd: "implement.mechanical")
    monkeypatch.setattr(roles, "DEFAULTS", {"implement.mechanical": {"agent": "superlite:implementer-haiku"}}, raising=False)
    resolved = {"agent_to_job": {}, "tier_to_job": {"haiku": "mechanical"}}
    assert hm.job_for(resolved, tier="haiku", agent="superlite:implementer-haiku") == "mechanical"


def test_size_model_slot_is_compared_by_its_resolved_id_not_the_size(tmp_path, fake):
    """F-A-1: a slot on `model=large` (opus) that ran an opus id is no mismatch of {'requested': 'large', 'ran': 'opus'}."""
    import json
    run = tmp_path / "run"
    run.mkdir()
    slot = {"agent": "superlite:fixer-sonnet", "model": "large", "model_id": "claude-opus-4-8",
            "sources": {"agent": "default", "model": "project"}}
    (run / "agent-roles.resolved.json").write_text(json.dumps({"slots": {"fix.tier1": slot}, "types": {}}), encoding="utf-8")
    tiers = ls.agent_tiers(agents_dir(tmp_path), run)
    assert tiers["fixer-sonnet"] == "opus"
    assert ls.model_mismatches([{"ev": "launch", "type": "superlite:fixer-sonnet", "model": "claude-opus-4-8"}], tiers) == []
    del slot["model_id"]  # an older snapshot with the size only: still the profile's family, never "large"
    (run / "agent-roles.resolved.json").write_text(json.dumps({"slots": {"fix.tier1": slot}, "types": {}}), encoding="utf-8")
    assert ls.agent_tiers(agents_dir(tmp_path), run)["fixer-sonnet"] == "opus"


def test_provider_default_model_overlays_file_tier_and_is_no_mismatch(tmp_path, fake):
    """P149: a default slot the provider resolved to another model (Codex gpt-6.2-sol) is what ran, not the file's sonnet."""
    run = _snap(tmp_path, {"implement.standard": ("superlite:fixer-sonnet", "gpt-6.2-sol", "default", "default")})
    tiers = ls.agent_tiers(agents_dir(tmp_path), run)
    assert tiers["fixer-sonnet"] == "gpt-6.2-sol"
    assert ls.model_mismatches([{"ev": "launch", "type": "superlite:fixer-sonnet", "model": "gpt-6.2-sol"}], tiers) == []


def test_claude_default_alias_keeps_file_tier(tmp_path, fake):
    run = _snap(tmp_path, {"fix.tier1": ("superlite:fixer-sonnet", "sonnet", "default", "default")})
    assert ls.agent_tiers(agents_dir(tmp_path), run) == {"fixer-sonnet": "sonnet", "fixer-opus": "opus"}
