#!/usr/bin/env python3
"""Model prices (USD per million tokens): remembered, project, live from the provider, or local zero.

    superlite-cli prices show [MODEL]
    superlite-cli prices set MODEL input=N output=N source=S [cache_read=N cache_write=N cache_write_1h=N]
    superlite-cli prices set MODEL local=true       (the model runs on your machine: costs 0)
    superlite-cli prices unset MODEL
    superlite-cli prices skip MODEL [--days N]
    superlite-cli prices confirm MODEL              (checked and unchanged: only the date is refreshed)
    superlite-cli prices defaults                   (session start: default models with no price or an old one)

Library: price_for, needed_line, defaults_lines, remember, due, recheck_line, skipped, main. No price list is shipped. Stdlib only.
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
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import base  # noqa: E402
import history  # noqa: E402
import project_config  # noqa: E402
import providers  # noqa: E402

TIMEOUT = 5
NOT_IDS = frozenset({"small", "mid", "large", "haiku", "sonnet", "opus"})  # sizes and aliases: never listed or priced
CACHE_SECONDS = 86400
RECHECK_DAYS = 30
WAIT_SECONDS = 60.0  # the longest a writer waits for a store lock or for a refused replace before it gives up
SET_KEYS = ("input", "output", "source", "cache_read", "cache_write", "cache_write_1h", "local")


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
        data = json.loads(base._win_retry(lambda: path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise PricesError(f"{path} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PricesError(f"{path} is not a JSON object")
    return data


def _until(deadline: float, fn, errors=OSError):
    """fn(), retried while it raises `errors` until the deadline. On Windows a lock wait gives up after ~10 s
    (OSError) and a replace onto a file another process has open is refused (PermissionError): neither is final."""
    while True:
        try:
            return fn()
        except errors:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _windows() -> bool:
    return os.name == "nt"


def _write(name: str, data: dict) -> None:
    # a unique temp file per writer, then an atomic replace; a refused replace (Windows: the target is open in a
    # reader) is retried for a bounded time with a fresh temp file
    path = history.home() / name
    try:  # POSIX: a refused write (read-only home) is final, never waited on; Windows: another process has it open
        _until(time.monotonic() + WAIT_SECONDS, lambda: base.write_json(path, data),
               PermissionError if _windows() else ())
    except PermissionError as exc:
        raise PricesError(f"cannot write {path}: {exc.strerror or exc}") from exc


@contextmanager
def _locked(name: str):
    """Serialise a read-modify-write of one shared home store across processes (a `<name>.lock` file, as the
    session registry does); the lock is not re-entrant, so hold it only around one store at a time."""
    path = history.home() / (name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as fh:
        try:
            _until(time.monotonic() + WAIT_SECONDS, lambda: base._lock(fh))  # msvcrt gives up after ~10 s: keep waiting
        except OSError as exc:
            raise PricesError(f"{path} stayed locked for {WAIT_SECONDS:g} s") from exc
        try:
            yield
        finally:
            base._unlock(fh)


def _update(name: str, apply) -> None:
    """Re-read store `name` under its lock, let apply(data) change it, write it back."""
    with _locked(name):
        data = _read(name)
        apply(data)
        _write(name, data)


def _entry(input_, output, source, cache_read=None, cache_write=None, when=None, cache_write_1h=None) -> dict:
    input_, output = float(input_), float(output)
    for number in (input_, output, cache_read, cache_write, cache_write_1h):
        if number is not None and not (math.isfinite(float(number)) and float(number) >= 0):
            raise ValueError("prices must be finite and not negative")
    entry = {"input": input_, "output": output,
             "cache_read": round(input_ * 0.1 if cache_read is None else float(cache_read), 6),
             "cache_write": round(input_ * 1.25 if cache_write is None else float(cache_write), 6),
             "source": source, "date": when or date.today().isoformat()}
    if cache_write_1h is not None:
        entry["cache_write_1h"] = round(float(cache_write_1h), 6)
    if cache_read is None or cache_write is None:  # the cache rates were derived from input, not given
        entry["estimated"] = True
    return entry


def is_cloud(model: str) -> bool:
    """An Ollama Cloud tag (`name:cloud` or `name:<tag>-cloud`): billed, even when served through a local base_url."""
    tag = str(model).partition(":")[2].lower() if ":" in str(model) else ""
    return tag == "cloud" or "-cloud" in tag


def keyed_profile(profile: dict, prov: dict) -> dict:
    """`profile` with the api_key_env a settings file named and `api_key_explicit` (key_explicit); as shipped otherwise."""
    if prov.get("api_key_env") and (prov.get("sources") or {}).get("api_key_env", "profile") not in ("profile", "default"):
        import roles  # lazy
        return dict(profile, api_key_env=prov["api_key_env"], api_key_explicit=roles.key_explicit(prov))
    return profile


def _host(url) -> str:
    try:
        return (urllib.parse.urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""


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


FAIL_SECONDS = 600
_FAILED: set = set()  # urls whose live list failed in this process


def _live(model: str, profile: dict, base_url, cached_only: bool = False):
    got = _live_row(model, profile, base_url, cached_only)
    return _entry(got["input"], got["output"], got["source"], got["cache_read"], when=got.get("date")) if got else None


def _live_row(model: str, profile: dict, base_url, cached_only: bool = False):
    """The list's own row for model, {input, output, cache_read (None when not listed), source}, or None."""
    rel = profile.get("price_list_url")
    if not rel:
        return None
    base = base_url or profile.get("base_url") or ""
    url = rel if "://" in rel else base.rstrip("/") + rel
    host = _host(url)
    # the profile's key goes only to the profile's own hosts, or to any host when base_url and api_key_env both
    # come from the user's global or env settings (`api_key_explicit`, set by roles.key_explicit)
    import roles  # lazy
    send = bool(host) and roles.key_applies(profile, url, bool(profile.get("api_key_explicit")))
    key_env = profile.get("api_key_env") if send else None
    try:
        cache = _read("price-cache.json")
    except PricesError:
        cache = {}
    hit = cache.get(url)
    fetched = hit.get("fetched") if isinstance(hit, dict) else None
    fresh = isinstance(fetched, (int, float)) and 0 <= time.time() - fetched < CACHE_SECONDS
    failed = hit.get("failed_at") if isinstance(hit, dict) else None
    recently_failed = isinstance(failed, (int, float)) and 0 <= time.time() - failed < FAIL_SECONDS
    if fresh and isinstance(hit.get("prices"), dict):
        table = hit["prices"]
    else:
        if cached_only or url in _FAILED or recently_failed:
            return None  # cached_only: the cache or nothing, no fetch and no write
        body, _ = _get(url, key_env)
        if body is None:
            _FAILED.add(url)
            try:
                _update("price-cache.json", lambda c: c.__setitem__(
                    url, dict(c[url] if isinstance(c.get(url), dict) else {}, failed_at=time.time())))
            except (OSError, PricesError):
                pass
            return None
        _FAILED.discard(url)
        table = _parse_list(body)
        try:
            _update("price-cache.json", lambda c: c.__setitem__(url, {"fetched": time.time(), "prices": table}))
        except (OSError, PricesError):
            pass
        fetched = time.time()
    row = table.get(model)
    if not isinstance(row, dict):
        return None
    return {"input": row["input"], "output": row["output"], "cache_read": row.get("cache_read"), "source": url,
            "date": date.fromtimestamp(fetched).isoformat()}  # the day the list was read


