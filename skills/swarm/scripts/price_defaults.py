"""What `superlite-cli prices defaults [--plan PLAN] [--host HOST]` prints: the instructions to look up the missing
prices of the default and configured models and to check the old ones. The session-start hook injects them. Never fetches. Stdlib only."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_specs  # noqa: E402
import forecast_lines  # noqa: E402
import prices  # noqa: E402
import providers  # noqa: E402
import roles  # noqa: E402

_LOOKUP = ("search the web for the provider's own official pricing page and read the current standard USD price per million "
           "tokens (an alias such as sonnet means the newest model of that family)")
_SET = ("superlite-cli prices set '<model>' input=<n> output=<n> [cache_read=<n>] [cache_write=<n>] [cache_write_1h=<n>] "
        "source=<url of that page>")
_NEVER = ("Never use a price from memory or a third-party page; if the official price cannot be read, set nothing, say so in "
          "one line and carry on.")
# a configured id is put into the session and into a command to run: anything but a plain model id is left out
_PLAIN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,119}")


def _stale(model: str, days: int) -> str | None:
    """`model (in/out[, given cache rates], set DATE, source SOURCE)` of a remembered price older than `days`,
    else None. A local, skipped or project price is never stale."""
    row = prices._read("model-prices.json").get(model)
    if not isinstance(row, dict) or row.get("local") or prices._project(model) or prices.skipped(model) or not prices.due(model, days):
        return None
    try:
        pair = prices._pair(row) + "".join(f", {k} {v:g}" for k, v in prices._explicit(row).items())
    except (KeyError, TypeError, ValueError):
        pair = "?"
    return f"{model} ({pair}, set {row.get('date', '?')}, source {row.get('source', '?')})"


def _layers() -> list:
    """[(origin, path)] of the settings files, highest priority first."""
    env = os.environ.get(roles.ENV, "").strip()
    return ([("env", Path(env))] if env else []) + [("project", roles.project_path(Path.cwd())),
                                                    ("global", agent_specs.preferences_path())]


def _unreadable() -> tuple:
    """The layers whose file is there but is no json object: left out, so the readable ones still count."""
    out = []
    for origin, path in _layers():
        try:
            roles._read(path, origin)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            out.append(origin)
    return tuple(out)


def _file_models(path: Path) -> dict:
    """{slot: model as written} of one settings file; a file or slot that cannot be read gives nothing."""
    try:
        agents = roles._read(path, str(path)).get("agents")
    except (OSError, ValueError):  # RolesError is a ValueError
        return {}
    out = {}
    for key, fields in (agents.items() if isinstance(agents, dict) else ()):
        try:
            slot = roles.normalise_slot(key)
        except roles.RolesError:
            continue
        if isinstance(fields, dict) and "model" in fields:
            out[slot] = fields["model"]
    return out


def _configured(profile: dict, base_url: str | None) -> list:
    """The model ids set for the agent roles (env over project over global). Reads each role's model on its own, not
    through roles.resolve, which refuses every role when one has a bad field. A bad model is left out: `agent_roles
    check` and the build report it."""
    found: dict = {}
    for _origin, path in _layers():
        found = {**_file_models(path), **found}  # the higher layer, read first, wins
    out = []
    for slot in (s for s in roles.SLOTS if s in found):
        try:
            roles._check_value("settings", slot, "model", found[slot])
            out.append(providers.model_id(profile, found[slot], base_url))
        except ValueError:  # RolesError and ProviderError are ValueErrors
            continue
    return [m for m in out if _PLAIN_ID.fullmatch(m)]


def lines(plan: str = "", host: str = "") -> list:
    """The instructions for the default models of the run's provider and the models set for its agent roles (`host`, else the plan's host, else claude-code):
    PRICE DEFAULTS looks up missing prices, PRICE CHECK compares the ones older than the recheck interval with the official page. Never fetches: a provider with a live price list
    needs neither, and a skipped model is left alone."""
    broken = _unreadable()
    ctx = forecast_lines.run_context(plan, host, broken)
    profile = ctx["profile"]
    if profile.get("price_list_url"):
        return []
    defaults = [providers.model_id(profile, size, ctx["base_url"]) for size in ("small", "mid", "large")]
    models = list(dict.fromkeys(defaults + _configured(profile, ctx["base_url"])))
    out = []
    todo = [m for m in models if not prices.skipped(m) and prices.price_for(m) is None]
    if todo:
        out.append(f"PRICE DEFAULTS: provider={ctx['name']} models={','.join(todo)}: no price is set for these models. "
                   f"Before the first plan or build, without asking the user, {_LOOKUP}. For each model run: {_SET}. "
                   f"Then tell the user the prices and the source in one line. {_NEVER}")
    old = [text for text in (_stale(m, ctx["days"]) for m in models) if text]
    if old:
        out.append(f"PRICE CHECK: provider={ctx['name']} models={'; '.join(old)}: these prices are older than {ctx['days']} days. "
                   f"Before the first plan or build, {_LOOKUP}, cache rates included. Unchanged: run superlite-cli prices "
                   "confirm '<model>' (it only marks the price as checked) and say nothing. Changed: tell the user the old price, the "
                   "new price and the source, then go by superlite-cli orchestrator status. Human, or not set: ask whether to "
                   "update; on a yes run the set command, on a no superlite-cli prices skip '<model>'. AI: do not ask; a price "
                   "whose source is a url: run the set command; a price from any other source is the user's own: keep it and "
                   f"run superlite-cli prices skip '<model>'. Set command, with every rate the page gives: {_SET}. {_NEVER}")
    if broken and out:  # the provider may have been named there
        out[-1] += (f" Also tell the user in one line: the {' and '.join(broken)} agent settings file is not valid json and was "
                    "left out, so the provider and models above may not be the ones they set.")
    return out


def options(args: list) -> dict:
    """{plan, host} of the command's arguments; ValueError on anything else."""
    out = {}
    rest = list(args)
    while rest:
        flag = rest.pop(0)
        if flag not in ("--plan", "--host") or not rest:
            raise ValueError("defaults takes only --plan PLAN and --host HOST")
        out[flag[2:]] = rest.pop(0)
    if out.get("plan") and not Path(out["plan"]).is_file():
        raise ValueError(f"no plan at {out['plan']}")
    return out
