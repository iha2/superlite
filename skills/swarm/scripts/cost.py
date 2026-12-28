#!/usr/bin/env python3
"""Run cost: the live host spend line, the per-agent cost table, and the host-truth overlay.

    cost.py line [RUN_DIR]     host-reported spend block; prints nothing before the host reports usage
    cost.py table [RUN_DIR]    markdown table: agent, model, wall_min, tokens, usd, with a totals row

Library: line(run_dir) -> str | None, table(run_dir) -> str, summary(run_dir) -> dict | None (host rows),
est_summary(run_dir) -> dict (estimate; source=est), apply_host(summary, kind, path) -> dict.

Host rows are `host_usage` lines in metrics.jsonl (written by capture-host-usage). USD is the host's `usd`
when present, else the live rates (prices.py) on the host token counts (labelled host+rates). The estimate
comes from `cost-rows.json` when present, else from metrics.agent_records. Both write cost-summary.json.
RUN_DIR defaults to the current checkout's run-state folder. Stdlib only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import base  # noqa: E402
import state  # noqa: E402

USD_PLACES = 4


def _round_usd(v) -> float:
    return round(float(v), USD_PLACES)


def _rows_of_event(run_dir: Path, ev: str) -> list[dict]:  # O(L)
    p = Path(run_dir) / "metrics.jsonl"
    if not p.is_file():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("ev") == ev:
            out.append(e)
    return out


def _has_usd(e: dict) -> bool:
    return isinstance(e.get("usd"), (int, float)) and not isinstance(e["usd"], bool)


def host_rows(run_dir) -> list[dict]:  # O(L)
    """Latest host_usage per agent+generation. A row with an empty agent_id is a SESSION row: it covers the whole
    session, its agents included (budget and report: the total is the larger of the session rows and the agent rows).
    A session row with a dollar total and no generation or conversation id is the host's running total (every Stop
    appends one): only the largest per host is kept, never the sum of the repeats."""
    by: dict[str, dict] = {}
    for i, e in enumerate(_rows_of_event(Path(run_dir), "host_usage")):
        agent = str(e.get("agent_id") or "")
        gen = str(e.get("generation_id") or e.get("conversation_id") or "")
        if not agent and not gen and _has_usd(e):
            key = f"|running|{_host_of(e)}"
            if key not in by or e["usd"] >= by[key]["usd"]:
                by[key] = e
            continue
        gen = gen or f"row-{i}"
        by[f"{agent}|{gen}"] = e  # later line wins
    return list(by.values())


def _host_of(e: dict) -> str:
    return str(e.get("host") or "").strip().lower()


def _provider_of(e: dict, run_dir=None) -> str:
    """The provider of a run: its snapshot's, else the settings' (agent_roles provider), else the one of the row's host."""
    import metrics
    return metrics.provider_ctx(_host_of(e), run_dir)[0]


def _rate(model, agent_type, prices: dict, host: str = "claude-code", run_dir=None):
    """(price tuple | None, model name): the model's own price (exact id through the run's provider profile, else its
    family's card), else, with no model, the agent type's family card. The key is metrics.price_of's, as in budget and report."""
    import metrics
    key = str(model or metrics.family(agent_type) or "")
    return metrics.price_of(prices, key, host, run_dir), (metrics.key_of(model) if model else key)


def _row_usd(e: dict, prices: dict, run_dir=None) -> tuple:
    """(usd | None, source, price-needed line | None, model name) for one host_usage row: the host's usd as is, else the
    live rates on its tokens, else unpriced. A row naming no model and no type is unpriced and reported (as `unknown`,
    with a PRICE NEEDED line): never another model's price, never silently $0."""
    import metrics
    host = _host_of(e) or "claude-code"
    if isinstance(e.get("usd"), (int, float)):
        return float(e["usd"]), "host", None, ""
    tok = metrics._empty()
    tok["input"] = int(e.get("input") or 0)
    tok["output"] = int(e.get("output") or 0)
    tok["cache_read"] = int(e.get("cache_read") or 0)
    tok["cache_write_5m"] = int(e.get("cache_write") or 0)
    price, mid = _rate(e.get("model"), e.get("agent_type"), prices, host, run_dir)
    if price is None and not mid:  # nothing names the model: unpriced, never guessed at another model's price
        name = "unknown"
    else:
        name = mid
    if price is not None:
        return metrics.cost_of(tok, price), "host+rates", None, name
    provider = _provider_of(e, run_dir)
    if mid:
        import prices as price_store
        need = price_store.needed_line(mid, provider)
    else:
        need = (f"PRICE NEEDED: model=unknown provider={provider}: a usage row names no model, so it is not priced at "
                "another model's price; ask the user in the chat which model it ran on (or to skip), then: "
                "superlite-cli prices set <model> input=<usd/Mtok> output=<usd/Mtok> source=<user|url>")
    return None, f"not reported by {provider}", need, name


