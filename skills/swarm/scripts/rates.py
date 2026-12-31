"""Which price a model id gets, one way for cost, budget and report: the run's provider and the price store."""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


_USED: dict | None = None  # {model id: (host, run folder)} of the lookups while record_used is open


@contextmanager
def record_used():
    """Collect the models price_of is asked about; the yielded function lists their price rows (used_rows)."""
    global _USED
    outer, _USED = _USED, {}
    used = _USED
    try:
        yield lambda: used_rows(used)
    finally:
        _USED = outer


def _stored(mid: str, host: str, sl_dir) -> tuple:
    """(name, stored price row | None) behind price_of's answer: the model's own price, else its family's."""
    import metrics
    import prices as price_store
    if mid not in metrics.FAMILIES:
        _, profile, burl = provider_ctx(host, sl_dir)
        row = price_store.price_for(mid, profile, burl)
        if row:
            return mid, row
    fam = metrics.family(mid)
    return (fam, _overlaid(fam, price_store.price_for(fam))) if fam else (mid, None)


def _overlaid(fam: str, row):
    """A family's row with the rates superlite.json changes on it, as the rate card has them (apply_project_prices)."""
    import project_config
    if not row or row.get("source") == "project":
        return row
    card = project_config.apply_project_prices({"models": {fam: row}}, Path(".").resolve())["models"][fam]
    return dict(card, source=f"project over {row.get('source')}", undated=True) if card.get("source") == "project" else row


def used_rows(used: dict) -> list:
    """[{model, input, output, date, checked, source, estimated}] of the priced models, by name: `date` is the day the price was
    set (or its list read), None for a superlite.json price (or one
    it changes) and a built-in local model, which carry no date."""
    out = {}
    for mid, (host, sl_dir) in used.items():
        name, row = _stored(mid, host, sl_dir)
        if row and row.get("input") is not None and row.get("output") is not None:
            out[name] = {"model": name, "input": row["input"], "output": row["output"], "source": row.get("source"),
                         "date": None if row.get("undated") or row.get("source") in ("project", "local") else row.get("date"),
                         "checked": row.get("checked"), "estimated": bool(row.get("estimated"))}
    return [out[k] for k in sorted(out)]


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
    if _USED is not None:
        _USED[mid] = (host, sl_dir)
    if mid in prices:
        return prices[mid]
    got = None
    if mid not in metrics.FAMILIES:
        import prices as price_store
        _, profile, burl = provider_ctx(host, sl_dir)
        p = price_store.price_for(mid, profile, burl)
        if p and p.get("input") is not None and p.get("output") is not None:
            got = metrics._tuple(p, 1_000_000.0, {})
    if got is None and metrics.family(mid):
        got = prices.get(metrics.family(mid))
    prices[mid] = got
    return got