def _project(model: str):
    try:
        models = project_config.load(Path.cwd()).get("models")
    except project_config.ProjectConfigError:
        return None
    row = models.get(model) if isinstance(models, dict) else None
    if isinstance(row, dict) and "input" in row and "output" in row:
        try:
            return _entry(row["input"], row["output"], "project", row.get("cache_read"), row.get("cache_write"),
                          cache_write_1h=row.get("cache_write_1h"))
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
    # a localhost endpoint alone proves nothing (a proxy can forward to paid models): free only for the profile's own
    # local ids (never an Ollama Cloud tag); anything else is free only when the user marked it (`prices set M local=true`)
    if providers.is_local(url) and not is_cloud(model) and model in set((profile or {}).get("sizes_local", {}).values()):
        return _entry(0, 0, "local", 0, 0)
    return _live(model, profile, base_url) if profile else None


def needed_line(model: str, provider: str) -> str:
    """The ask for a missing price; after `prices skip MODEL` the report-only PRICE SKIPPED line instead (no question,
    and the cost stays unpriced)."""
    row = _skip_row(model)
    if row:
        until = (row[0] + timedelta(days=row[1])).isoformat()
        return f"PRICE SKIPPED: model={model} provider={provider} (skipped by the user until {until})"
    return (f"PRICE NEEDED: model={model} provider={provider}: ask the user in the chat: give the price, "
            "search the web (show the source, they confirm) or skip; then: "
            f"superlite-cli prices set {model} input=<usd/Mtok> output=<usd/Mtok> source=<user|url>")


_LOOKUP = ("search the web for the provider's own official pricing page and read the current standard USD price per million "
           "tokens (an alias such as sonnet means the newest model of that family)")
