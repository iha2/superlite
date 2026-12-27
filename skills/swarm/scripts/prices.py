#!/usr/bin/env python3
"""Model prices (USD per million tokens): remembered, project, live from the provider, or local zero.

    prices.py show [MODEL]
    prices.py set MODEL input=N output=N source=S [cache_read=N]
    prices.py unset MODEL

Library: price_for, needed_line, remember, due, main. No price list is shipped. Stdlib only.
"""
from __future__ import annotations

import http.client
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history  # noqa: E402
import project_config  # noqa: E402

TIMEOUT = 5
CACHE_SECONDS = 86400
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class PricesError(Exception):
    pass


class CrossHostRedirect(OSError):
    """The server redirected to another scheme, host or port; the request (and its credentials) went no further."""


def _origin(url: str) -> tuple:
    parts = urllib.parse.urlparse(url)
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    return scheme, (parts.hostname or "").lower(), port or {"http": 80, "https": 443}.get(scheme)


class _SameOrigin(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != _origin(req.full_url):
            raise CrossHostRedirect("redirected to another host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_json(req: urllib.request.Request, timeout: float = TIMEOUT):
    """Open req and parse the JSON body. A redirect to another host raises CrossHostRedirect instead of following it,
    so Authorization, x-api-key and key= never leave the host they were meant for. Other failures raise as urllib does."""
    with urllib.request.build_opener(_SameOrigin).open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _read(name: str) -> dict:
    path = history.home() / name
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PricesError(f"{path} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PricesError(f"{path} is not a JSON object")
    return data


def _write(name: str, data: dict) -> None:
    path = history.home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _entry(input_, output, source, cache_read=None, cache_write=None, when=None) -> dict:
    input_, output = float(input_), float(output)
    for number in (input_, output, cache_read, cache_write):
        if number is not None and not (math.isfinite(float(number)) and float(number) >= 0):
            raise ValueError("prices must be finite and not negative")
    return {"input": input_, "output": output,
            "cache_read": round(input_ * 0.1 if cache_read is None else float(cache_read), 6),
            "cache_write": round(input_ * 1.25 if cache_write is None else float(cache_write), 6),
            "source": source, "date": when or date.today().isoformat()}


def _is_local(base_url) -> bool:
    if not base_url:
        return False
    return (urllib.parse.urlparse(base_url).hostname or "") in LOCAL_HOSTS


def _get(url: str, key_env):
    headers = {"Accept": "application/json"}
    key = os.environ.get(key_env or "", "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        return fetch_json(urllib.request.Request(url, headers=headers)), ""
    except CrossHostRedirect as exc:
        return None, str(exc)
    except http.client.HTTPException as exc:
        return None, type(exc).__name__
    except (OSError, ValueError) as exc:
        return None, str(exc) or type(exc).__name__


def _per_million(value):
    try:
        got = float(value) * 1e6
    except (TypeError, ValueError):
        return None
    return got if math.isfinite(got) and got >= 0 else None  # OpenRouter routers list -1


def _parse_list(body) -> dict:
    out = {}
    rows = body.get("data") if isinstance(body, dict) else None
    for row in rows if isinstance(rows, list) else []:
        pricing = row.get("pricing") if isinstance(row, dict) else None
        if not isinstance(pricing, dict) or "id" not in row:
            continue
        inp, outp = _per_million(pricing.get("prompt")), _per_million(pricing.get("completion"))
        if inp is None or outp is None:
            continue
        cache = _per_million(pricing.get("input_cache_read"))
        out[row["id"]] = {"input": inp, "output": outp, "cache_read": cache}
    return out


def _live(model: str, profile: dict, base_url):
    rel = profile.get("price_list_url")
    if not rel:
        return None
    base = base_url or profile.get("base_url") or ""
    url = rel if "://" in rel else base.rstrip("/") + rel
    try:
        cache = _read("price-cache.json")
    except PricesError:
        cache = {}
    hit = cache.get(url)
    fetched = hit.get("fetched") if isinstance(hit, dict) else None
    fresh = isinstance(fetched, (int, float)) and 0 <= time.time() - fetched < CACHE_SECONDS
    if fresh and isinstance(hit.get("prices"), dict):
        table = hit["prices"]
    else:
        body, _ = _get(url, profile.get("api_key_env"))
        if body is None:
            return None
        table = _parse_list(body)
        cache[url] = {"fetched": time.time(), "prices": table}
        try:
            _write("price-cache.json", cache)
        except OSError:
            pass
    row = table.get(model)
    if not isinstance(row, dict):
        return None
    return _entry(row["input"], row["output"], url, row.get("cache_read"))


def _project(model: str):
    try:
        models = project_config.load(Path.cwd()).get("models")
    except project_config.ProjectConfigError:
        return None
    row = models.get(model) if isinstance(models, dict) else None
    if isinstance(row, dict) and "input" in row and "output" in row:
        try:
            return _entry(row["input"], row["output"], "project", row.get("cache_read"), row.get("cache_write"))
        except (TypeError, ValueError):
            return None
    return None


def price_for(model: str, profile: dict | None = None, base_url: str | None = None) -> dict | None:
    got = _project(model)
    if got:
        return got
    try:
        known = _read("model-prices.json").get(model)
    except PricesError:
        known = None
    if isinstance(known, dict):
        return known
    url = base_url or (profile or {}).get("base_url")
    if _is_local(url):
        return _entry(0, 0, "local")
    return _live(model, profile, base_url) if profile else None


def needed_line(model: str, provider: str) -> str:
    return (f"PRICE NEEDED: model={model} provider={provider}: ask the user in the chat: give the price, "
            "search the web (show the source, they confirm) or skip; then: "
            f"superlite-cli prices set {model} input=<usd/Mtok> output=<usd/Mtok> source=<user|url>")


def remember(model: str, input: float, output: float, source: str, cache_read: float | None = None) -> None:
    data = _read("model-prices.json")
    data[model] = _entry(input, output, source, cache_read)
    _write("model-prices.json", data)


def due(model: str, days: int = 30) -> bool:
    row = _read("model-prices.json").get(model)
    try:
        age = (date.today() - datetime.strptime(row["date"], "%Y-%m-%d").date()).days
    except (TypeError, KeyError, ValueError):
        return True
    return age >= days


def _set(args: list) -> None:
    if not args:
        raise PricesError("set needs a model")
    fields = dict(a.split("=", 1) for a in args[1:] if "=" in a)
    if not {"input", "output", "source"} <= set(fields):
        raise PricesError("set needs input=, output= and source=")
    try:
        nums = {k: float(fields[k]) for k in ("input", "output", "cache_read") if k in fields}
        remember(args[0], nums["input"], nums["output"], fields["source"], nums.get("cache_read"))
    except ValueError as exc:
        raise PricesError("prices must be numbers (USD per million tokens), not negative") from exc


def _run(argv: list) -> None:
    verb, rest = (argv[0] if argv else ""), argv[1:]
    if verb == "set":
        _set(rest)
    elif verb == "unset" and rest:
        data = _read("model-prices.json")
        data.pop(rest[0], None)
        _write("model-prices.json", data)
    elif verb == "show":
        data = _read("model-prices.json")
        print(json.dumps(data.get(rest[0]) if rest else data, indent=2, sort_keys=True))
    else:
        raise PricesError("usage: prices.py show [MODEL] | set MODEL input= output= source= | unset MODEL")


def main(argv: list | None = None) -> int:
    try:
        _run(list(sys.argv[1:] if argv is None else argv))
    except (PricesError, OSError) as exc:
        print(f"prices: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
