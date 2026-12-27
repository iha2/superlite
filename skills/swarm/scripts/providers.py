"""Provider profiles: sizes (small, mid, large) mapped to real model IDs."""
import json
from pathlib import Path
from urllib.parse import urlparse

SIZES = ("small", "mid", "large")
ALIASES = {"haiku": "small", "sonnet": "mid", "opus": "large"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_DIR = Path(__file__).resolve().parent.parent / "config" / "providers"
_KEYS = ("name", "checked", "sources", "sizes", "effort", "models_url",
         "price_list_url", "api_key_env", "base_url", "local", "notes")
_HARNESS = {"claude-code": "anthropic", "codex": "openai",
            "gemini": "google", "antigravity": "google"}
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class ProviderError(ValueError):
    pass


def names() -> tuple:
    return ("anthropic", "openai", "google", "openai-compatible")


def _check(path: Path, data) -> dict:
    if not isinstance(data, dict):
        raise ProviderError(f"{path.name}: top level must be an object")
    for key in _KEYS:
        if key not in data:
            raise ProviderError(f"{path.name}: missing key {key}")
    if not isinstance(data["sizes"], dict):
        raise ProviderError(f"{path.name}: sizes must be an object")
    for size in SIZES:
        if not isinstance(data["sizes"].get(size), str):
            raise ProviderError(f"{path.name}: sizes.{size} must be a model id")
    for key in ("price", "prices", "pricing"):
        if key in data:
            raise ProviderError(f"{path.name}: key {key} is not allowed")
    return data


def load(name: str) -> dict:
    if name not in names():
        raise ProviderError(f"unknown provider {name}: use {', '.join(names())}")
    path = _DIR / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProviderError(f"{path.name}: cannot read profile ({exc})") from exc
    return _check(path, data)


def for_harness(harness: str) -> str:
    return _HARNESS.get(harness, "anthropic")


def size_of(value: str):
    value = (value or "").strip().lower()
    if value in SIZES:
        return value
    return ALIASES.get(value)


def is_local(base_url) -> bool:
    if not base_url:
        return False
    try:
        host = urlparse(base_url).hostname
    except ValueError:
        return False
    return (host or "").lower() in _LOCAL_HOSTS


def model_id(profile: dict, value: str, base_url=None) -> str:
    size = size_of(value)
    if size:
        sizes = profile["sizes"]
        if profile.get("sizes_local") and is_local(base_url):
            sizes = profile["sizes_local"]
        return sizes[size]
    if profile["name"] == "anthropic" and not str(value).startswith("claude-"):
        raise ProviderError(
            "anthropic takes small, mid, large or haiku, sonnet, opus")
    if not value:
        raise ProviderError(f"{profile['name']}: empty model")
    return value


def effort_value(profile: dict, effort: str):
    return (profile.get("effort") or {}).get(effort)
