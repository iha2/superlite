import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import providers as p  # noqa: E402


def test_shipped_profiles_valid():
    for n in p.names():
        d = p.load(n)
        assert d["name"] == n
        assert all(k in d for k in p._KEYS)
        assert not {"price", "prices", "pricing", "input", "output"} & set(d)


def test_unknown_profile_error():
    with pytest.raises(p.ProviderError, match="anthropic.*openai"):
        p.load("nope")


def test_for_harness_map():
    assert p.for_harness("codex") == "openai"
    assert p.for_harness("antigravity") == "google"
    assert p.for_harness("gemini") == "google"
    assert p.for_harness("claude-code") == "anthropic"
    assert p.for_harness("cursor") == "anthropic"


def test_model_ids():
    assert p.model_id(p.load("openai"), "sonnet") == "gpt-6.2-sol"
    assert p.model_id(p.load("openai"), "large") == "gpt-6.3-astra"
    oc = p.load("openai-compatible")
    assert p.model_id(oc, "small", "http://localhost:11434/v1") == "qwen3.8:27b"
    assert p.model_id(oc, "small") == "qwen/qwen3.8-27b"
    assert p.model_id(oc, "qwen/qwen3.8-27b") == "qwen/qwen3.8-27b"
    assert p.model_id(p.load("anthropic"), "mid") == "sonnet"
    with pytest.raises(p.ProviderError, match="takes small, mid, large"):
        p.model_id(p.load("anthropic"), "gpt-6-luna")


def test_effort_map_openai_max():
    assert p.effort_value(p.load("openai"), "max") == "max"
    assert p.effort_value(p.load("google"), "low") is None


def test_is_local_hosts():
    assert p.is_local("http://localhost:1/v1")
    assert p.is_local("http://127.0.0.1/v1")
    assert p.is_local("http://[::1]:8000/v1")
    assert not p.is_local("https://openrouter.ai/api/v1")
    assert not p.is_local(None)


def test_bad_profile_json_error(tmp_path, monkeypatch):
    (tmp_path / "openai.json").write_text("{bad", encoding="utf-8")
    monkeypatch.setattr(p, "_DIR", tmp_path)
    with pytest.raises(p.ProviderError, match="openai.json"):
        p.load("openai")
    (tmp_path / "openai.json").write_text('{"name": "openai"}', encoding="utf-8")
    with pytest.raises(p.ProviderError, match="openai.json: missing key checked"):
        p.load("openai")


def test_sizes_not_object_error(tmp_path, monkeypatch):
    (tmp_path / "anthropic.json").write_text(json.dumps(
        {k: None for k in p._KEYS} | {"sizes": ["a"]}))
    monkeypatch.setattr(p, "_DIR", tmp_path)
    with pytest.raises(p.ProviderError, match="anthropic.json: sizes"):
        p.load("anthropic")
