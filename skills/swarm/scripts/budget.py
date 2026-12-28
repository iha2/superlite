#!/usr/bin/env python3
"""One line of run-time control: elapsed, cost so far, projected finish and cost against target and cap.

    budget.py --plan P [--dir .superlite] [--changed] [--json]

Reads `.superlite/metrics.jsonl` (via metrics.py), the ledger's checkpoints and the plan header
(`**Target-min:** 11`, optional `**Budget-usd:** 3.00`). Projection: elapsed + the longest remaining path
through unfinished tasks (predicted minutes from `schedule`, history-backed when stats exist, minus time
already spent on in-flight tasks); cost: spent + mean cost of finished tasks (else the history band mean)
per unfinished task. Soft controls only: at 70% of the cap it warns; over the cap it says to stop optional
work (extra review rounds, fix rounds beyond the first) and names the next step; when the projected time
overruns the target it names the late critical-path task. `--changed` prints only when the line differs
from the last printed one (`.superlite/budget.state`), for dispatch and lint. Always exit 0. Stdlib only.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state  # noqa: E402

WARN_AT = 0.70


def header_budget(plan) -> float | None:  # O(C)
    m = re.search(r"^\*\*Budget-usd:\*\*\s*\$?\s*(\d+(?:\.\d+)?)", plan.text, re.M)
    return float(m.group(1)) if m else None


def checkpointed(sl: Path) -> set:  # O(ledger)
    f = sl / "progress.md"
    if not f.is_file():
        return set()
    from checkpoint import LEDGER_LINE
    return {m.group(1) for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if (m := LEDGER_LINE.match(ln))}


def host_spend(sl: Path, co=None) -> dict | None:  # O(M + B + host rows)
    """The spend when the host reported dollars (host_usage rows with a numeric `usd`), else None. Host dollars are the
    actual spend of the usage they cover and are never re-estimated: a row with an agent_id covers that agent, a row with
    none is a session total and covers the whole session (so the total is the larger of the session rows and the agent
    rows: agent rows are parts of it; cost.host_rows keeps one running total per host, not each repeat). With no session row an
    agent's row without dollars is priced from its tokens and model (the live price lookup) and stands in for that agent's
    transcript estimate; one with no price is `unpriced` unless the transcript can estimate that agent. The coordinator and the agents
    without a host row are estimated from the transcripts (priced part only; `unpriced` names the models with no price). A session row's
    remainder over the agent rows is shown as the coordinator. When agents ran (agent records) but the host reported no
    agent row, the split is unknown: `coordinator` and `agents` are None and only the total is kept."""
    import cost
    import metrics
    every = cost.host_rows(sl)
    rows = [e for e in every if cost._has_usd(e)]
    if not rows:
        return None
    session = sum(max(0.0, e["usd"]) for e in rows if not e.get("agent_id"))
    by_agent: dict[str, float] = {}
    for e in rows:
        if e.get("agent_id"):
            by_agent[str(e["agent_id"])] = by_agent.get(str(e["agent_id"]), 0.0) + max(0.0, e["usd"])
    reported = sum(by_agent.values())
    if any(not e.get("agent_id") for e in rows):  # a session total covers everything (token-only rows too): nothing is left to estimate
        total = max(session, reported)
        split = bool(by_agent) or not metrics.agent_records(Path(sl))  # no agent row for agents that ran: nobody can say who spent it
        return {"total": total, "coordinator": total - reported if split else None, "agents": reported if split else None,
                "unpriced": [], "agents_unpriced": False, "session": True}
    prices = metrics.load_prices()
    est, agent_miss = 0.0, set()
    recs = {str(a["agent"]): a for a in metrics.agent_records(Path(sl))}
    for e in every:  # an agent's host row without dollars: its tokens at the model's price, once, in place of its transcript
        aid = str(e.get("agent_id") or "")
        if not aid or cost._has_usd(e) or not any(isinstance(e.get(k), (int, float)) and e[k] > 0
                                                  for k in ("input", "output", "cache_read", "cache_write")):
            continue
        usd, _src, _need, name = cost._row_usd(e, prices, sl)
        if usd is not None:
            by_agent[aid] = by_agent.get(aid, 0.0) + usd
        elif aid not in recs:  # no transcript to fall back on: the row's own model is the one with no price
            agent_miss.add(name)
    reported = sum(by_agent.values())
    for a in recs.values():
        if str(a["agent"]) in by_agent:
            continue
        for sg in a["segments"]:
            got, miss = metrics.spend(sg["tok"], prices, metrics.model_of(sg, a, sl), sl)
            est += got or 0.0
            if miss:
                agent_miss.add(miss)
    co = co if co is not None else metrics.coordinator_record(sl)
    co_usd = co["cost_usd"] if co else 0.0
    return {"total": reported + est + co_usd, "coordinator": co_usd, "agents": reported + est,
            "unpriced": sorted(agent_miss | set((co or {}).get("unpriced") or [])), "agents_unpriced": bool(agent_miss), "session": False}


def compute(plan_path, sl_dir=state.DIR_NAME, now=None) -> dict:  # O(M + B + n*(n + e))
    import history
    import metrics
    import plan_tools as pt
    sl = Path(sl_dir)
    plan = pt.Plan.load(str(plan_path))
    rows = metrics.task_records(sl, plan_path)
    agents = metrics.agent_records(sl)
    starts = [a["first_abs"] if a.get("first_abs") else a["start_ms"] / 1000.0 for a in agents if a.get("first_abs") or a["start_ms"]]
    now = now if now is not None else time.time()
    elapsed = max(0.0, now - min(starts)) if starts else 0.0
    co = metrics.coordinator_record(sl)
    agents_usd, agents_miss = metrics.agents_spend(sl)
    co_usd = co["cost_usd"] if co else 0.0
    spent = agents_usd + co_usd  # coordinator + agents: the priced part
    unpriced = sorted(set(agents_miss) | set((co or {}).get("unpriced") or []))
    for r in rows:
        unpriced = sorted(set(unpriced) | set(r.get("unpriced") or []))
    hs = host_spend(sl, co)
    if hs:  # host-reported dollars are the actual for the usage they cover: estimate only the rest
        agents_usd, co_usd, spent, unpriced = hs["agents"], hs["coordinator"], hs["total"], hs["unpriced"]  # the split may be None
    args = pt.build_parser().parse_args(["schedule", "--plan", str(plan_path)])
    rep = pt.schedule_report(plan, args)
    graph, pred = rep["graph"], dict(rep["times"])
    stats = history.project_stats(sl)
    done = checkpointed(sl) | {r["task"] for r in rows if r["status"] in ("DONE", "DONE_WITH_CONCERNS") and r["complete"]}
    inflight = {r["task"]: r for r in rows if r["task"] not in done and r["start_s"] is not None}
    flags = history.predicted_flags(plan)
    for t, f in flags.items():  # history-backed minutes where a band has enough samples
        task = plan.by_id.get(t)
        if not task:
            continue
        ft = task.explicit_features
        b = (stats.get("bands") or {}).get(history.band_of(ft.get("kind", "design"), ft.get("loc"), ft.get("tests")))
        if b and b.get("n", 0) >= 5 and b.get("mean_s"):
            pred[t] = b["mean_s"] / 60.0
    first0 = min((r["start_s"] for r in rows if r["start_s"] is not None), default=0.0)
    rem: dict[str, float] = {}  # remaining minutes of each unfinished task
    for t in graph:
        if t in done:
            continue
        spent_min = ((elapsed - (inflight[t]["start_s"] - first0)) / 60.0) if t in inflight else 0.0
        rem[t] = max(0.1, pred.get(t, 0.0) - max(0.0, spent_min))
    best: dict[str, tuple] = {}  # longest remaining path ending at t: (minutes, path)

    def path(t):  # O(deg) memoized
        if t not in best:
            ds = [path(d) for d in graph.get(t, []) if d in rem]
            top = max(ds, default=(0.0, []))
            best[t] = (top[0] + rem[t], top[1] + [t])
        return best[t]

    crit = max((path(t) for t in rem), default=(0.0, []))
    projected = elapsed / 60.0 + crit[0]
    finished_cost = [r["cost_usd"] for r in rows if r["task"] in done and r["cost_usd"]]
    history_mean = None
    if finished_cost:
        per_task = sum(finished_cost) / len(finished_cost)
    else:
        per_task = history_mean = (stats.get("tiers") or {}).get("sonnet", {}).get("mean_cost")
    left = [t for t in rem if t not in inflight]
    proj_cost = spent + (per_task or 0.0) * len(left) if per_task is not None or not left else None
    if unpriced:  # the priced spend is a floor: a projection on top of it would claim a total nobody measured
        proj_cost = None
    from_history = history_mean is not None and bool(left) and proj_cost is not None
    provider = metrics.provider_ctx(sl_dir=sl)[0] if unpriced else ""
    import prices as price_store
    target, cap = plan.header_target(), header_budget(plan)
    rnd = lambda v: None if v is None else round(v, 3)  # noqa: E731
    out = {"coordinator_usd": rnd(co_usd), "agents_usd": rnd(agents_usd), "coordinator": co,
           "elapsed_min": round(elapsed / 60.0, 1), "cost_usd": round(spent, 3), "projected_min": round(projected, 1),
           "projected_usd": None if proj_cost is None else round(proj_cost, 3), "target_min": target, "cap_usd": cap,
           "late_path": crit[1], "done": len(done), "remaining": len(rem), "stats": f"n={stats.get('rows', 0)}",
           "unpriced": unpriced, "price_needed": [price_store.needed_line(m, provider) for m in unpriced],
           "projection_basis": "history means" if from_history else None}
    out["pct_cap"] = round(max(spent, proj_cost or 0.0) / cap, 3) if cap else None
    out["state"] = ("over" if cap and spent > cap else "unenforceable" if unpriced
                    else "warn" if cap and (proj_cost or spent) >= WARN_AT * cap else "ok")
    out["hint"] = None
    if co and co["turns"] >= 30 and co["context_median"] >= 60_000 and spent and co_usd is not None and co_usd / spent >= 0.4:
        out["hint"] = (f"HINT: the coordinator is {100 * co_usd / spent:.0f}% of the cost ({co['turns']} turns, median context "
                       f"{co['context_median'] // 1000}k): fewer, larger turns (batch dispatches, no polling) cut it")
    out["late"] = bool(target and projected > target + 1e-9)
    return out


def line(b: dict) -> str:
    cap_txt = " of $%g cap" % b["cap_usd"] if b["cap_usd"] else ""
    unp = bool(b.get("unpriced"))
    if unp:  # an unpriced run has no real total: never print $0.00 or a percentage of the cap
        part = lambda v: f"partial: ${v:.2f} priced" if v else "n/a"
        co_t, ag_t, tot_t = part(b["coordinator_usd"]), part(b["agents_usd"]), part(b["cost_usd"])
    elif b["coordinator_usd"] is None or b["agents_usd"] is None:  # the host gave one session total: who spent it is unknown
        co_t = ag_t = "n/a: split unknown"
        tot_t = f"${b['cost_usd']:.2f}"
    else:
        co_t, ag_t, tot_t = (f"${b['coordinator_usd']:.2f}", f"${b['agents_usd']:.2f}", f"${b['cost_usd']:.2f}")
    s = (f"budget: coordinator {co_t} | agents {ag_t} | total {tot_t}{cap_txt}, "
         f"elapsed {b['elapsed_min']} min, projected finish {b['projected_min']} min")
    if b["target_min"] is not None:
        s += f" (target {b['target_min']:g}, {b['projected_min'] - b['target_min']:+.1f})"
    if b["projected_usd"] is not None and not unp:
        s += f", projected cost ${b['projected_usd']:.2f}"
        if b.get("projection_basis"):
            s += f" (projection uses {b['projection_basis']})"
    if b["cap_usd"] and not unp and b.get("state") != "unenforceable":
        s += f" ({100 * (b['pct_cap'] or 0):.0f}% of cap)"
    s += f" [stats {b['stats']}]"
    if b.get("hint"):
        s += " " + b["hint"]
    if b["state"] == "warn":
        s += " WARN: 70% of the cap reached"
    if b["state"] == "over":
        s += (" OVER CAP: start no optional work (extra review rounds, fix rounds beyond the first); "
              "finish the tasks in flight, checkpoint them, run finish")
    if b["late"] and b["late_path"]:
        s += f" LATE: critical path {' -> '.join(b['late_path'])}"
    if b.get("unpriced"):
        names = ", ".join(b["unpriced"])
        s += f" Budget-usd cap cannot be enforced: no price for {names}" if b["cap_usd"] else f" cost is a floor: no price for {names}"
        s += "".join("\n" + x for x in b.get("price_needed") or [])
    return s


def maybe_print(plan_path, sl_dir=state.DIR_NAME) -> None:  # O(compute)
    """For dispatch and lint: print the line only when it changed since the last time."""
    if not (Path(sl_dir) / "metrics.jsonl").is_file():  # nothing measured yet: nothing to say
        return
    import planfile
    import predict
    try:  # a missing metrics file or plan never breaks the caller
        text = line(compute(plan_path, sl_dir))
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, planfile.PlanError, predict.PredictError):
        return
    st = Path(sl_dir) / "budget.state"
    key = re.sub(r"elapsed [\d.]+ min|projected finish [\d.]+ min|, [+-][\d.]+\)", "", text)  # clock drift alone is not a change
    try:
        if st.is_file() and st.read_text(encoding="utf-8") == key:
            return
        st.parent.mkdir(parents=True, exist_ok=True)
        st.write_text(key, encoding="utf-8")
    except OSError:
        pass
    print(text)


def main(argv=None):  # O(compute)
    ap = argparse.ArgumentParser(description=__doc__.split(chr(10))[0])
    ap.add_argument("--plan", required=True)
    ap.add_argument("--dir", default=state.DIR_NAME)
    ap.add_argument("--changed", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.changed:
        maybe_print(a.plan, a.dir)
        return 0
    b = compute(a.plan, a.dir)
    print(json.dumps(b) if a.json else line(b))
    return 0


if __name__ == "__main__":
    sys.exit(main())
