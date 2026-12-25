import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "pre-tool"
_GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
BASH = _GIT_BASH if os.name == "nt" and os.path.exists(_GIT_BASH) else shutil.which("bash")


@pytest.fixture
def proj(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "pool.json").write_text("{}")
    return tmp_path


def agent(proj, st, prompt):
    raw = json.dumps({"tool_name": "Agent", "tool_input": {"subagent_type": st, "prompt": prompt}})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    return subprocess.run([BASH, str(HOOK)], input=raw, capture_output=True, text=True, env=env)


def put(proj, name, data):
    (proj / ".superlite" / name).write_text(json.dumps(data), encoding="utf-8")


def snap(proj, types):
    put(proj, "agent-roles.resolved.json", {"slots": {}, "types": types})


def test_custom_implementer_batch_guard(proj):
    put(proj, "dispatch.json", {"batches": [["T1", "T2"]]})
    snap(proj, {"my:coder": "implement.standard"})
    r = agent(proj, "my:coder", "Build T1 now")
    assert r.returncode == 2
    assert "Printed batches" in r.stderr
    assert agent(proj, "my:coder", "Build T1,T2 now").returncode == 0


def test_custom_fixer_tier_guard(proj):
    put(proj, "blocked.json", {"blocked": {"T2": {"tier": "opus"}}})
    snap(proj, {"my:fix": "fix.tier1"})
    r = agent(proj, "my:fix", "Fix BLOCKED T2")
    assert r.returncode == 2
    assert "need=opus got=sonnet" in r.stderr
    snap(proj, {"my:fix": "fix.tier3"})
    assert agent(proj, "my:fix", "Fix BLOCKED T2").returncode == 0


def test_fixer_name_with_opus_mapped_tier1_denied(proj):
    put(proj, "blocked.json", {"blocked": {"T2": {"tier": "opus"}}})
    snap(proj, {"fixer-opus": "fix.tier1"})
    r = agent(proj, "fixer-opus", "Fix BLOCKED T2")
    assert r.returncode == 2
    assert "need=opus got=sonnet" in r.stderr


def test_no_snapshot_old_patterns(proj):
    put(proj, "blocked.json", {"blocked": {"T2": {"tier": "opus"}}})
    assert agent(proj, "fixer-sonnet", "Fix BLOCKED T2").returncode == 2
    assert agent(proj, "fixer-opus", "Fix BLOCKED T2").returncode == 0
    assert agent(proj, "my:fix", "Fix BLOCKED T2").returncode == 0
    snap(proj, {"other": "review"})  # type not in the snapshot: names still apply
    assert agent(proj, "fixer-sonnet", "Fix BLOCKED T2").returncode == 2


def test_custom_fixer_question_guard(proj):
    put(proj, "questions.json", {"waiting": {"T2": {"agent": "a1"}}})
    assert agent(proj, "my:fix", "Fix T2").returncode == 0
    snap(proj, {"my:fix": "fix.tier2"})
    r = agent(proj, "my:fix", "Fix T2")
    assert r.returncode == 2
    assert "answer the implementer" in r.stderr.lower()


def test_regex_metacharacters_in_type(proj):
    put(proj, "dispatch.json", {"batches": [["T1", "T2"]]})
    snap(proj, {"a.b+c(d)": "implement.standard"})
    assert agent(proj, "a.b+c(d)", "Build T1").returncode == 2
    assert agent(proj, "aXb+c(d)", "Build T1").returncode == 0


def test_real_snapshot_drives_hook(proj, monkeypatch, tmp_path):
    import sys
    import types
    scripts = str(ROOT / "skills" / "swarm" / "scripts")
    monkeypatch.syspath_prepend(scripts)
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    fake = types.ModuleType("agent_tools")
    fake.check = lambda slot, agent, cwd: None
    monkeypatch.setitem(sys.modules, "agent_tools", fake)
    monkeypatch.delitem(sys.modules, "roles", raising=False)  # fresh import; the original is restored at teardown
    import roles
    (proj / ".superlite" / "agents.json").write_text(json.dumps({"agents": {
        "implement.standard": {"agent": "my:coder", "instructions": 'say "types": {"x": "y"}\nnow'},
        "fix.tier3": {"agent": "my:fixer"}}}), encoding="utf-8")
    roles.snapshot(proj)
    assert "\n" in (proj / ".superlite" / "agent-roles.resolved.json").read_text()
    put(proj, "dispatch.json", {"batches": [["T1", "T2"]]})
    assert agent(proj, "my:coder", "Build T1 now").returncode == 2
    assert agent(proj, "my:coder", "Build T1,T2 now").returncode == 0
    put(proj, "blocked.json", {"blocked": {"T2": {"tier": "opus"}}})
    assert agent(proj, "my:fixer", "Fix BLOCKED T2").returncode == 0
    assert agent(proj, "coder", "Build T1 now").returncode == 2  # short name mapped too


def test_prefix_type_not_confused(proj):
    put(proj, "blocked.json", {"blocked": {"T2": {"tier": "opus"}}})
    snap(proj, {"my:fixer": "fix.tier3"})
    assert agent(proj, "my:fix", "Fix BLOCKED T2").returncode == 0  # no entry: names, not a fixer
    assert agent(proj, "my:fixer", "Fix BLOCKED T2").returncode == 0
    snap(proj, {"my:fix": "fix.tier1", "my:fixer": "fix.tier3"})
    assert agent(proj, "my:fix", "Fix BLOCKED T2").returncode == 2
    assert agent(proj, "my:fixer", "Fix BLOCKED T2").returncode == 0


def test_project_agent_named_like_builtin_follows_its_snapshot_slot(proj):
    """A project `implementer` configured as the reviewer is not batch-guarded; superlite's implementer still is."""
    put(proj, "dispatch.json", {"batches": [["T1", "T2"]]})
    snap(proj, {"implementer": "review", "superlite:implementer": "implement.standard"})
    assert agent(proj, "implementer", "Review T1 now").returncode == 0
    assert agent(proj, "superlite:implementer", "Build T1 now").returncode == 2
