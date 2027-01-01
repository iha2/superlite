"""prices defaults: the session-start instruction to look up the default models' missing prices."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))

import price_defaults  # noqa: E402
import prices  # noqa: E402


def _line():
    lines = price_defaults.lines()
    assert len(lines) == 1, lines
    return lines[0]


def _age(model, day="2020-01-01"):
    prices._update("model-prices.json", lambda data: data[model].__setitem__("date", day))


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    cwd = tmp_path / "project"
    (cwd / ".superlite").mkdir(parents=True)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("SUPERLITE_HOST", "claude-code")
    monkeypatch.setattr(prices, "fetch_json", lambda *a, **k: pytest.fail("prices defaults must never fetch"))
    return cwd


def _provider(cwd, name):
    (cwd / ".superlite" / "agents.json").write_text(json.dumps({"provider": {"name": name}}), encoding="utf-8")


def test_names_every_unpriced_default_model():
    line = _line()
    assert line.startswith("PRICE DEFAULTS: provider=anthropic models=haiku,sonnet,opus:")
    assert "without asking the user" in line and "official pricing page" in line and "source=<url" in line


def test_set_and_skipped_models_are_left_alone():
    prices.remember("sonnet", 1.0, 2.0, "user")
    prices.skip("opus")
    assert " models=haiku:" in _line()


def test_silent_when_all_are_priced(claude_prices, capsys):
    assert prices.main(["defaults"]) == 0
    assert capsys.readouterr().out == ""


def test_project_price_counts(project):
    (project / "superlite.json").write_text(json.dumps({"version": 1, "models": {"haiku": {"input": 1, "output": 2}}}), encoding="utf-8")
    assert " models=sonnet,opus:" in _line()


def test_other_provider_names_its_real_ids(project):
    _provider(project, "openai")
    want = json.loads((ROOT / "skills/swarm/config/providers/openai.json").read_text(encoding="utf-8"))["sizes"]
    assert f"provider=openai models={want['small']},{want['mid']},{want['large']}:" in _line()


def test_live_price_list_needs_no_lookup(project):
    _provider(project, "openai-compatible")
    assert price_defaults.lines() == []


def test_old_price_is_checked_and_fresh_ones_are_not(claude_prices):
    prices.remember("sonnet", 2.0, 10.0, "https://example.test/pricing")
    _age("sonnet")
    line = _line()
    assert line.startswith("PRICE CHECK: provider=anthropic models=sonnet (2/10, set 2020-01-01, source https://example.test/pricing):")
    assert "go by superlite-cli orchestrator status. Human, or not set: ask whether to update" in line
    assert "AI: do not ask; a price whose source is a url: run the set command" in line
    assert "the user's own: keep it" in line
    assert prices.main(["confirm", "sonnet"]) == 0
    assert price_defaults.lines() == []


def test_old_price_that_is_skipped_or_local_is_left_alone(claude_prices):
    for m in ("sonnet", "haiku"):
        _age(m)
    prices.skip("sonnet")
    prices.remember("haiku", 0, 0, "user", 0, 0, local=True)
    _age("haiku")
    assert price_defaults.lines() == []


def test_recheck_interval_is_the_provider_setting(project, claude_prices):
    from datetime import date, timedelta
    _age("opus", (date.today() - timedelta(days=10)).isoformat())
    assert price_defaults.lines() == []
    (project / ".superlite" / "agents.json").write_text(
        json.dumps({"provider": {"name": "anthropic", "recheck_days": 7}}), encoding="utf-8")
    assert "models=opus (" in _line() and "older than 7 days" in _line()


def test_a_price_set_by_alias_prices_the_full_model_id():
    import metrics
    prices.remember("sonnet", 2.0, 10.0, "https://example.test/pricing")
    tok = dict(metrics._empty(), input=1_000_000)
    assert metrics.spend(tok, metrics.load_prices(), "claude-sonnet-5-6") == (pytest.approx(2.0), None)


HOSTS = {"claude": "CLAUDE_PLUGIN_ROOT", "cursor": "CURSOR_PLUGIN_ROOT", "copilot": "COPILOT_CLI", "muse": "MUSE_PLUGIN_ROOT"}


def _hook(cwd, host):
    env = dict(os.environ, SUPERLITE_PYTHON=sys.executable)
    for k in (*HOSTS.values(), "SUPERLITE_HOST"):  # as in a real session: nothing names the host but its own variable
        env.pop(k, None)
    if host:
        env[HOSTS[host]] = "1" if host == "copilot" else str(ROOT)
    r = subprocess.run([shutil.which("bash"), str(ROOT / "hooks" / "session-start")], cwd=cwd, env=env, input="",
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("host", sorted(HOSTS))
def test_session_start_injects_the_line_until_priced(project, request, host):
    assert "PRICE DEFAULTS: provider=anthropic models=haiku,sonnet,opus:" in _hook(project, host)
    request.getfixturevalue("claude_prices")
    assert "PRICE DEFAULTS" not in _hook(project, host)
    _age("opus")
    assert "PRICE CHECK: provider=anthropic models=opus (4/20, cache_read 0.2, set 2020-01-01, source test):" in _hook(project, host)


def test_confirm_keeps_the_set_date_rates_and_source():
    from datetime import date
    prices.remember("sonnet", 2.0, 10.0, "user", 0.3, 2.6, 4.1)
    before = prices._read("model-prices.json")["sonnet"]
    _age("sonnet")
    assert "sonnet (2/10, cache_read 0.3, cache_write 2.6, cache_write_1h 4.1, set 2020-01-01, source user)" in "".join(price_defaults.lines())
    assert prices.main(["confirm", "sonnet"]) == 0
    assert prices._read("model-prices.json")["sonnet"] == dict(before, date="2020-01-01", checked=date.today().isoformat())
    assert "PRICE CHECK" not in "".join(price_defaults.lines())
    assert prices.main(["confirm", "nope"]) == 2


def test_unusable_provider_settings_are_an_error_line_not_a_traceback(project, capsys):
    _provider(project, "nope")
    assert prices.main(["defaults"]) == 2
    assert capsys.readouterr().err.startswith("prices: ")


def test_plan_or_host_names_the_provider(project, monkeypatch, capsys):
    monkeypatch.delenv("SUPERLITE_HOST")
    plan = project / "p.md"
    plan.write_text("# P\n\n**Execution:** host=codex\n", encoding="utf-8")
    for args in (["--plan", str(plan)], ["--host", "codex"]):
        assert prices.main(["defaults", *args]) == 0
        assert capsys.readouterr().out.startswith("PRICE DEFAULTS: provider=openai models=gpt-")
    assert prices.main(["defaults", "--host", "gemini", "--plan", str(plan)]) == 0  # the named host wins
    assert "provider=google" in capsys.readouterr().out
    for bad in (["--plan"], ["--plan", "missing.md"], ["x"]):
        assert prices.main(["defaults", *bad]) == 2


def test_broken_price_store_is_one_error_line_from_the_script(project):
    home = Path(os.environ["SUPERLITE_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "model-prices.json").write_text("{", encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "skills/swarm/scripts/prices.py"), "defaults"], cwd=project,
                       capture_output=True, text=True, timeout=60)
    assert "Traceback" not in r.stderr
    assert r.returncode in (0, 2)


def test_both_lines_forbid_memory_and_third_party_prices():
    prices.remember("opus", 1.0, 2.0, "user")
    _age("opus")
    lines = price_defaults.lines()
    assert [ln.split(":")[0] for ln in lines] == ["PRICE DEFAULTS", "PRICE CHECK"]
    for ln in lines:
        assert "Never use a price from memory or a third-party page" in ln and "set nothing" in ln


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("broken", ["settings", "store"])
def test_session_start_survives_a_failing_price_check(project, broken):
    if broken == "settings":
        _provider(project, "nope")
    else:
        home = Path(os.environ["SUPERLITE_HOME"])
        home.mkdir(parents=True, exist_ok=True)
        (home / "model-prices.json").write_text("{", encoding="utf-8")
    out = json.loads(_hook(project, "claude"))["hookSpecificOutput"]["additionalContext"]
    assert "using-superlite" in out and "Traceback" not in out
    if broken == "settings":
        assert "PRICE " not in out


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_session_start_on_an_unnamed_host_does_not_guess_the_provider(project):
    assert "PRICE DEFAULTS" not in _hook(project, None)


def _roles(cwd, provider, **models):
    (cwd / ".superlite" / "agents.json").write_text(json.dumps({
        "provider": {"name": provider}, "agents": {s.replace("_", ".", 1): {"model": m} for s, m in models.items()}}), encoding="utf-8")


def test_models_set_for_agent_roles_are_looked_up_too(project, claude_prices):
    _roles(project, "anthropic", review="claude-test-9", fix_tier3="claude-test-9", research="opus")
    assert _line().startswith("PRICE DEFAULTS: provider=anthropic models=claude-test-9:")  # once; opus is priced
    prices.remember("claude-test-9", 3.0, 9.0, "https://example.test/pricing")
    assert price_defaults.lines() == []
    _age("claude-test-9")
    assert _line().startswith("PRICE CHECK: provider=anthropic models=claude-test-9 (3/9, set 2020-01-01,")
    prices.skip("claude-test-9")
    assert price_defaults.lines() == []


def test_configured_model_of_another_provider_follows_its_defaults(project):
    _roles(project, "openai", review="gpt-test-9")
    names = _line().split(" models=")[1].split(":")[0].split(",")
    assert len(names) == 4 and names[-1] == "gpt-test-9"


@pytest.mark.parametrize("bad", ["claude-x;rm${IFS}-rf", "claude-`id`", "claude-$(id)", "claude-" + "x" * 200])
def test_an_id_that_is_not_a_plain_model_name_never_reaches_the_session(project, bad):
    _roles(project, "anthropic", review=bad, research="claude-test-9")
    line = _line()
    assert " models=haiku,sonnet,opus,claude-test-9:" in line and bad not in line


@pytest.mark.parametrize("review", [{"effort": "ultra"}, {"agent": "no-such-agent"}, {"tools": "Read"}, {"model": 7},
                                    {"model": "not-a-claude-model"}, "text"])
def test_a_broken_role_does_not_hide_the_other_models(project, review):
    (project / ".superlite" / "agents.json").write_text(json.dumps({"provider": {"name": "anthropic"}, "agents": {
        "review": review, "no-such-role": {"model": "claude-test-7"}, "research": {"model": "claude-test-9"}}}), encoding="utf-8")
    assert " models=haiku,sonnet,opus,claude-test-9:" in _line()


def test_role_models_follow_the_settings_order_and_aliases(project, tmp_path, monkeypatch):
    import agent_specs
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps({"agents": {"research": {"model": "claude-global"}, "review": {"model": "claude-low"}}}), encoding="utf-8")
    _roles(project, "anthropic", review="claude-project", fix_tier1="claude-low")
    assert " models=haiku,sonnet,opus,claude-low,claude-project,claude-global:" in _line()
    env = tmp_path / "env.json"
    env.write_text(json.dumps({"agents": {"package-reviewer": {"model": "claude-env"}, "fixer-sonnet": {"model": "small"}}}), encoding="utf-8")
    monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(env))
    assert " models=haiku,sonnet,opus,claude-env,claude-global:" in _line()


def test_ai_mode_looks_up_a_needed_price_before_skipping_it():
    for f in ("skills/swarm/SKILL.md", "docs/providers.md"):
        text = (ROOT / f).read_text(encoding="utf-8")
        ai = text[text.index("AI orchestrator mode: never wait" if "SKILL" in f else "In AI orchestrator mode never wait"):]
        need = ai[ai.index("`PRICE NEEDED`"):]
        assert need.index("official p") < need.index("prices skip")


@pytest.mark.parametrize("text", ["{", "[]"])
@pytest.mark.parametrize("broken", ["env", "project", "global"])
def test_an_unreadable_settings_file_does_not_hide_the_other_files(project, tmp_path, monkeypatch, broken, text):
    import agent_specs
    files = {"env": tmp_path / "env.json", "project": project / ".superlite" / "agents.json", "global": agent_specs.preferences_path()}
    monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(files["env"]))
    for (name, path), slot in zip(files.items(), ("review", "research", "fix.tier3")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if name == broken else json.dumps({"agents": {slot: {"model": f"claude-{name}"}}}), encoding="utf-8")
    names = _line().split(" models=")[1].split(":")[0].split(",")
    assert set(names) == {"haiku", "sonnet", "opus"} | {f"claude-{n}" for n in files if n != broken}
    assert f"the {broken} agent settings file is not valid json" in _line()


def test_a_layer_without_a_model_does_not_hide_a_lower_one(project):
    import agent_specs
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps({"agents": {"review": {"model": "claude-global"}}}), encoding="utf-8")
    (project / ".superlite" / "agents.json").write_text(json.dumps({"agents": {"review": {"effort": "low"}}}), encoding="utf-8")
    assert " models=haiku,sonnet,opus,claude-global:" in _line()


def test_role_models_with_a_live_price_list_need_no_lookup(project):
    _roles(project, "openai-compatible", review="qwen/test-9")
    assert price_defaults.lines() == []


def test_old_price_of_a_project_priced_role_model_is_left_alone(project, claude_prices):
    _roles(project, "anthropic", review="claude-test-9")
    prices.remember("claude-test-9", 3.0, 9.0, "https://example.test/pricing")
    _age("claude-test-9")
    (project / "superlite.json").write_text(json.dumps({"version": 1, "models": {"claude-test-9": {"input": 1, "output": 2}}}), encoding="utf-8")
    assert price_defaults.lines() == []


def test_commands_quote_the_model(project, claude_prices):
    _roles(project, "anthropic", review="claude-test-9[1m]")
    _age("opus")
    text = "".join(price_defaults.lines())
    assert "claude-test-9[1m]" in text and "prices set '<model>'" in text and "confirm '<model>'" in text
    assert "skip '<model>'" in text and " <model>" not in text


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_session_start_names_role_models_beside_a_broken_role_and_file(project):
    import agent_specs
    prefs = agent_specs.preferences_path()
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text("{", encoding="utf-8")
    (project / ".superlite" / "agents.json").write_text(json.dumps({"agents": {
        "review": {"effort": "ultra"}, "research": {"model": "claude-test-9"}}}), encoding="utf-8")
    assert "PRICE DEFAULTS: provider=anthropic models=haiku,sonnet,opus,claude-test-9:" in _hook(project, "claude")


def test_no_settings_note_when_the_files_are_readable_or_nothing_is_due(project, request):
    assert "not valid json" not in _line()
    (project / ".superlite" / "agents.json").write_text("{", encoding="utf-8")
    assert "not valid json" in _line()
    request.getfixturevalue("claude_prices")
    assert price_defaults.lines() == []


def test_every_printed_price_command_quotes_an_id_the_shell_would_expand():
    import forecast_lines
    model = "claude-test-9[1m]"
    assert f"prices set '{model}' input=" in prices.needed_line(model, "anthropic")
    prices.remember(model, 3.0, 9.0, "user")
    _age(model)
    line = prices.recheck_line(model)
    assert all(f"prices {verb} '{model}'" in line for verb in ("confirm", "set", "skip"))
    prices.skip(model)
    assert f"prices show '{model}'" in "".join(forecast_lines._price_needed([model]))
