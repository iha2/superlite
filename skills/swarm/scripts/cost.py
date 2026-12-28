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
import host_spend  # noqa: E402
import state  # noqa: E402

USD_PLACES = 4


def _round_usd(v) -> float:
    return round(float(v), USD_PLACES)


def host_rows(run_dir) -> list[dict]:  # O(L)
    """Latest host_usage per agent+generation (host_spend.kept_rows): a session row (empty agent_id) covers its agents."""
    return host_spend.host_rows(run_dir)


_has_usd = host_spend.has_usd
_host_of = host_spend.host_of
_provider_of = host_spend.provider_of
_rate = host_spend.rate
_row_usd = host_spend.row_usd


def _headline_usd(usd, unpriced: list) -> str:
    """The dollar text of a headline: `$x`, `n/a (no price: a, b)` when nothing was priced, `partial: $x priced; unpriced: a, b`."""
    names = ", ".join(unpriced)
    if usd is None:
        return f"n/a (no price: {names})"
    return f"partial: ${usd:.4f} priced; unpriced: {names}" if unpriced else f"${usd:.4f}"


def summary(run_dir) -> dict | None:  # O(L + rates)
    """Aggregated host usage (also written to cost-summary.json), or None when the host has not reported. The dollars are
    host_spend.compute's (the same accounting as budget and report, transcript estimates included for what the host did
    not report, source host+est): `usd` is the priced part (None when nothing was priced); `unpriced_models` names the rest."""
    r = host_spend.compute(run_dir)
    if r is None:
        return None
    tok = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    agents: list[dict] = []
    for x in r["rows"]:
        e = x["e"]
        for k in tok:
            tok[k] += int(e.get(k) or 0)
        if e.get("agent_id") or e.get("agent_type"):
            atok = int((e.get("input") or 0) + (e.get("output") or 0) + (e.get("cache_read") or 0) + (e.get("cache_write") or 0))
            agents.append({"agent": str(e.get("agent_type") or e.get("agent_id") or "agent"), "agent_id": e.get("agent_id") or "",
                           "usd": None if x["usd"] is None else round(x["usd"], 4), "tokens": atok, "source": x["src"]})
    open_ = [x for x in r["rows"] if x["live"] and x["usd"] is None and x["covered"] is None]
    src = r["source"]
    out = {"source": src, "usd": round(r["total"], 4) if r["priced"] else None, "tokens": sum(tok.values()),
           "turns": len(r["rows"]), "input": tok["input"], "output": tok["output"], "cache_read": tok["cache_read"],
           "cache_write": tok["cache_write"], "host": ",".join(sorted({str(x["e"].get("host") or "host") for x in r["rows"]})),
           "agents": agents}
    if open_ or r["unpriced"]:
        rest = [m for m in r["unpriced"] if m not in {x["name"] for x in open_}]  # gaps, transcript models with no price
        provider = host_spend.provider_of(r["rows"][0]["e"], run_dir) if any(not host_spend.is_gap(m) for m in rest) else ""
        out["unpriced"] = sorted({x["src"] for x in open_} | ({"not reported by the host"} if r["gaps"] else set())
                                 | ({"no price"} if any(not host_spend.is_gap(m) for m in rest) else set()))
        out["unpriced_models"] = sorted(r["unpriced"])
        out["price_needed"] = list(dict.fromkeys([x["need"] for x in open_ if x["need"]] + host_spend.needed_lines(rest, provider)))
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
        price, fam = _rate(model or metrics.type_family(a.get("type"), sl, exact=True), None if slotted else a.get("type"), prices, run_dir=sl)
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
