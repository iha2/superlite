"""Which price a model id gets, one way for cost, budget and report: the run's provider and the price store."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def provider_ctx(host: str = "claude-code") -> tuple:
    """(provider name, profile | None, base_url | None) of the run: the settings' provider, else the host's."""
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


def price_of(prices: dict, model, host: str = "claude-code") -> tuple | None:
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
        return prices[mid]
    got = None
    if mid not in metrics.FAMILIES:
        import prices as price_store
        _, profile, burl = provider_ctx(host)
        p = price_store.price_for(mid, profile, burl)
        if p and p.get("input") is not None and p.get("output") is not None:
            got = metrics._tuple(p, 1_000_000.0, {})
    if got is None and metrics.family(mid):
        got = prices.get(metrics.family(mid))
    prices[mid] = got
    return got
