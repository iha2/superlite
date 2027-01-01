"""Forecast helpers of the plan lint: the run provider, the price context and the PRICE NEEDED lines. Stdlib only."""
from __future__ import annotations

import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _harness(plan_path: str, host: str = "") -> str:
    """The harness of `host`, else of the plan's host (claude-code when neither names one)."""
    import host_models
    import roles
    host = (host_models.detect_host(plan_path or None, host or None) or "").strip().lower()
    return host if host in roles.HARNESSES else "claude-code"


def _run_setting(plan_path: str, host: str = "", skip: tuple = ()) -> dict:
    """The effective provider setting (roles.provider) of this run: the settings' provider, else the plan host's.
    `skip`: settings layers (env, project, global) that are not read."""
    import roles
    return roles.provider(Path.cwd(), _harness(plan_path, host), _skip=skip)


def _run_provider(plan_path: str) -> str:
    """The provider this run uses: the settings' provider, else the one of the plan's host (claude-code if none)."""
    return _run_setting(plan_path)["name"]


def run_context(plan_path: str = "", host: str = "", skip: tuple = ()) -> dict:
    """{name, profile, base_url, days, harness} for price lookups: the loaded provider profile (api_key_env as set, with
    `api_key_explicit` when base_url and api_key_env both came from the global settings or the environment), the effective base_url and the recheck
    interval. Raises OSError, ValueError, KeyError or ProviderError when the settings are unusable."""
    import providers
    import roles
    setting = _run_setting(plan_path, host, skip)
    profile = dict(providers.load(setting["name"]))
    profile["api_key_env"] = setting["api_key_env"]
    profile["api_key_explicit"] = roles.key_explicit(setting)  # base_url and api_key_env both global or env
    return {"name": setting["name"], "profile": profile, "base_url": setting["base_url"],
            "days": setting["recheck_days"], "harness": _harness(plan_path, host)}


def exec_model(ctx: dict, name: str) -> str | None:
    """The model id a role's override runs a routing tier's tasks on (implement.standard.model=opus), else None.
    Only a configured model counts; the tier (`name`) still fixes the timing."""
    import roles
    import routing
    try:
        r = roles.resolve(routing.tier_slot(name), Path.cwd(), ctx.get("harness") or "claude-code")
    except (OSError, ValueError, ImportError):  # RolesError is a ValueError
        return None
    if (r.get("sources") or {}).get("model", "default") == "default" or not r.get("model_id"):
        return None
    return r["model_id"]


def model_id(ctx: dict, name: str) -> str:
    """The real model id of a size or tier alias under the run's provider (anthropic keeps its aliases)."""
    import providers
    try:
        return providers.model_id(ctx["profile"], name, ctx["base_url"])
    except providers.ProviderError:
        return name


def _skipped(model: str) -> bool:
    import prices
    return bool(getattr(prices, "skipped", lambda m: False)(model))


def _unpriced_text(models: list) -> str:
    """The lint's words for models without a price: skipped ones read `forecast skipped by user`."""
    todo = [m for m in models if not _skipped(m)]
    done = [m for m in models if _skipped(m)]
    parts = ([f"forecast unavailable (no price for: {', '.join(todo)})"] if todo else [])
    parts += [f"forecast skipped by user ({', '.join(done)})"] if done else []
    return ", ".join(parts)


def _price_needed(models: list, plan_path: str = "") -> list:  # one PRICE NEEDED line per model without a price
    import prices
    import providers
    try:
        ctx = run_context(plan_path)
        provider = ctx["name"]
    except (OSError, ValueError, KeyError, ImportError):  # bad settings are reported by their own check
        ctx, provider = None, providers.for_harness("claude-code")
    out = []
    for m in models:
        try:
            real = model_id(ctx, m) if ctx else m  # the line names the real model id, never a size alias
            if _skipped(real):
                out.append(f"PRICE SKIPPED: model={real}: forecast skipped by user (superlite-cli prices show {shlex.quote(real)})")
            else:
                out.append(prices.needed_line(real, provider))
        except (OSError, ValueError, KeyError, providers.ProviderError):
            out.append(f"PRICE NEEDED: model={m}")
    return out
