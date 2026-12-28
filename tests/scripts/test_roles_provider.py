import json
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import roles  # noqa: E402

IDS = {"openai": {"small": "gpt-6-luna", "mid": "gpt-6.2-sol", "large": "gpt-6.3-astra"},
       "openai-compatible": {"small": "qwen/qwen3.8-27b", "mid": "deepseek/deepseek-v4.1-flash",
                             "large": "deepseek/deepseek-v4-pro-0813"}}
LOCAL = {"small": "qwen3.8:27b", "mid": "deepseek-v4.1-flash:cloud", "large": "deepseek-v4-pro:0813-cloud"}
ALIAS = {"haiku": "small", "sonnet": "mid", "opus": "large"}


class PErr(ValueError):
    pass


def fake_providers():
    m = types.ModuleType("providers")
    m.SIZES = ("small", "mid", "large")
    m.ALIASES = ALIAS
    m.ProviderError = PErr
    m.names = lambda: ("anthropic", "openai", "google", "openai-compatible")
    m.load = lambda n: {"name": n, "base_url": "https://openrouter.ai/api/v1" if n == "openai-compatible" else None,
                        "api_key_env": n.upper() + "_KEY",
                        "effort": {"low": "l", "medium": "m", "high": "h", "xhigh": None, "max": None}}
    m.for_harness = lambda h: {"codex": "openai", "claude-code": "anthropic"}.get(h, "anthropic")

    def model_id(profile, value, base_url=None):
        size = value if value in m.SIZES else ALIAS.get(value)
        if profile["name"] == "anthropic":
            if size:
                return {"small": "haiku", "mid": "sonnet", "large": "opus"}[size]
            raise PErr("anthropic takes small, mid, large or haiku, sonnet, opus")
        if size:
            if base_url and "localhost" in base_url and profile["name"] == "openai-compatible":
                return LOCAL[size]
            return IDS.get(profile["name"], IDS["openai"])[size]
        return value
    m.model_id = model_id
    m.effort_value = lambda p, e: p["effort"].get(e)
    return m


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    monkeypatch.setitem(sys.modules, "providers", fake_providers())
    fake = types.ModuleType("agent_tools")
    fake.check = lambda slot, agent, cwd: None
    monkeypatch.setitem(sys.modules, "agent_tools", fake)


@pytest.fixture
def cwd(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def project(cwd, doc):
    p = cwd / ".superlite" / "agents.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(doc), encoding="utf-8")


def glob(doc):
    p = roles.agent_specs.preferences_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc), encoding="utf-8")


def test_model_accepts_sizes_aliases_and_ids():
    for v in ("small", "mid", "large", "haiku", "sonnet", "opus", "gpt-6-luna", "qwen/qwen3.8-27b", "q:1"):
        assert roles.validate_agents("t", {"review": {"model": v}}, fake_providers().load("openai"))
    for v in ("", "a b", "é", 3, None):
        with pytest.raises(roles.RolesError, match="agent_roles: "):
            roles.validate_agents("t", {"review": {"model": v}})


def test_anthropic_refuses_exact_id(cwd):
    project(cwd, {"agents": {"review": {"model": "gpt-6-luna"}}})
    with pytest.raises(roles.RolesError, match=r"agent_roles: .*review\.model.*project.*anthropic takes"):
        roles.resolve("review", cwd)
    with pytest.raises(roles.RolesError):
        roles.validate_agents("t", {"review": {"model": "nope"}})


def test_resolve_has_model_id_and_provider(cwd):
    project(cwd, {"provider": {"name": "openai"}, "agents": {"fix.tier3": {"model": "large", "effort": "xhigh"}}})
    r = roles.resolve("fix.tier3", cwd)
    assert (r["provider"], r["model_id"], r["effort_value"]) == ("openai", "gpt-6.3-astra", None)
    r = roles.resolve("review", cwd)
    assert r["model_id"] == "gpt-6.2-sol" and r["effort_value"] == "m"
    assert roles.resolve("orchestrate", cwd)["model_id"] == ""
    project(cwd, {"provider": {"name": "openai"}, "agents": {"review": {"model": "my-own-id"}}})
    assert roles.resolve("review", cwd)["model_id"] == "my-own-id"


