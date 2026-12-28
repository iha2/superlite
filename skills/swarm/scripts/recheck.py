"""Model-list rechecks: does the provider still list the models the role slots use?

Results live in <home>/model-checks.json {provider: {confirmed, models, error}}. Nothing here raises on a network
failure; the finding lines are the RECHECK formats the coordinator acts on.
"""
from __future__ import annotations

import datetime
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import base  # noqa: E402
import history  # noqa: E402
import prices  # noqa: E402

TIMEOUT = 5
MAX_PAGES = 20  # a model list longer than this many pages is "too long to check", never "missing"
NOT_IDS = prices.NOT_IDS  # sizes and aliases are never listed


def _path() -> Path:
    return history.home() / "model-checks.json"


def _load() -> dict:
    data = base.read_json(_path(), {})
    return data if isinstance(data, dict) else {}


def _gateway(profile: dict, base_url: str | None) -> bool:
    """True when the profile lists models at an absolute public url but the user pointed base_url elsewhere."""
    url = profile.get("models_url") or ""
    return bool(base_url) and not url.startswith("/") and bool(url) and base_url != profile.get("base_url")


def _url(profile: dict, base_url: str | None) -> tuple[str | None, str]:
    url = profile.get("models_url")
    if not url:
        return None, "no model list"
    if _gateway(profile, base_url):
        return base_url.rstrip("/") + "/models", ""  # a gateway's own list, never the public catalogue
    if url.startswith("/"):
        root = base_url or profile.get("base_url")
        if not root:
            return None, "no base_url"
        url = root.rstrip("/") + url
    return url, ""


def cache_key(provider: str, profile: dict | None = None, base_url: str | None = None) -> str:
    """The model-checks.json key: provider and the effective model-list url, so one server's check never stands in
    for another's. Entries keyed by the bare provider name (older files) are never read."""
    url = _url(profile, base_url)[0] if profile else None
    return f"{provider} {url or ''}"


def _key_ok(profile: dict, url: str) -> bool:
    """The api key goes only over https to the profile's own origins, or, when base_url and api_key_env both come from
    the user's global or env settings, to any https origin or loopback over http (key_policy.key_applies)."""
    import roles  # lazy
    return roles.key_applies(profile, url, bool(profile.get("api_key_explicit")))


def _request(profile: dict, url: str, page: str = "") -> urllib.request.Request:
    name = profile.get("name")
    env = profile.get("api_key_env")
    key = os.environ.get(env, "") if env and _key_ok(profile, url) else ""
    headers = {}
    if name == "anthropic":
        url += ("&" if "?" in url else "?") + "limit=1000" + (f"&after_id={urllib.parse.quote(page)}" if page else "")
        headers["anthropic-version"] = "2023-06-01"
        if key:
            headers["x-api-key"] = key
    elif name == "google":
        url += ("&" if "?" in url else "?") + "pageSize=1000" + (f"&pageToken={urllib.parse.quote(page)}" if page else "")
        if key:
            url += "&key=" + urllib.parse.quote(key)
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    return urllib.request.Request(url, headers=headers)


def _ids(body) -> list | None:
    if not isinstance(body, dict):
        return None
    out = []
    data, models = body.get("data"), body.get("models")
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and item.get("id"):
            out.append(str(item["id"]))
    for item in models if isinstance(models, list) else []:
        if isinstance(item, dict) and item.get("name"):
            out.append(str(item["name"]).removeprefix("models/"))
    return out if ("data" in body or "models" in body) else None


def _scrub(text: str, profile: dict) -> str:
    key = os.environ.get(profile.get("api_key_env") or "", "")
    for secret in (key, urllib.parse.quote(key)) if key else ():
        text = text.replace(secret, "***")
    return text


def _next_page(body) -> str:
    """The token for the next page of a model list, or "" on the last page (Anthropic after_id, Gemini pageToken)."""
    if not isinstance(body, dict):
        return ""
    token = body.get("last_id") if body.get("has_more") is True else body.get("nextPageToken")
    return token if isinstance(token, str) else ""


def _fetch(profile: dict, url: str, page: str) -> tuple:
    """(body, "") or (None, reason). Never raises."""
    try:
        return prices.fetch_json(_request(profile, url, page), TIMEOUT), ""
    except prices.CrossHostRedirect as e:
        return None, str(e)
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except http.client.HTTPException as e:
        return None, type(e).__name__
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, _scrub(f"{type(e).__name__}: {getattr(e, 'reason', e)}", profile)


