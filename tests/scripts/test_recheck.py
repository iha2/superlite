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
    assert checks(env)["openai"]["confirmed"]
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
    today = checks(env)["openai"]["confirmed"]
    out = recheck.findings("openai", OPENAI, SLOTS, days=0)
    assert out == [f"RECHECK: openai could not check models (HTTP 401), last confirmed {today}"]
    assert checks(env)["openai"]["confirmed"] == today
    assert checks(env)["openai"]["error"] == "HTTP 401"


def test_confirm_records_today(env):
    import datetime
    recheck.confirm("openai", ["a"])
    e = checks(env)["openai"]
    assert e["confirmed"] == datetime.date.today().isoformat()
    assert e["models"] == ["a"] and e["error"] is None
    recheck.confirm("openai")
    assert checks(env)["openai"]["models"] == ["a"]


def test_no_models_url_asks(monkeypatch, env):
    calls = serve(monkeypatch, {})
    prof = {"name": "x", "models_url": None}
    out = recheck.findings("x", prof, SLOTS)
    assert out == ["RECHECK ASK: x publishes no model list: ask the user whether gpt-6.2-sol (fix.tier1) is "
                   "still right, or search the web; then: superlite-cli agent_roles recheck confirm x"]
    assert calls == []
    recheck.confirm("x")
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
    assert checks(env)["openai"]["tried"]
    assert recheck.findings("openai", OPENAI, SLOTS) == []
    assert len(calls) == 1
    recheck.findings("openai", OPENAI, SLOTS, days=0)  # recheck --now forces a retry
    assert len(calls) == 2
    data = checks(env)
    data["openai"]["tried"] = "2000-01-01"
    (env / "home" / "model-checks.json").write_text(json.dumps(data))
    recheck.findings("openai", OPENAI, SLOTS)
    assert len(calls) == 3