def test_no_settings_resolve_unchanged(cwd):
    got = roles.resolve_all(cwd)
    for s, r in got.items():
        assert {k: r[k] for k in roles.FIELDS} == roles.DEFAULTS[s]
        assert r["provider"] == "anthropic" and r["model_id"] == roles.DEFAULTS[s]["model"]
        assert r["warnings"] == [] and set(r["sources"].values()) == {"default"}
    assert not (cwd / ".superlite").exists()
    assert roles.dispatch_suffix("fix.tier3", cwd) == ""


def test_codex_default_provider(cwd):
    assert roles.resolve("review", cwd, "codex")["model_id"] == "gpt-6.2-sol"


def test_dispatch_suffix_prints_model_id_for_non_anthropic(cwd):
    project(cwd, {"provider": {"name": "openai"}, "agents": {"review": {"model": "opus", "effort": "high"}}})
    assert roles.dispatch_suffix("review", cwd) == " model=gpt-6.3-astra effort=high"
    assert roles.dispatch_suffix("fix.tier1", cwd) == " model=gpt-6.2-sol effort=medium"
    project(cwd, {"agents": {"review": {"model": "opus"}}})
    assert roles.dispatch_suffix("review", cwd) == " model=opus effort=medium"


def test_provider_layers_and_errors(cwd, tmp_path, monkeypatch):
    p = roles.provider(cwd)
    assert p == {"name": "anthropic", "base_url": None, "api_key_env": "ANTHROPIC_KEY", "recheck_days": 30,
                 "sources": {"name": "harness", "base_url": "default", "api_key_env": "profile",
                             "recheck_days": "default"}} or p["sources"]["name"] == "harness"
    glob({"provider": {"name": "openai", "recheck_days": 7}})
    project(cwd, {"provider": {"name": "openai-compatible", "base_url": "http://localhost:11434/v1"}})
    p = roles.provider(cwd)
    assert p["name"] == "openai-compatible" and p["sources"]["base_url"] == "project"
    assert p["recheck_days"] == 7 and p["sources"]["recheck_days"] == "global"
    assert roles.resolve("review", cwd)["model_id"] == LOCAL["mid"]
    envf = tmp_path / "e.json"
    envf.write_text(json.dumps({"provider": {"name": "google"}}))
    monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(envf))
    assert roles.provider(cwd)["name"] == "google" and roles.provider(cwd)["sources"]["name"] == "env"
    for bad in ({"name": "nope"}, {"recheck_days": 0}, {"recheck_days": 366}, {"recheck_days": True},
                {"base_url": "ftp x"}, {"api_key_env": "a b"}, {"x": 1}, "str"):
        project(cwd, {"provider": bad})
        envf.write_text("{}")
        with pytest.raises(roles.RolesError, match=r"agent_roles: project .*provider"):
            roles.provider(cwd)


def test_model_refusal_names_provider_layer(cwd):
    project(cwd, {"provider": {"name": "anthropic"}, "agents": {"review": {"model": "gpt-6-luna"}}})
    with pytest.raises(roles.RolesError, match="agent_roles: project"):
        roles.layers(cwd)


def test_routing_suffix_follows_the_host_harness(cwd, monkeypatch):
    """F-T5-1: dispatch lines are written for $SUPERLITE_HOST, so a codex host gets openai model ids."""
    import routing
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("SUPERLITE_HOST", raising=False)
    project(cwd, {"agents": {"implement.standard": {"model": "mid"}}})
    assert "model=sonnet" in routing.tier_suffix("sonnet")
    monkeypatch.setenv("SUPERLITE_HOST", "codex")
    assert "model=gpt-6.2-sol" in routing.tier_suffix("sonnet")
    monkeypatch.setenv("SUPERLITE_HOST", "nonsense")
    assert "model=sonnet" in routing.tier_suffix("sonnet")