_SET = ("superlite-cli prices set <model> input=<n> output=<n> [cache_read=<n>] [cache_write=<n>] [cache_write_1h=<n>] "
        "source=<url of that page>")
_NEVER = ("Never use a price from memory or a third-party page; if the official price cannot be read, set nothing, say so in "
          "one line and carry on.")


def _stale(model: str, days: int) -> str | None:
    """`model (in/out[, given cache rates], set DATE, source SOURCE)` of a remembered price older than `days`, else None. A local, skipped or
    project price is never stale."""
    row = _read("model-prices.json").get(model)
    if not isinstance(row, dict) or row.get("local") or _project(model) or skipped(model) or not due(model, days):
        return None
    try:
        pair = _pair(row) + "".join(f", {k} {v:g}" for k, v in _explicit(row).items())
    except (KeyError, TypeError, ValueError):
        pair = "?"
    return f"{model} ({pair}, set {row.get('date', '?')}, source {row.get('source', '?')})"


def defaults_lines() -> list:
    """The session-start instructions for the default models: PRICE DEFAULTS looks up missing prices, PRICE CHECK compares
    the ones older than the recheck interval with the official page. Never fetches: a provider with a live price list
    needs neither, and a skipped model is left alone."""
    import forecast_lines
    ctx = forecast_lines.run_context()
    profile = ctx["profile"]
    if profile.get("price_list_url"):
        return []
    models = list(dict.fromkeys(providers.model_id(profile, size, ctx["base_url"]) for size in ("small", "mid", "large")))
    out = []
    todo = [m for m in models if not skipped(m) and price_for(m) is None]
    if todo:
        out.append(f"PRICE DEFAULTS: provider={ctx['name']} models={','.join(todo)}: no price is set for these default models. "
                   f"Before the first plan or build, without asking the user, {_LOOKUP}. For each model run: {_SET}. "
                   f"Then tell the user the prices and the source in one line. {_NEVER}")
    old = [text for text in (_stale(m, ctx["days"]) for m in models) if text]
    if old:
        out.append(f"PRICE CHECK: provider={ctx['name']} models={'; '.join(old)}: these prices are older than {ctx['days']} days. "
                   f"Before the first plan or build, {_LOOKUP}, cache rates included. Unchanged: run superlite-cli prices "
                   "confirm <model> (it only refreshes the date) and say nothing. Changed: tell the user the old price, the "
                   "new price and the source, then go by superlite-cli orchestrator status. Human, or not set: ask whether to "
                   "update; on a yes run the set command, on a no superlite-cli prices skip <model>. AI: do not ask; a price "
                   "whose source is a url: run the set command; a price from any other source is the user's own: keep it and "
                   f"run superlite-cli prices skip <model>. Set command, with every rate the page gives: {_SET}. {_NEVER}")
    return out


def remember(model: str, input: float, output: float, source: str, cache_read: float | None = None,
             cache_write: float | None = None, cache_write_1h: float | None = None, local: bool = False) -> None:
    entry = _entry(input, output, source, cache_read, cache_write, cache_write_1h=cache_write_1h)
    if local:
        entry["local"] = True  # the user's word that this model runs on their machine: never rechecked
    _update("model-prices.json", lambda data: data.__setitem__(model, entry))


def confirm(model: str) -> dict:
    """Give a remembered price today's date, its rates and source untouched (the price was checked and still holds)."""
    row = {}

    def apply(data):
        if not isinstance(data.get(model), dict):
            raise PricesError(f"confirm: no remembered price for {model}")
        data[model]["date"] = date.today().isoformat()
        row.update(data[model])
    _update("model-prices.json", apply)
    return row


def due(model: str, days: int = RECHECK_DAYS) -> bool:
    row = _read("model-prices.json").get(model)
    try:
        age = (date.today() - datetime.strptime(row["date"], "%Y-%m-%d").date()).days
    except (TypeError, KeyError, ValueError):
        return True
    return age >= days


def _skip_row(model: str):
    """(date, days) of an active skip, else None. A skip lasts until the recheck interval it was given."""
    try:
        row = _read("price-skips.json").get(model)
        when = datetime.strptime(row["date"], "%Y-%m-%d").date()
        days = int(row["days"])
    except (PricesError, TypeError, KeyError, ValueError):
        return None
    return (when, days) if 0 <= (date.today() - when).days < days else None


def skipped(model: str) -> bool:
    return _skip_row(model) is not None


def skip(model: str, days: int = RECHECK_DAYS) -> None:
    _update("price-skips.json", lambda data: data.__setitem__(model, {"date": date.today().isoformat(), "days": int(days)}))


