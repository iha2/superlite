"""Which price a model id gets, one way for cost, budget and report: the run's provider and the price store."""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


_REC: dict | None = None  # while record_used is open: {"cards": {id: (rate card, {model: price row})}, "used": {...}}


@contextmanager
def record_used():
    """Collect the prices price_of answers with, as it answers; the yielded function lists them (one row per model and
    rate): {model, input, output, cache_read, cache_write, cache_write_1h, date, checked, source, estimated}. The rates
    are the billed ones (USD per Mtok). `date` is the day the price was set (or its list read), None for a superlite.json
    price (or one it changes) and a built-in local model, which carry no date."""
    global _REC
    outer, _REC = _REC, {"cards": {}, "used": {}}
    used = _REC["used"]
    try:
        yield lambda: [used[k] for k in sorted(used)]
    finally:
        _REC = outer


def card(cfg: dict, per: float, mult: dict) -> dict:
    """The rate card {model: price tuple} of the priced models in cfg; while recording, their price rows are kept with it."""
    import metrics
    rows = {n: m for n, m in (cfg.get("models") or {}).items() if "input" in m and "output" in m}
    out = {n: metrics._tuple(m, per, mult) for n, m in rows.items()}
    if _REC is not None:
        _REC["cards"][id(out)] = (out, dict(rows))  # the card itself too: its id stays its own
    return out


def _note(prices: dict, mid: str, got) -> None:
    """Record the answer price_of gives for mid, with the row it came from: the model's own, else its family's."""
    if _REC is None or got is None:
        return
    import metrics
    rows = _REC["cards"].setdefault(id(prices), (prices, {}))[1]
    name = mid if mid in rows else metrics.family(mid) or mid
    row = rows.get(name) or {}
    source = row.get("source")
    pi, po, w5, w1, pr = (round(x * 1_000_000, 6) for x in got)
    _REC["used"][(name, got)] = {
        "model": name, "input": pi, "output": po, "cache_read": pr, "cache_write": w5, "cache_write_1h": w1,
        "date": None if source in ("project", "local") else row.get("date"), "checked": row.get("checked"),
        "source": source, "estimated": bool(row.get("estimated"))}


def _current_ctx(host: str) -> tuple:
    import providers
    try:
        import roles
        prov = roles.provider(Path.cwd(), host if host in roles.HARNESSES else "claude-code")
        profile = dict(providers.load(prov["name"]))
        profile["api_key_env"] = prov.get("api_key_env")  # the configured key and its source flag, as run_context
        profile["api_key_explicit"] = roles.key_explicit(prov)
        return prov["name"], profile, prov.get("base_url")
    except (ImportError, ValueError, OSError):
        return providers.for_harness(host), None, None


def provider_ctx(host: str = "claude-code", sl_dir=None) -> tuple:
    """(provider name, profile | None, base_url | None) of the run: the provider and base_url its agent-roles snapshot
    recorded (`provider`: {name, base_url}; sl_dir names the run folder, else the current run's), else the current
    settings' provider, else the host's. A measured run is priced as it ran, never with the current cwd's provider."""
    import providers
    import metrics
    rec = (metrics._run_roles(sl_dir) or {}).get("provider")
    name = rec.get("name") if isinstance(rec, dict) else None
    if not isinstance(name, str) or not name:
        return _current_ctx(host)
    burl = rec.get("base_url") if isinstance(rec.get("base_url"), str) and rec.get("base_url") else None
    cur = _current_ctx(host)
    if cur[0] == name and cur[1] is not None and (cur[2] or None) == burl:
        return cur  # the same provider as now: keep the configured key
    try:
        return name, dict(providers.load(name)), burl
    except (ValueError, OSError):
        return cur


def price_of(prices: dict, model, host: str = "claude-code", sl_dir=None) -> tuple | None:
    """The price tuple of a model id or family name, else None (unpriced). Keyed one way for cost, budget and report:
    a family name (haiku/sonnet/opus) from the rate card; any other id (an exact claude-* id or another provider's
    model) from the price store with the run's provider profile and base_url, then, for a Claude id, its family's card.
    A model with no family and no price of its own is never charged another model's price. Lookups are remembered in
    `prices` under the model id."""
    import metrics
    mid = str(model or "")
    if not mid:
        return None
    if mid in prices:
        _note(prices, mid, prices[mid])
        return prices[mid]
    got = None
    if mid not in metrics.FAMILIES:
        import prices as price_store
        _, profile, burl = provider_ctx(host, sl_dir)
        p = price_store.price_for(mid, profile, burl)
        if p and p.get("input") is not None and p.get("output") is not None:
            got = metrics._tuple(p, 1_000_000.0, {})
            if _REC is not None:
                _REC["cards"].setdefault(id(prices), (prices, {}))[1][mid] = p
    if got is None and metrics.family(mid):
        got = prices.get(metrics.family(mid))
    prices[mid] = got
    _note(prices, mid, got)
    return got