_NO_LIST = ("HTTP 404", "HTTP 405", "HTTP 501")  # a gateway without a /models route


def list_models(profile: dict, base_url: str | None = None) -> tuple:
    """(ids, "") or (None, reason). Never raises. Follows the list's pages up to MAX_PAGES."""
    url, why = _url(profile, base_url)
    if url is None:
        return None, why
    ids, page = [], ""
    for _ in range(MAX_PAGES):
        body, why = _fetch(profile, url, page)
        gw = _gateway(profile, base_url)
        if body is None:
            return None, "gateway lists no models" if gw and why in _NO_LIST else why
        got = _ids(body)
        if got is None:
            return None, "gateway lists no models" if gw else "unrecognised model list"
        ids += got
        page = _next_page(body)
        if not page:
            return ids, ""
    return None, "list too long"


def _today() -> str:
    return datetime.date.today().isoformat()


def _due(entry: dict, days: int) -> bool:
    try:
        last = datetime.date.fromisoformat(str(entry.get("confirmed")))
    except ValueError:
        return True
    return (datetime.date.today() - last).days >= days


def confirm(provider: str, models: list | None = None, profile: dict | None = None,
            base_url: str | None = None) -> None:
    """Confirm `provider` for the model list that (`profile`, `base_url`) name (default: the shipped profile)."""
    if profile is None:
        import providers  # lazy
        profile = providers.load(provider)
    provider = cache_key(provider, profile, base_url)
    def upd(data):
        data = data if isinstance(data, dict) else {}
        old = data.get(provider) if isinstance(data.get(provider), dict) else {}
        data[provider] = {"confirmed": _today(), "models": models if models is not None else old.get("models", []),
                          "error": None}
        return data
    base.locked_update(_path(), upd)


def entry_for(provider: str, profile: dict | None = None, base_url: str | None = None) -> dict:
    """The cached check of this provider's model list (the effective url), {} when never checked."""
    entry = _load().get(cache_key(provider, profile, base_url))
    return entry if isinstance(entry, dict) else {}


def _record_error(provider: str, reason: str) -> None:
    def upd(data):
        data = data if isinstance(data, dict) else {}
        old = data.get(provider) if isinstance(data.get(provider), dict) else {}
        data[provider] = {"confirmed": old.get("confirmed"), "models": old.get("models", []), "error": reason,
                          "tried": _today()}
        return data
    base.locked_update(_path(), upd)


def _record_listed(provider: str, ids: list) -> None:
    """A fetched list with a model missing: keep the list (cached readers and today's resolves use it) but do not confirm."""
    def upd(data):
        data = data if isinstance(data, dict) else {}
        old = data.get(provider) if isinstance(data.get(provider), dict) else {}
        data[provider] = {"confirmed": old.get("confirmed"), "models": ids, "error": None, "tried": _today()}
        return data
    base.locked_update(_path(), upd)


def findings(provider: str, profile: dict, slots: dict, base_url: str | None = None, days: int = 30,
             cached_only: bool = False) -> list:
    """The RECHECK lines for the models in `slots` {slot: id}. `cached_only` reads model-checks.json only: it never
    fetches the model list and never writes the file (the run report)."""
    used = {s: m for s, m in slots.items() if m and m not in NOT_IDS}
    entry = entry_for(provider, profile, base_url)
    key = cache_key(provider, profile, base_url)
    if not used or not _due(entry, days):
        return []
    if days > 0 and entry.get("error") and entry.get("tried") == _today():
        return []  # it failed today: not retried more than once a day (recheck --now forces it)
    if not profile.get("models_url"):
        return [f"RECHECK ASK: {provider} publishes no model list: ask the user whether {m} ({s}) is still right, "
                f"or search the web; then: superlite-cli agent_roles recheck confirm {provider}"
                for s, m in used.items()]
    cached = entry.get("models")
    if cached_only or (days > 0 and cached and not entry.get("error") and entry.get("tried") == _today()):
        ids, why = (cached, "") if cached else (None, "no cached model list")  # listed today already: no refetch
    else:
        ids, why = list_models(profile, base_url)
    if ids is None:
        if not cached_only:
            _record_error(key, why)
        return [f"RECHECK: {provider} could not check models ({why}), last confirmed {entry.get('confirmed') or 'never'}"]
    missing = [f"RECHECK: {provider} no longer lists {m} ({s})" for s, m in used.items() if m not in ids]
    if not cached_only:
        if not missing:
            confirm(provider, ids, profile, base_url)
        elif ids != cached or entry.get("tried") != _today():
            _record_listed(key, ids)
    return missing