def _pair(row: dict) -> str:
    return f"{row['input']:g}/{row['output']:g}"


COMPONENTS = ("input", "output", "cache_read", "cache_write", "cache_write_1h")


def _explicit(row: dict) -> dict:
    """The cache rates of a remembered row that somebody gave (not derived from input), by name. A row without
    `estimated` has all of them given; an estimated one has those that differ from the derived value."""
    got = {}
    try:
        derived = {"cache_read": round(float(row["input"]) * 0.1, 6), "cache_write": round(float(row["input"]) * 1.25, 6)}
    except (KeyError, TypeError, ValueError):
        derived = {}
    for name in ("cache_read", "cache_write"):
        value = row.get(name)
        if isinstance(value, (int, float)) and (not row.get("estimated") or value != derived.get(name)):
            got[name] = value
    if isinstance(row.get("cache_write_1h"), (int, float)):
        got["cache_write_1h"] = row["cache_write_1h"]
    return got


def _changed(old: dict, new: dict) -> list:
    """The price components that moved between two remembered rows. A cache rate derived on both sides follows
    input and is not a change of its own."""
    was, now = _explicit(old), _explicit(new)
    out = []
    for name in COMPONENTS:
        a, b = old.get(name), new.get(name)
        if name not in ("input", "output") and name not in was and name not in now:
            continue
        if a is None or b is None:
            differs = a is not b
        else:
            differs = round(float(a), 6) != round(float(b), 6)
        if differs:
            out.append(name)
    return out


def recheck_line(model: str, profile: dict | None = None, base_url: str | None = None,
                 days: int = RECHECK_DAYS, cached_only: bool = False) -> str | None:
    """A remembered price older than `days` is checked on its next use. Where the provider has a live list the
    list is re-read: an unchanged price only gets a fresh date, a changed one is stored and reported as
    `PRICE CHANGED`. Without a list (or without the model in it) the user is asked again: `PRICE RECHECK`.
    None when nothing is remembered, the price is fresh or skipped, or a project price wins.
    `cached_only` (the run report): reads only the cached list, never fetches and never stores a price; a price the
    cache shows unchanged gives None, anything else the `PRICE RECHECK` ask."""
    try:
        row = _read("model-prices.json").get(model)
    except PricesError:
        return None
    if not isinstance(row, dict) or row.get("local") or _project(model) or not due(model, days) or skipped(model):
        return None
    live = _live_row(model, profile, base_url, cached_only) if profile else None
    if live:
        old, new = _pair(row), _pair(live)
        keep = _explicit(row)
        keep_read = keep.get("cache_read") if live["cache_read"] is None else live["cache_read"]
        args = (live["input"], live["output"], live["source"], keep_read, keep.get("cache_write"))
        changed = _changed(row, _entry(*args, cache_write_1h=keep.get("cache_write_1h")))
        if cached_only:  # nothing is stored: every component the list gives must match, else the user is asked
            if not changed:
                return None
            live = None
    if live:
        remember(model, *args, cache_write_1h=keep.get("cache_write_1h"))
        if not changed:
            return None
        return (f"PRICE CHANGED: model={model} old={old} new={new} source={live['source']} "
                f"changed={','.join(changed)}")
    try:
        old = _pair(row)
    except (KeyError, TypeError, ValueError):
        old = "?"
    return (f"PRICE RECHECK: model={model} old={old} (set {row.get('date', '?')}, older than {days} days): "
            "ask the user in the chat: confirm or update: "
            f"superlite-cli prices set {model} input=<usd/Mtok> output=<usd/Mtok> source=<user|url>"
            f" (or superlite-cli prices skip {model})")


def model_slots(provider: str, resolved: dict) -> dict:
    """{slot: model id} of the resolved slots whose model is worth a model-list recheck: the ones somebody
    configured and, for a provider other than anthropic, its default model ids too (Claude's are aliases)."""
    return {s: (r.get("model_id") or r["model"]) for s, r in resolved.items()
            if r.get("model") and (provider != "anthropic" or (r.get("sources") or {}).get("model", "default") != "default")}


def recheck_lines(profile: dict, base_url: str | None, resolved: dict, days: int, cached_only: bool = False) -> list:
    """The recheck_line of each remembered price among the resolved slots' model ids: only the due ones, one fetch
    at most through the cached, backed-off price list (`cached_only`: never fetch or store)."""
    out, seen = [], set()
    for r in resolved.values():
        mid = r.get("model_id") or r.get("model")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        try:
            line = recheck_line(mid, profile, base_url, days, cached_only)
        except (OSError, ValueError, PricesError):  # a recheck never breaks the command
            line = None
        if line:
            out.append(line)
    return out