def test_refused_model_error_ends_with_the_fix_and_names_the_harness_default(cwd):
    project(cwd, {"agents": {"review": {"model": "gpt-6-luna"}}})
    with pytest.raises(roles.RolesError) as e:
        roles.resolve("review", cwd)
    msg = str(e.value)
    assert "provider anthropic is the harness default" in msg
    assert msg.endswith(": superlite-cli agent_roles set review model=<size> or unset review model")
    with pytest.raises(roles.RolesError, match="provider anthropic is the harness default.*or unset review model$"):
        roles.validate_agents("t", {"review": {"model": "nope"}})
    project(cwd, {"provider": {"name": "anthropic"}, "agents": {"review": {"model": "gpt-6-luna"}}})
    with pytest.raises(roles.RolesError, match=r"provider anthropic \(project config\).*or unset review model$"):
        roles.layers(cwd)


def test_key_applies_only_to_the_profiles_own_hosts():
    prof = {"models_url": "/models", "base_url": "https://openrouter.ai/api/v1"}
    assert roles.key_applies(prof, "https://openrouter.ai/api/v1")
    assert not roles.key_applies(prof, "http://localhost:11434/v1")
    assert not roles.key_applies(prof, None)
    assert roles.key_applies(prof, "http://localhost:11434/v1", explicit=True)
    assert roles.key_applies({"models_url": "https://api.openai.com/v1/models"}, None) is False
    assert roles.key_applies({"models_url": "https://api.openai.com/v1/models"}, "https://api.openai.com/v1/models")


def test_key_applies_needs_the_complete_https_origin():
    """P110: a plaintext copy of the profile's host, or another port, never receives the key."""
    prof = {"models_url": "/models", "base_url": "https://openrouter.ai/api/v1"}
    assert roles.key_applies(prof, "https://OpenRouter.ai:443/api/v1")  # case and the default port are the same origin
    assert not roles.key_applies(prof, "http://openrouter.ai/api/v1")  # http downgrade
    assert not roles.key_applies(prof, "https://openrouter.ai:8443/api/v1")  # another port
    assert not roles.key_applies(prof, "http://openrouter.ai:443/api/v1")
    assert not roles.key_applies(prof, "ftp://openrouter.ai/api/v1") and not roles.key_applies(prof, "https://[bad/")
    assert roles.key_applies(prof, "https://gateway.example/v1", explicit=True)  # the user's own global opt-in
    plain = {"base_url": "http://localhost:11434/v1"}
    assert not roles.key_applies(plain, "http://localhost:11434/v1")  # a plaintext profile origin gets no key either


def test_codex_and_pi_launch_xhigh_and_max_as_high(cwd):
    """P118: the launched effort is the mapped one in resolve and in dispatch_suffix; the warning keeps the asked value."""
    project(cwd, {"agents": {"fix.tier3": {"effort": "max"}, "review": {"effort": "xhigh"}}})
    for h in ("codex", "pi"):
        r = roles.resolve("fix.tier3", cwd, h)
        assert r["effort"] == "high" and any("maps max to high" in w for w in r["warnings"])
        assert " effort=high" in roles.dispatch_suffix("review", cwd, h)
    assert roles.resolve("fix.tier3", cwd, "claude-code")["effort"] == "max"  # Claude unchanged
    assert " effort=xhigh" in roles.dispatch_suffix("review", cwd, "claude-code")


@pytest.mark.parametrize("bad", ['m"x', "m\\x", "m x"])
def test_p123_model_id_refuses_quotes_backslashes_and_spaces(bad):
    with pytest.raises(roles.RolesError, match=r"implement\.mechanical\.model"):
        roles._check_value("project", "implement.mechanical", "model", bad)


def test_explicit_key_needs_https_or_loopback_http():
    """P131: explicit trust never sends a key over plaintext http to a remote host."""
    prof = {"base_url": "http://gateway.example/v1"}
    assert not roles.key_applies(prof, "http://gateway.example/v1", explicit=True)
    assert not roles.key_applies(prof, "http://gateway.example/v1/models", explicit=True)
    for u in ("http://127.0.0.1:11434/v1", "http://localhost:11434/v1", "http://[::1]:11434/v1"):
        assert roles.key_applies(prof, u, explicit=True)
    assert roles.key_applies(prof, "https://gateway.example/v1", explicit=True)
    note = roles.key_note({"name": "openai-compatible", "base_url": "http://gateway.example/v1",
                           "api_key_env": "K", "sources": {"api_key_env": "global", "base_url": "global"}})
    assert note == "api_key_env ignored for gateway.example: keys are only sent over https"
