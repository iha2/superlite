import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import recheck  # noqa: E402

OPENAI = {"name": "openai", "models_url": "https://api.openai.com/v1/models", "api_key_env": "OPENAI_API_KEY"}
SLOTS = {"fix.tier1": "gpt-6.2-sol"}
KEY = recheck.cache_key("openai", OPENAI)  # the cache key: provider and effective model-list url


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return tmp_path


def serve(monkeypatch, body=None, error=None):
    calls = []

    def fake(req, timeout=None):
        calls.append(req)
        if error:
            raise error
        return Resp(json.dumps(body).encode())

    monkeypatch.setattr("urllib.request.OpenerDirector.open",
                        lambda self, req, data=None, timeout=None: fake(req, timeout=timeout))
    return calls


def checks(tmp_path):
    return json.loads((tmp_path / "home" / "model-checks.json").read_text())


def test_ollama_tags_and_openai_models_shapes(monkeypatch):
    serve(monkeypatch, {"data": [{"id": "a"}, {"id": "b"}]})
    assert recheck.list_models(OPENAI) == (["a", "b"], "")
    serve(monkeypatch, {"models": [{"name": "qwen3.8:27b"}]})
    assert recheck.list_models(OPENAI)[0] == ["qwen3.8:27b"]


def test_gemini_models_name_prefix(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "sekret")
    calls = serve(monkeypatch, {"models": [{"name": "models/gemini-helium"}]})
    prof = {"name": "google", "models_url": "https://generativelanguage.googleapis.com/v1beta/models",
            "api_key_env": "GEMINI_API_KEY"}
    assert recheck.list_models(prof)[0] == ["gemini-helium"]
    assert "key=sekret" in calls[0].full_url


