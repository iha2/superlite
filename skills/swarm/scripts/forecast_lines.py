"""Forecast helpers of the plan lint: the run provider and the PRICE NEEDED lines. Stdlib only."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _run_provider(plan_path: str) -> str:
    """The provider this run uses: the settings' provider, else the one of the plan's host (claude-code if none)."""
    import host_models
    import roles
    host = (host_models.detect_host(plan_path) or "").strip().lower()
    return roles.provider(Path.cwd(), host if host in roles.HARNESSES else "claude-code")["name"]


def _price_needed(models: list, plan_path: str = "") -> list:  # one PRICE NEEDED line per model without a price
    import prices
    import providers
    try:
        provider = _run_provider(plan_path)
    except (OSError, ValueError, KeyError, ImportError):  # bad settings are reported by their own check
        provider = providers.for_harness("claude-code")
    out = []
    for m in models:
        try:
            out.append(prices.needed_line(m, provider))
        except (OSError, ValueError, KeyError, providers.ProviderError):
            out.append(f"PRICE NEEDED: model={m}")
    return out