def _headline_usd(usd, unpriced: list) -> str:
    """The dollar text of a headline: `$x`, `n/a (no price: a, b)` when nothing was priced, `partial: $x priced; unpriced: a, b`."""
    names = ", ".join(unpriced)
    if usd is None:
        return f"n/a (no price: {names})"
    return f"partial: ${usd:.4f} priced; unpriced: {names}" if unpriced else f"${usd:.4f}"


def summary(run_dir) -> dict | None:  # O(L + rates)
    """Aggregated host usage (also written to cost-summary.json), or None when the host has not reported. `usd` is the
    priced part (None when no row was priced); `unpriced_models` names the rest."""
    import metrics
    rows = host_rows(run_dir)
    if not rows:
        return None
    prices = metrics.load_prices()
    tok = metrics._empty()
    hosts: set[str] = set()
    sources: set[str] = set()
    needed: list[str] = []
    unpriced_models: set[str] = set()
    usd_total, priced = 0.0, 0
    host_session = host_agents = 0.0  # host dollars: session rows cover their agents' rows, so the larger counts
    agents: list[dict] = []
    for e in rows:
        hosts.add(str(e.get("host") or "host"))
        tok["input"] += int(e.get("input") or 0)
        tok["output"] += int(e.get("output") or 0)
        tok["cache_read"] += int(e.get("cache_read") or 0)
        tok["cache_write_5m"] += int(e.get("cache_write") or 0)
        row_usd, src, need, name = _row_usd(e, prices, run_dir)
        sources.add(src)
        if need and need not in needed:
            needed.append(need)
        if row_usd is None:
            unpriced_models.add(name)
        else:
            priced += 1
            if src == "host" and e.get("agent_id"):
                host_agents += max(0.0, row_usd)
            elif src == "host":
                host_session += max(0.0, row_usd)
            else:
                usd_total += row_usd
        if e.get("agent_id") or e.get("agent_type"):
            atok = int((e.get("input") or 0) + (e.get("output") or 0)
                       + (e.get("cache_read") or 0) + (e.get("cache_write") or 0))
            agents.append({"agent": str(e.get("agent_type") or e.get("agent_id") or "agent"),
                           "agent_id": e.get("agent_id") or "",
                           "usd": None if row_usd is None else round(row_usd, 4), "tokens": atok, "source": src})
    usd_total += max(host_session, host_agents)
    src = "host" if sources == {"host"} else ("host+rates" if any(x.startswith("host+rates") for x in sources) else "host")
    tokens = int(tok["input"] + tok["output"] + tok["cache_read"] + tok["cache_write_5m"] + tok["cache_write_1h"])
    out = {"source": src, "usd": round(usd_total, 4) if priced else None, "tokens": tokens, "turns": len(rows),
           "input": tok["input"], "output": tok["output"], "cache_read": tok["cache_read"],
           "cache_write": tok["cache_write_5m"], "host": ",".join(sorted(hosts)), "agents": agents}
    unpriced = sorted(s for s in sources if s.startswith("not reported"))
    if unpriced:
        out["unpriced"] = unpriced
        out["unpriced_models"] = sorted(unpriced_models)
        out["price_needed"] = needed
    base.write_json(Path(run_dir) / "cost-summary.json", out)
    return out


def _usd_text(usd, source) -> str:
    return f"${usd:.4f}" if usd is not None else f"n/a ({source})"


def line(run_dir) -> str | None:  # O(L + rates)
    """Host-sourced spend block (multi-line; per-agent when present), or None before the host reports."""
    s = summary(run_dir)
    if not s:
        return None
    turns = f"{s['turns']} turn" + ("" if s["turns"] == 1 else "s")
    lines = [
        f"superlite cost ({s['source']}, {s['host']}): {_headline_usd(s['usd'], s.get('unpriced_models') or [])}",
        f"  tokens {s['tokens']} | {turns}",
        f"  in {s['input']} out {s['output']} cache_r {s['cache_read']}",
    ]
    if s["agents"]:
        lines.append("  agents:")
        lines.extend(f"    {a['agent']} {_usd_text(a['usd'], a['source'])} ({a['tokens']} tok)" for a in s["agents"])
    lines.extend(s.get("price_needed") or [])
    return "\n".join(lines)