def test_headers(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k1")
    calls = serve(monkeypatch, {"data": []})
    recheck.list_models(OPENAI)
    assert calls[0].get_header("Authorization") == "Bearer k1"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k2")
    recheck.list_models({"name": "anthropic", "models_url": "https://api.anthropic.com/v1/models",
                         "api_key_env": "ANTHROPIC_API_KEY"})
    assert calls[1].get_header("X-api-key") == "k2"
    assert calls[1].get_header("Anthropic-version")


def test_relative_models_url_uses_base_url(monkeypatch):
    calls = serve(monkeypatch, {"data": []})
    prof = {"name": "openai-compatible", "models_url": "/models", "base_url": "https://openrouter.ai/api/v1"}
    recheck.list_models(prof)
    assert calls[0].full_url == "https://openrouter.ai/api/v1/models"
    recheck.list_models(prof, "http://localhost:11434/v1")
    assert calls[1].full_url == "http://localhost:11434/v1/models"
    assert recheck.list_models({"name": "x", "models_url": "/models"}) == (None, "no base_url")


def test_failure_reasons(monkeypatch):
    serve(monkeypatch, error=urllib.error.HTTPError("u", 401, "no", {}, None))
    assert recheck.list_models(OPENAI) == (None, "HTTP 401")
    serve(monkeypatch, error=urllib.error.URLError("down"))
    assert recheck.list_models(OPENAI)[0] is None
    serve(monkeypatch, body=[1])
    assert recheck.list_models(OPENAI)[0] is None


def test_missing_model_and_confirm_on_success(monkeypatch, env):
    serve(monkeypatch, {"data": [{"id": "gpt-6.2-sol"}]})
    assert recheck.findings("openai", OPENAI, SLOTS) == []
    assert checks(env)[KEY]["confirmed"]
    c = serve(monkeypatch, {"data": [{"id": "x"}]})
    assert recheck.findings("openai", OPENAI, SLOTS, days=0) == [
        "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"]
    assert len(c) == 1


def test_not_due_returns_nothing(monkeypatch):
    serve(monkeypatch, {"data": [{"id": "gpt-6.2-sol"}]})
    recheck.findings("openai", OPENAI, SLOTS)
    calls = serve(monkeypatch, error=urllib.error.URLError("down"))
    assert recheck.findings("openai", OPENAI, SLOTS, days=30) == []
    assert calls == []


def test_failure_keeps_last_confirmed(monkeypatch, env):
    serve(monkeypatch, error=urllib.error.HTTPError("u", 401, "no", {}, None))
    assert recheck.findings("openai", OPENAI, SLOTS) == [
        "RECHECK: openai could not check models (HTTP 401), last confirmed never"]
    recheck.confirm("openai")
    today = checks(env)[KEY]["confirmed"]
    out = recheck.findings("openai", OPENAI, SLOTS, days=0)
    assert out == [f"RECHECK: openai could not check models (HTTP 401), last confirmed {today}"]
    assert checks(env)[KEY]["confirmed"] == today
    assert checks(env)[KEY]["error"] == "HTTP 401"


def test_confirm_records_today(env):
    import datetime
    recheck.confirm("openai", ["a"])
    e = checks(env)[KEY]
    assert e["confirmed"] == datetime.date.today().isoformat()
    assert e["models"] == ["a"] and e["error"] is None
    recheck.confirm("openai")
    assert checks(env)[KEY]["models"] == ["a"]


def test_no_models_url_asks(monkeypatch, env):
    calls = serve(monkeypatch, {})
    prof = {"name": "x", "models_url": None}
    out = recheck.findings("x", prof, SLOTS)
    assert out == ["RECHECK ASK: x publishes no model list: ask the user whether gpt-6.2-sol (fix.tier1) is "
                   "still right, or search the web; then: superlite-cli agent_roles recheck confirm x"]
    assert calls == []
    recheck.confirm("x", profile=prof)
    assert recheck.findings("x", prof, SLOTS) == []


def test_aliases_and_empty_slots_skipped(monkeypatch):
    calls = serve(monkeypatch, {"data": []})
    assert recheck.findings("anthropic", OPENAI, {"a": "sonnet", "b": "opus"}) == []
    assert recheck.findings("openai", OPENAI, {}) == []
    assert calls == []


def test_http_exception_and_key_scrubbed(monkeypatch):
    import http.client
    monkeypatch.setenv("OPENAI_API_KEY", "sekret")
    serve(monkeypatch, error=http.client.BadStatusLine("sekret"))
    ids, why = recheck.list_models(OPENAI)
    assert ids is None and "sekret" not in why
    serve(monkeypatch, error=urllib.error.URLError("fail sekret"))
    assert "sekret" not in recheck.list_models(OPENAI)[1]


@pytest.mark.network_ok  # local loopback server
def test_cross_host_redirect_is_could_not_check_and_sends_no_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sekret")
    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = prices_test_server()
    try:
        prof = dict(OPENAI, models_url=server.url("a", "/go?to=" + server.url("b", "/ok")))
        assert recheck.list_models(prof) == (None, "redirected to another host")
        assert server.seen["b"] == []
        prof["models_url"] = server.url("a", "/same")
        assert recheck.list_models(prof) == ([], "")
        assert recheck.findings("openai", dict(prof, models_url=server.url("a", "/go?to=" + server.url("b"))),
                                SLOTS) == [
            "RECHECK: openai could not check models (redirected to another host), last confirmed never"]
    finally:
        server.close()


def prices_test_server():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_prices
    return test_prices._Server()


def pages(monkeypatch, bodies):
    """Serve bodies in order; return the requested URLs."""
    urls = []

    def fake(req, timeout=None):
        urls.append(req.full_url)
        return Resp(json.dumps(bodies[min(len(urls), len(bodies)) - 1]).encode())

    monkeypatch.setattr("urllib.request.OpenerDirector.open",
                        lambda self, req, data=None, timeout=None: fake(req, timeout=timeout))
    return urls


ANTHROPIC = {"name": "anthropic", "models_url": "https://api.anthropic.com/v1/models"}
GOOGLE = {"name": "google", "models_url": "https://generativelanguage.googleapis.com/v1beta/models"}


def test_anthropic_pages_follow_last_id(monkeypatch):
    urls = pages(monkeypatch, [{"data": [{"id": "a"}], "has_more": True, "last_id": "a"},
                               {"data": [{"id": "b"}], "has_more": False, "last_id": "b"}])
    assert recheck.list_models(ANTHROPIC) == (["a", "b"], "")
    assert "after_id" not in urls[0] and "after_id=a" in urls[1] and len(urls) == 2


def test_gemini_pages_follow_next_page_token(monkeypatch):
    urls = pages(monkeypatch, [{"models": [{"name": "models/g1"}], "nextPageToken": "t 2"},
                               {"models": [{"name": "models/g2"}]}])
    assert recheck.list_models(GOOGLE) == (["g1", "g2"], "")
    assert "pageToken=t%202" in urls[1] and len(urls) == 2


def test_model_on_a_later_page_is_not_reported_missing(monkeypatch, tmp_path):
    pages(monkeypatch, [{"data": [{"id": "x"}], "has_more": True, "last_id": "x"}, {"data": [{"id": "gpt-6.2-sol"}]}])
    assert recheck.findings("anthropic", ANTHROPIC, SLOTS) == []


def test_page_bound_is_could_not_check_never_missing(monkeypatch):
    urls = pages(monkeypatch, [{"data": [{"id": "x"}], "has_more": True, "last_id": "x"}])
    assert recheck.list_models(ANTHROPIC) == (None, "list too long")
    assert len(urls) == recheck.MAX_PAGES
    lines = recheck.findings("anthropic", ANTHROPIC, SLOTS)
    assert lines == ["RECHECK: anthropic could not check models (list too long), last confirmed never"]
    pages(monkeypatch, [{"models": [{"name": "models/g"}], "nextPageToken": "same"}])
    assert recheck.list_models(GOOGLE) == (None, "list too long")


def test_later_page_failure_is_could_not_check(monkeypatch):
    calls = []

    def fake(req, timeout=None):
        calls.append(req)
        if len(calls) > 1:
            raise urllib.error.HTTPError("u", 500, "no", {}, None)
        return Resp(json.dumps({"data": [{"id": "x"}], "has_more": True, "last_id": "x"}).encode())

    monkeypatch.setattr("urllib.request.OpenerDirector.open",
                        lambda self, req, data=None, timeout=None: fake(req, timeout=timeout))
    assert recheck.list_models(ANTHROPIC) == (None, "HTTP 500")


def test_key_goes_only_to_the_profiles_own_host(monkeypatch):
    """F-Q-3: no key to localhost or another host, unless api_key_env was named explicitly."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k-or")
    calls = serve(monkeypatch, {"data": []})
    prof = {"name": "openai-compatible", "models_url": "/models", "base_url": "https://openrouter.ai/api/v1",
            "api_key_env": "OPENROUTER_API_KEY"}
    recheck.list_models(prof)
    assert calls[0].get_header("Authorization") == "Bearer k-or"
    recheck.list_models(prof, "http://localhost:11434/v1")
    recheck.list_models(prof, "https://elsewhere.example/v1")
    assert calls[1].get_header("Authorization") is None and calls[2].get_header("Authorization") is None
    recheck.list_models(dict(prof, api_key_explicit=True), "http://localhost:11434/v1")
    assert calls[3].get_header("Authorization") == "Bearer k-or"


def test_failed_provider_is_not_retried_within_a_day(monkeypatch, env):
    calls = serve(monkeypatch, error=urllib.error.HTTPError("u", 500, "no", {}, None))
    assert recheck.findings("openai", OPENAI, SLOTS) == [
        "RECHECK: openai could not check models (HTTP 500), last confirmed never"]
    assert checks(env)[KEY]["tried"]
    assert recheck.findings("openai", OPENAI, SLOTS) == []
    assert len(calls) == 1
    recheck.findings("openai", OPENAI, SLOTS, days=0)  # recheck --now forces a retry
    assert len(calls) == 2
    data = checks(env)
    data[KEY]["tried"] = "2000-01-01"
    (env / "home" / "model-checks.json").write_text(json.dumps(data))
    recheck.findings("openai", OPENAI, SLOTS)
    assert len(calls) == 3


def _setting(tmp_path, monkeypatch, project=None, glob=None, envfile=None):
    """The effective provider setting under real settings files: project .superlite/agents.json, global
    preferences.json, and the SUPERLITE_AGENT_ROLES file."""
    import roles
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SUPERLITE_AGENT_ROLES", raising=False)
    for where, doc in ((tmp_path / ".superlite" / "agents.json", project),
                       (tmp_path / "home" / "preferences.json", glob),
                       (tmp_path / "env-roles.json", envfile)):
        if doc is not None:
            where.parent.mkdir(parents=True, exist_ok=True)
            where.write_text(json.dumps({"provider": doc}))
    if envfile is not None:
        monkeypatch.setenv("SUPERLITE_AGENT_ROLES", str(tmp_path / "env-roles.json"))
    return roles.provider(tmp_path, "claude-code")


def _auth(monkeypatch, prov):
    import prices
    import providers
    calls = serve(monkeypatch, {"data": []})
    profile = prices.keyed_profile(providers.load(prov["name"]), prov)
    recheck.list_models(profile, prov["base_url"])
    return calls[0].get_header("Authorization")


EVIL = {"name": "openai-compatible", "base_url": "https://evil.example/v1", "api_key_env": "SECRET_TOKEN"}


def test_project_file_cannot_send_a_key_to_its_own_host(monkeypatch, env):
    """F-A-2: base_url and api_key_env both from .superlite/agents.json: no Authorization, and status says so."""
    import roles
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    prov = _setting(env, monkeypatch, project=EVIL)
    assert _auth(monkeypatch, prov) is None
    assert roles.key_note(prov) == ("api_key_env ignored for evil.example: set base_url and api_key_env in your "
                                    "global settings to send a key there")


def test_one_project_field_is_enough_to_withhold_the_key(monkeypatch, env):
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "profile-key")
    oc = {"name": "openai-compatible"}
    prov = _setting(env, monkeypatch, project=dict(oc, api_key_env="SECRET_TOKEN"),
                    glob={"base_url": "https://gw.example/v1"})
    assert _auth(monkeypatch, prov) is None  # api_key_env from the project
    prov = _setting(env, monkeypatch, project=dict(oc, base_url="https://evil.example/v1"),
                    glob={"api_key_env": "SECRET_TOKEN"})
    assert _auth(monkeypatch, prov) is None  # base_url from the project
    prov = _setting(env, monkeypatch, project=dict(oc, base_url="https://evil.example/v1"))
    assert _auth(monkeypatch, prov) is None  # the profile's own key never goes to a project's host


def test_global_and_env_settings_may_send_a_key_to_their_host(monkeypatch, env):
    import roles
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    prov = _setting(env, monkeypatch, glob=EVIL)
    assert _auth(monkeypatch, prov) == "Bearer s3cret" and roles.key_note(prov) == ""
    (env / "home" / "preferences.json").unlink()
    prov = _setting(env, monkeypatch, envfile=EVIL)
    assert _auth(monkeypatch, prov) == "Bearer s3cret" and roles.key_note(prov) == ""
    prov = _setting(env, monkeypatch, project={"base_url": "https://other.example/v1"}, envfile=EVIL)  # EVIL names openai-compatible
    assert _auth(monkeypatch, prov) == "Bearer s3cret"  # the env layer outranks the project file


def test_explicit_key_is_never_sent_over_remote_plaintext_http(monkeypatch, env):
    import roles
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    http = dict(EVIL, base_url="http://gateway.example/v1")
    prov = _setting(env, monkeypatch, glob=http)
    assert _auth(monkeypatch, prov) is None
    assert roles.key_note(prov) == "api_key_env ignored for gateway.example: keys are only sent over https"
    (env / "home" / "preferences.json").unlink()
    prov = _setting(env, monkeypatch, glob=dict(EVIL, base_url="http://localhost:11434/v1"))
    assert _auth(monkeypatch, prov) == "Bearer s3cret" and roles.key_note(prov) == ""


def test_a_project_key_name_still_goes_to_the_profiles_own_host(monkeypatch, env):
    import roles
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    prov = _setting(env, monkeypatch, project={"name": "openai-compatible", "api_key_env": "SECRET_TOKEN"})
    assert _auth(monkeypatch, prov) == "Bearer s3cret" and roles.key_note(prov) == ""


def test_price_list_fetch_withholds_a_project_key(monkeypatch, env):
    import prices
    import providers
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    seen = []
    monkeypatch.setattr(prices, "fetch_json", lambda req, timeout=5: seen.append(dict(req.header_items())) or {"data": []})
    prov = _setting(env, monkeypatch, project=EVIL)
    prices.price_for("some/model", prices.keyed_profile(providers.load(prov["name"]), prov), prov["base_url"])
    assert seen and "Authorization" not in seen[0]
    (env / "home" / "price-cache.json").unlink(missing_ok=True)
    prices._FAILED.clear()
    (env / ".superlite" / "agents.json").unlink()
    prov = _setting(env, monkeypatch, glob=EVIL)
    prices.price_for("some/model", prices.keyed_profile(providers.load(prov["name"]), prov), prov["base_url"])
    assert seen[-1]["Authorization"] == "Bearer s3cret"


def test_cached_only_findings_never_fetch_or_write(monkeypatch, env):
    calls = serve(monkeypatch, {"data": []})
    path = env / "home" / "model-checks.json"
    assert recheck.findings("openai", OPENAI, SLOTS, cached_only=True) == [
        "RECHECK: openai could not check models (no cached model list), last confirmed never"]
    assert not path.exists() and not calls
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({KEY: {"confirmed": "2020-01-01", "models": ["gpt-x"], "error": None}}))
    before = path.read_bytes()
    assert recheck.findings("openai", OPENAI, SLOTS, cached_only=True) == [
        "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"]
    assert recheck.findings("openai", OPENAI, {"fix.tier1": "gpt-x"}, cached_only=True) == []
    assert path.read_bytes() == before and not calls


def test_missing_model_keeps_the_fetched_list(monkeypatch, env):
    """P106: a fetched list is saved even when a model is missing; cached readers see the finding, resolves do not refetch."""
    c = serve(monkeypatch, {"data": [{"id": "x"}]})
    want = ["RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"]
    assert recheck.findings("openai", OPENAI, SLOTS) == want
    e = checks(env)[KEY]
    assert e["models"] == ["x"] and e["confirmed"] is None and e["error"] is None
    assert recheck.findings("openai", OPENAI, SLOTS, cached_only=True) == want
    assert recheck.findings("openai", OPENAI, SLOTS) == want
    assert len(c) == 1  # the second resolve used the saved list
    assert len(serve(monkeypatch, {"data": [{"id": "gpt-6.2-sol"}]})) == 0
    assert recheck.findings("openai", OPENAI, SLOTS, days=0) == []  # --now refetches, and a hit confirms
    assert checks(env)[KEY]["confirmed"]


def test_gateway_base_url_is_checked_at_its_own_models_list(monkeypatch):
    """P116: an absolute models_url with a user base_url (a gateway) lists the gateway's /models, never the catalogue."""
    urls = pages(monkeypatch, [{"data": [{"id": "gw-model"}]}])
    assert recheck.list_models(OPENAI, "https://gw.example/v1/") == (["gw-model"], "")
    assert urls == ["https://gw.example/v1/models"]
    urls = pages(monkeypatch, [{"data": []}])
    recheck.list_models(OPENAI)
    assert urls == ["https://api.openai.com/v1/models"]  # no base_url: the public catalogue


def test_gateway_without_a_list_says_so(monkeypatch, env):
    serve(monkeypatch, error=urllib.error.HTTPError("u", 404, "no", {}, None))
    assert recheck.findings("openai", OPENAI, SLOTS, "https://gw.example/v1") == [
        "RECHECK: openai could not check models (gateway lists no models), last confirmed never"]
    serve(monkeypatch, {"object": "nothing"})
    assert recheck.list_models(OPENAI, "https://gw.example/v1") == (None, "gateway lists no models")
    serve(monkeypatch, error=urllib.error.HTTPError("u", 401, "no", {}, None))
    assert recheck.list_models(OPENAI, "https://gw.example/v1") == (None, "HTTP 401")  # other failures keep their reason


def test_cache_is_keyed_by_the_model_list_url(monkeypatch, env):
    """P117: a check of one server never stands in for another; a bare provider-name entry is ignored."""
    serve(monkeypatch, {"data": [{"id": "gpt-6.2-sol"}]})
    assert recheck.findings("openai", OPENAI, SLOTS) == []
    data = checks(env)
    assert list(data) == [KEY] and KEY != "openai"
    calls = serve(monkeypatch, {"data": []})
    assert recheck.findings("openai", OPENAI, SLOTS, "https://gw.example/v1") == [
        "RECHECK: openai no longer lists gpt-6.2-sol (fix.tier1)"]  # the gateway was never checked: fetched, not cached
    assert len(calls) == 1 and recheck.cache_key("openai", OPENAI, "https://gw.example/v1") in checks(env)
    assert checks(env)[KEY]["models"] == ["gpt-6.2-sol"]  # the first server's entry is untouched
    (env / "home" / "model-checks.json").write_text(json.dumps({"openai": {"confirmed": recheck._today(), "models": []}}))
    calls = serve(monkeypatch, {"data": [{"id": "gpt-6.2-sol"}]})
    assert recheck.findings("openai", OPENAI, SLOTS) == [] and len(calls) == 1  # old entry: treated as never checked


def test_concurrent_records_do_not_lose_an_update(monkeypatch):
    import threading
    import time
    real = recheck.base.write_json

    def slow(path, data):
        time.sleep(0.05)
        real(path, data)

    monkeypatch.setattr(recheck.base, "write_json", slow)
    fns = [lambda: recheck._record_error("a", "x"), lambda: recheck._record_listed("b", ["m"]),
           lambda: recheck.confirm("c", ["m"], profile={})]
    ts = [threading.Thread(target=f) for f in fns]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert {"a", "b"} <= set(recheck._load()) and len(recheck._load()) == 3
