"""Dispatch prints due RECHECK lines on stderr; host_models maps sizes and exact ids to jobs."""
import sys
import types
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import dispatch  # noqa: E402
import host_models  # noqa: E402
import prices  # noqa: E402,F401  (bind the real providers module before fake() swaps it in)
import roles as real_roles  # noqa: E402

LINE = "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"


def fake(monkeypatch, findings, model="gpt-6.2-sol", source="project", name="openai"):
    roles = types.ModuleType("roles")
    roles.provider = lambda cwd, harness="claude-code": {"name": name, "base_url": None, "recheck_days": 30}
    roles.resolve_all = lambda cwd, harness="claude-code": {
        "fix.tier1": {"model": model, "sources": {"model": source}}}
    roles.key_explicit = real_roles.key_explicit
    prov = types.ModuleType("providers")
    prov.load = lambda n: {"name": n}
    prov.size_of = lambda v: {"gpt-6.2-sol": "mid", "sonnet": "mid"}.get(v)
    rc = types.ModuleType("recheck")
    rc.findings = findings
    for n, m in (("roles", roles), ("providers", prov), ("recheck", rc)):
        monkeypatch.setitem(sys.modules, n, m)


def test_dispatch_prints_recheck_lines_to_stderr_when_due(monkeypatch, tmp_path):
    seen = {}

    def findings(p, prof, slots, base_url=None, days=30):
        seen.update(slots=slots, days=days)
        return [LINE]
    fake(monkeypatch, findings)
    assert dispatch.recheck_lines(tmp_path) == [LINE]
    assert seen["slots"] == {"fix.tier1": "gpt-6.2-sol"}


def test_dispatch_unchanged_without_settings(monkeypatch, tmp_path):
    fake(monkeypatch, lambda *a, **k: [LINE], source="default", name="anthropic")
    assert dispatch.recheck_lines(tmp_path) == []  # Claude with no settings: default aliases are never rechecked
    monkeypatch.setitem(sys.modules, "recheck", None)  # missing module
    assert dispatch.recheck_lines(tmp_path) == []


def test_dispatch_rechecks_a_non_claude_providers_default_ids(monkeypatch, tmp_path):
    fake(monkeypatch, lambda p, prof, slots, base_url=None, days=30: [LINE] if slots else [], source="default")
    assert dispatch.recheck_lines(tmp_path, "codex") == [LINE]


def test_dispatch_recheck_errors_are_swallowed(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise ValueError("bad")
    fake(monkeypatch, boom)
    assert dispatch.recheck_lines(tmp_path) == []


def test_host_job_from_size_or_model_id(monkeypatch, tmp_path):
    """F-Q-3: an exact id maps through the active (real) profile's sizes and sizes_local, not a faked size_of."""
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    monkeypatch.chdir(tmp_path)
    assert host_models._model_job("small") == "mechanical"
    assert host_models._model_job("large") == "judge"
    assert host_models._model_job("haiku") == "mechanical"
    assert host_models._model_job("unknown") is None
    assert host_models._model_job("gpt-6.2-sol") is None  # anthropic is active: not its id
    (tmp_path / ".superlite").mkdir()
    agents = tmp_path / ".superlite" / "agents.json"
    agents.write_text('{"provider": {"name": "openai"}}')
    assert host_models._model_job("gpt-6.2-sol") == "build"
    assert host_models._model_job("gpt-6-luna") == "mechanical"
    assert host_models._model_job("gpt-6.3-astra") == "judge"
    agents.write_text('{"provider": {"name": "openai-compatible"}}')
    assert host_models._model_job("qwen3.8:27b") == "mechanical"
    assert host_models._model_job("deepseek/deepseek-v4-pro-0813") == "judge"
    res = {"jobs": {"build": "x", "build-hard": "y"}}
    agents.write_text('{"provider": {"name": "openai"}}')
    assert host_models._printed_job({"model": "gpt-6.2-sol", "effort": "high"}, res) == "build-hard"


def test_dispatch_marks_an_explicit_key_env(monkeypatch, tmp_path):
    seen = {}

    def findings(p, prof, slots, base_url=None, days=30):
        seen["prof"] = prof
        return []
    fake(monkeypatch, findings)
    dispatch.recheck_lines(tmp_path)
    assert "api_key_explicit" not in seen["prof"]
    sys.modules["roles"].provider = lambda cwd, harness="claude-code": {
        "name": "openai", "base_url": None, "recheck_days": 30, "api_key_env": "MINE",
        "sources": {"api_key_env": "project"}}
    dispatch.recheck_lines(tmp_path)
    assert seen["prof"]["api_key_env"] == "MINE" and seen["prof"]["api_key_explicit"] is False  # a project file's: no foreign host
    sys.modules["roles"].provider = lambda cwd, harness="claude-code": {
        "name": "openai", "base_url": "https://llm.example/v1", "recheck_days": 30, "api_key_env": "MINE",
        "sources": {"api_key_env": "global", "base_url": "global"}}
    dispatch.recheck_lines(tmp_path)
    assert seen["prof"]["api_key_explicit"] is True  # both from the user's global settings


def test_recheck_uses_model_id_and_plan_host(monkeypatch, tmp_path):
    seen = {}

    def findings(p, prof, slots, base_url=None, days=30):
        seen["slots"] = slots
        return []
    fake(monkeypatch, findings, model="small")
    sys.modules["roles"].resolve_all = lambda cwd, harness="claude-code": {
        "fix.tier1": {"model": "small", "model_id": "gpt-6-luna", "sources": {"model": "project"}}}
    dispatch.recheck_lines(tmp_path, "codex")
    assert seen["slots"] == {"fix.tier1": "gpt-6-luna"}


def test_plan_host_reaches_roles(monkeypatch, tmp_path):
    import routing
    plan = tmp_path / "p.md"
    plan.write_text("# P\n\n**Execution:** host=codex\n")
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    try:
        assert dispatch.plan_harness(str(plan)) == "codex"
        assert routing._harness() == "codex"
        monkeypatch.setenv("SUPERLITE_HOST", "gemini")
        assert dispatch.plan_harness(str(plan)) == "gemini"
    finally:
        routing.use_host("")


def test_dispatch_shows_due_price_rechecks(monkeypatch, tmp_path):
    """F-A-2: the due PRICE RECHECK lines of the resolved model ids go to stderr with the RECHECK lines."""
    import json
    import prices
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    prices.remember("gpt-6.2-sol", 1.0, 2.0, "user")
    path = tmp_path / "home" / "model-prices.json"
    path.write_text(json.dumps({"gpt-6.2-sol": dict(json.loads(path.read_text())["gpt-6.2-sol"], date="2020-01-01")}))
    fake(monkeypatch, lambda *a, **k: [])
    lines = dispatch.recheck_lines(tmp_path)
    assert len(lines) == 1 and lines[0].startswith("PRICE RECHECK: model=gpt-6.2-sol old=1/2")