USAGE = ("usage: superlite-cli prices show [MODEL] | set MODEL input=N output=N source=S "
         "[cache_read=N cache_write=N cache_write_1h=N] | set MODEL local=true | unset MODEL | skip MODEL [--days N] | confirm MODEL | defaults")


def _refuse_gap(model: str) -> None:
    """`coordinator (<host> session)` is a gap in the host's usage, not a model: no price (or skip) mends it."""
    if model.startswith("coordinator ("):
        raise PricesError(f"{model!r} is a gap in the host's usage report, not a model, so it has no price to set or skip: "
                          "it closes when the host reports the session total (or the coordinator transcript exists)")


def _set_local(model: str, fields: dict) -> None:
    """`prices set MODEL local=true`: the user says this model runs on their machine, so it costs 0 (source user)."""
    if set(fields) != {"local"} or fields["local"].strip().lower() != "true":
        raise PricesError("local=true takes no other key: prices set MODEL local=true")
    remember(model, 0, 0, "user", 0, 0, local=True)
    print(f"prices: set {model} input=0 output=0 (user, local)")


def _set(args: list) -> None:
    if not args or "=" in args[0]:
        raise PricesError("set needs a model")
    _refuse_gap(args[0])
    fields = {}
    for a in args[1:]:
        key, eq, value = a.partition("=")
        if not eq or key not in SET_KEYS:
            raise PricesError(f"unknown key {key!r} (use {', '.join(SET_KEYS)})")
        fields[key] = value
    if "local" in fields:
        return _set_local(args[0], fields)
    if not {"input", "output", "source"} <= set(fields):
        raise PricesError("set needs input=, output= and source=")
    if not fields["source"].strip():
        raise PricesError("source= must not be empty (say where the price comes from: user or a url)")
    try:
        nums = {k: float(v) for k, v in fields.items() if k != "source"}
        remember(args[0], nums["input"], nums["output"], fields["source"].strip(), nums.get("cache_read"),
                 nums.get("cache_write"), nums.get("cache_write_1h"))
    except ValueError as exc:
        raise PricesError("prices must be numbers (USD per million tokens), not negative") from exc
    row = _read("model-prices.json")[args[0]]
    print(f"prices: set {args[0]} input={fields['input']} output={fields['output']} ({row['source']}, {row['date']})")


def _skip_text(model: str) -> str:
    when, days = _skip_row(model)
    return f"forecast skipped by user (since {when.isoformat()}, for {days} days)"


def _skip_cmd(args: list) -> None:
    days = RECHECK_DAYS
    if "--days" in args:
        i = args.index("--days")
        try:
            days = int(args[i + 1])
        except (IndexError, ValueError):
            days = 0
        if days < 1:
            raise PricesError("--days needs a whole number of days, 1 or more")
        args = args[:i] + args[i + 2:]
    if len(args) != 1 or args[0].startswith("-"):
        raise PricesError("skip needs one model: skip MODEL [--days N]")
    _refuse_gap(args[0])
    skip(args[0], days)
    print(f"prices: skip {args[0]} for {days} days; {_skip_text(args[0])}")


def _show(rest: list) -> None:
    data = _read("model-prices.json")
    models = rest[:1] or sorted(set(data) | set(_read("price-skips.json")))
    view = {}
    for m in models:
        row = dict(data[m]) if isinstance(data.get(m), dict) else None
        if skipped(m):
            row = dict(row or {}, skipped=_skip_text(m))
        if row is not None:
            view[m] = row
    print(json.dumps(view.get(rest[0]) if rest else view, indent=2, sort_keys=True))


def _run(argv: list) -> None:
    verb, rest = (argv[0] if argv else ""), argv[1:]
    if verb == "set":
        _set(rest)
    elif verb == "unset" and rest:
        found = []
        for store in ("model-prices.json", "price-skips.json"):
            _update(store, lambda data: found.append(data.pop(rest[0], None) is not None))
        if not any(found):
            raise PricesError(f"unset: no remembered price or skip for {rest[0]}")
    elif verb == "skip":
        _skip_cmd(rest)
    elif verb == "show":
        _show(rest)
    elif verb == "confirm" and len(rest) == 1:
        print(f"prices: confirmed {rest[0]} ({confirm(rest[0])['date']})")
    elif verb == "defaults" and not rest:
        for line in defaults_lines():
            print(line)
    else:
        raise PricesError(USAGE)


def main(argv: list | None = None) -> int:
    try:
        _run(list(sys.argv[1:] if argv is None else argv))
    except (PricesError, OSError, ValueError) as exc:  # ValueError: unusable provider settings
        print(f"prices: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