def _norm_row(r: dict) -> dict:
    out = {"agent": str(r["agent"]), "model": str(r.get("model") or ""),
            "wall_min": float(r.get("wall_min") or 0.0), "tokens": int(r.get("tokens") or 0),
            "usd": None if r.get("usd") is None else _round_usd(r["usd"])}
    if r.get("source"):
        out["source"] = str(r["source"])
    return out


def _rows_from_metrics(run_dir: Path) -> list:  # O(A + B)
    import metrics
    prices = metrics.load_prices()
    state_provider = _provider_of({}, run_dir)
    sl = Path(run_dir)
    rows = []
    for a in metrics.agent_records(run_dir):
        tok = metrics._empty()
        for s in a.get("segments") or []:
            for k in tok:
                tok[k] += (s.get("tok") or {}).get(k) or 0
        model = a.get("model") or next((s["model"] for s in a.get("segments") or [] if s.get("model")), "")
        slotted = bool(metrics._run_slot(a.get("type"), sl)[0])  # the run's snapshot names this type's slot: no legacy name fallback
        price, fam = _rate(model or metrics.type_family(a.get("type"), sl), None if slotted else a.get("type"), prices, run_dir=sl)
        fam = fam or "unknown"
        start = (a.get("start_ms") or 0) / 1000.0
        stop = (a.get("stop_ms") or a.get("start_ms") or 0) / 1000.0
        wall_min = max(0.0, (stop - start) / 60.0)
        tokens = int(tok["input"] + tok["output"] + tok["cache_read"] + tok["cache_write_5m"] + tok["cache_write_1h"])
        rows.append(_norm_row({"agent": a.get("agent") or "", "model": fam, "wall_min": round(wall_min, 4),
                               "tokens": tokens,
                               "usd": None if price is None else metrics.cost_of(tok, price),
                               "source": "" if price is not None else f"not reported by {state_provider}"}))
    return rows


def est_summary(run_dir) -> dict:  # O(R) or O(A + B)
    """Estimated run cost (source=est until apply_host overlays host truth); written to cost-summary.json."""
    run_dir = Path(run_dir)
    fixture = base.read_json(run_dir / "cost-rows.json", None)
    rows = [_norm_row(r) for r in fixture] if isinstance(fixture, list) else _rows_from_metrics(run_dir)
    unpriced = sorted({r["model"] or "unknown" for r in rows if r["usd"] is None and r["tokens"]})
    priced = [r["usd"] for r in rows if r["usd"] is not None]
    out = {"source": "est", "usd": _round_usd(sum(priced)) if priced or not unpriced else None,
           "tokens": sum(r["tokens"] for r in rows), "wall_min": round(sum(r["wall_min"] for r in rows), 4),
           "rows": rows}
    if unpriced:
        out["unpriced"] = unpriced
    base.write_json(run_dir / "cost-summary.json", out)
    return out


def table(run_dir) -> str:  # O(R)
    """Markdown table: agent | model | wall_min | tokens | usd, plus a totals row."""
    s = est_summary(run_dir)
    lines = ["| agent | model | wall_min | tokens | usd |",
             "| --- | --- | --- | --- | --- |"]
    for r in s["rows"]:
        lines.append(f"| {r['agent']} | {r['model']} | {r['wall_min']} | {r['tokens']} | {'n/a' if r['usd'] is None else r['usd']} |")
    lines.append(f"| totals |  | {s['wall_min']} | {s['tokens']} | "
                 f"{_headline_usd(s['usd'], s.get('unpriced') or []) if s.get('unpriced') else s['usd']} |")
    return "\n".join(lines) + "\n"


def _claude_total(path: Path) -> float | None:  # O(L)
    """Last cumulative total_cost_usd in a Claude stream-json log."""
    truth = None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for ln in text.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("total_cost_usd"), (int, float)):
            truth = float(e["total_cost_usd"])
    return truth


def _json_usd(path: Path) -> float | None:
    data = base.read_json(path, None)
    if isinstance(data, dict) and isinstance(data.get("usd"), (int, float)):
        return float(data["usd"])
    return None


def apply_host(summary_: dict, kind: str, path: str) -> dict:  # O(L)
    """The summary with source=host and usd from path, or unchanged (est) when the path is empty or unusable."""
    if not path or not Path(path).is_file():
        return summary_
    usd = _claude_total(Path(path)) if kind == "claude" else _json_usd(Path(path))
    if usd is None:
        return summary_
    return {**summary_, "source": "host", "usd": usd}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("line", "table") or len(argv) > 2:
        print("usage: cost.py line|table [RUN_DIR]", file=sys.stderr)
        return 2
    run_dir = Path(argv[1]) if len(argv) == 2 else state.run_dir(Path.cwd())
    if argv[0] == "table":
        sys.stdout.write(table(run_dir))
        return 0
    text = line(run_dir)
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
