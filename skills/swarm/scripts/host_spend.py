#!/usr/bin/env python3
"""The one accounting of the host's `host_usage` rows in metrics.jsonl: what a run spent, as the host reports it.

cost.py (the live line), budget.py (the cap) and report.py (the finish report) all call `compute`, so they agree.

    compute(run_dir, co=None, estimate=True) -> dict | None     None when the host reported no usage row

Rules (criteria: actual cost is what the host reports; unknown cost is never shown or budgeted as $0):
- A SESSION is one host session: key host + session_id, else host + conversation_id, else host. A session row has an
  empty agent_id. Its dollar total (`usd`) is cumulative (the host's running total_cost_usd) when the row has no
  generation_id: the largest per session counts, never the sum of the repeats. A session row WITH a generation_id is that
  generation's dollars: the latest per generation counts and the generations add up. Different sessions add up.
- A session total covers every agent of its session (an agent row attaches to the session of the same key; a row with no
  ids attaches to a session of its host, a row with an unknown id to one of its host with no ids): agent rows then inform the split, and the host dollars of the agent
  rows can only raise the total (it is the larger of the session total and them); the token-only rows of that session are
  never added to it and neither priced nor unpriced.
- Outside a session total an agent row with `usd` is actual; one with only tokens is priced through the run's provider
  (metrics.price_of) or listed in `unpriced` by model, always, whatever the transcripts say. A session-level token-only
  row is priced the same way and stands for the coordinator.
- With no session total (and estimate=True) the agents without any host row are estimated from their transcripts and the
  coordinator too (unless a session-level host row stands for it): priced part only, the models with no price in `unpriced`.
- A session with agent rows but no session total, no session-level row and no coordinator transcript has an unknown
  coordinator share: `coordinator (<host> session)` is listed in `unpriced` (never $0).
- Agents with a transcript, no host row and no session total of their own session (the transcript path names the session;
  a resumed run) are estimated from it even when another session has a total, and that session's coordinator share is
  listed as a `coordinator (<host> session)` gap; one whose path names no session counts the same once several sessions
  report (a lone session total covers it).
- When a session total covers agents that ran but the host gave no agent row, the split is unknown: `agents` and
  `coordinator` are None and only `total` is kept. Nothing is counted twice. Stdlib only.
"""
from __future__ import annotations

import json
from pathlib import Path

TOKEN_KEYS = ("input", "output", "cache_read", "cache_write")


def has_usd(e: dict) -> bool:
    return isinstance(e.get("usd"), (int, float)) and not isinstance(e["usd"], bool)


def host_of(e: dict) -> str:
    return str(e.get("host") or "").strip().lower()


def session_id_of(e: dict) -> str:
    return str(e.get("session_id") or e.get("conversation_id") or "")


def session_key(e: dict) -> str:
    return f"{host_of(e)}|{session_id_of(e)}"


def _has_tokens(e: dict) -> bool:
    return any(isinstance(e.get(k), (int, float)) and e[k] > 0 for k in TOKEN_KEYS)


def read_events(run_dir, ev: str = "host_usage") -> list[dict]:  # O(L)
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


def kept_rows(run_dir) -> list[tuple]:  # O(L)
    """(line index, row) of the latest host_usage per agent+generation, in file order. A session row (empty agent_id) with
    dollars and no generation_id is the host's cumulative running total: only the largest per session is kept."""
    by: dict[str, tuple] = {}
    for i, e in enumerate(read_events(run_dir)):
        agent = str(e.get("agent_id") or "")
        gen = str(e.get("generation_id") or "")
        if not agent and not gen and has_usd(e):
            key = f"|cumulative|{session_key(e)}"
            if key not in by or e["usd"] >= by[key][1]["usd"]:
                by[key] = (i, e)
            continue
        by[f"{session_key(e)}|{agent}|{gen or e.get('conversation_id') or f'row-{i}'}"] = (i, e)  # later line wins, per session
    return sorted(by.values(), key=lambda x: x[0])


def host_rows(run_dir) -> list[dict]:  # O(L)
    return [e for _, e in kept_rows(run_dir)]


def provider_of(e: dict, run_dir=None) -> str:
    """The provider of a run: its snapshot's, else the settings' (agent_roles provider), else the one of the row's host."""
    import metrics
    return metrics.provider_ctx(host_of(e), run_dir)[0]


def rate(model, agent_type, prices: dict, host: str = "claude-code", run_dir=None):
    """(price tuple | None, model name): the model's own price (exact id through the run's provider profile, else its
    family's card), else, with no model, the agent type's family card. The key is metrics.price_of's."""
    import metrics
    key = str(model or metrics.family(agent_type) or "")
    return metrics.price_of(prices, key, host, run_dir), (metrics.key_of(model) if model else key)


def row_usd(e: dict, prices: dict, run_dir=None) -> tuple:
    """(usd | None, source, price-needed line | None, model name) for one host_usage row: the host's usd as is, else the
    live rates on its tokens, else unpriced. A row naming no model and no type is unpriced and reported (as `unknown`,
    with a PRICE NEEDED line): never another model's price, never silently $0."""
    import metrics
    host = host_of(e) or "claude-code"
    if isinstance(e.get("usd"), (int, float)):
        return float(e["usd"]), "host", None, ""
    tok = metrics._empty()
    tok["input"] = int(e.get("input") or 0)
    tok["output"] = int(e.get("output") or 0)
    tok["cache_read"] = int(e.get("cache_read") or 0)
    tok["cache_write_5m"] = int(e.get("cache_write") or 0)
    price, mid = rate(e.get("model"), e.get("agent_type"), prices, host, run_dir)
    name = mid or "unknown"  # nothing names the model: unpriced, never guessed at another model's price
    if price is not None:
        return metrics.cost_of(tok, price), "host+rates", None, name
    provider = provider_of(e, run_dir)
    if mid:
        import prices as price_store
        need = price_store.needed_line(mid, provider)
    else:
        need = (f"PRICE NEEDED: model=unknown provider={provider}: a usage row names no model, so it is not priced at "
                "another model's price; ask the user in the chat which model it ran on (or to skip), then: "
                "superlite-cli prices set <model> input=<usd/Mtok> output=<usd/Mtok> source=<user|url>")
    return None, f"not reported by {provider}", need, name


def is_gap(name: str) -> bool:
    return str(name).startswith("coordinator (")


def needed_lines(models, provider: str) -> list[str]:
    """One ask per unpriced name: PRICE NEEDED for a model, a COORDINATOR USAGE UNKNOWN note for a coordinator gap
    (no price fixes it: the host's session total, or the coordinator's transcript, does)."""
    import prices as price_store
    return [(f"COORDINATOR USAGE UNKNOWN: {m} has no host session total and no transcript, so its cost is not counted as "
             "$0: the spend is a floor until the host reports the session total") if is_gap(m)
            else price_store.needed_line(m, provider) for m in models]


def _coordinator_gaps(sl: Path, co, sess: dict, agent_groups: dict, session_groups: dict) -> list[str]:  # O(M)
    """`coordinator (<host> session)` for each session with agent rows whose coordinator usage nothing covers: no session
    total, no session-level host row, and (outside a session total, which a transcript cannot be attributed to) no
    coordinator transcript to estimate it from. Unknown, never $0."""
    import metrics
    out = set()
    for k, host in agent_groups.items():
        if any(h == host and (k2 == k or k.endswith("|") or k2.endswith("|")) for k2, h in session_groups.items()):
            continue
        if not sess and (co is not None or metrics.session_transcript(sl)):
            continue
        out.add(f"coordinator ({host or 'host'} session)")
    return sorted(out)


def _sessions(infos: list[dict]) -> dict:
    """Session rows with dollars: key -> {host, last line index, usd}. Cumulative (no generation) rows: the largest;
    per-generation rows (already one per generation): their sum."""
    sess: dict[str, dict] = {}
    for x in infos:
        e = x["e"]
        if e.get("agent_id") or not has_usd(e):
            continue
        s = sess.setdefault(session_key(e), {"host": host_of(e), "last": x["i"], "cum": 0.0, "gen": 0.0})
        s["last"] = max(s["last"], x["i"])
        part = "gen" if e.get("generation_id") else "cum"
        s[part] = max(s[part], max(0.0, e["usd"])) if part == "cum" else s[part] + max(0.0, e["usd"])
    for s in sess.values():
        s["usd"] = max(s["cum"], s["gen"])
    return sess


def _attach(x: dict, sess: dict) -> str | None:
    """The session total that covers a row: the one of its own key, else (the row names no session or an unknown one) a
    session of its host that has no id: the first reported after the row, else the last."""
    k = session_key(x["e"])
    if k in sess:
        return k
    anon = not session_id_of(x["e"])  # a row naming no session may belong to any session of its host
    cands = [(s["last"], k2) for k2, s in sess.items() if s["host"] == host_of(x["e"]) and (anon or k2.endswith("|"))]
    after = sorted(c for c in cands if c[0] > x["i"])
    return (after[0] if after else max(cands))[1] if cands else None


def _agent_sessions(sl: Path) -> dict:  # O(M)
    """agent id -> the session its transcript belongs to (`<dir>/<session>/subagents/agent-X.jsonl`), when the path says."""
    out: dict[str, str] = {}
    for e in read_events(sl, "stop"):
        parts = str(e.get("transcript") or "").replace("\\", "/").split("/")
        if e.get("agent_id") and len(parts) >= 3 and parts[-2] == "subagents" and parts[-3]:
            out.setdefault(str(e["agent_id"]), parts[-3])
    return out


def _reporting(infos: list[dict]) -> int:  # O(B)
    """How many sessions the host reports on (a row naming no session is one of its host's named sessions, if any)."""
    keys = {session_key(x["e"]) for x in infos if x["live"]}
    named = {k.split("|", 1)[0] for k in keys if not k.endswith("|")}
    return len({k for k in keys if not (k.endswith("|") and k.split("|", 1)[0] in named)})


def _outside_sessions(sl: Path, recs: list, have_rows: set, sess: dict, n_sessions: int) -> tuple:  # O(M + B)
    """(agents, session ids): the agents with a transcript, no host row, and no session total covering them, and the
    sessions their transcripts name that no total belongs to (a resumed run; each has an unknown coordinator share). A
    transcript naming no session is counted once several sessions report (it cannot be tied to one: counted, never
    dropped); with a lone session its total covers it."""
    ids = {k.split("|", 1)[1] for k in sess}
    anon = "" in ids  # a session total with no id covers any agent of its host
    of = _agent_sessions(sl)
    out, named = [], set()
    for a in recs:
        aid = str(a["agent"])
        if aid in have_rows or not a["segments"]:
            continue
        sid = of.get(aid)
        if (sid in ids or anon) if sid else n_sessions <= 1:
            continue
        out.append(a)
        if sid:
            named.add(sid)
    return out, named


def _estimate_agents(sl: Path, recs: list, have_rows: set, prices: dict) -> tuple:  # O(B)
    """(usd, models with no price) of the transcripts of the agents the host has no row for."""
    import metrics
    usd, miss = 0.0, set()
    for a in recs:
        if str(a["agent"]) in have_rows:
            continue
        for sg in a["segments"]:
            got, m = metrics.spend(sg["tok"], prices, metrics.model_of(sg, a, sl), sl)
            usd += got or 0.0
            if m:
                miss.add(m)
    return usd, sorted(miss)


def compute(run_dir, co=None, estimate: bool = True) -> dict | None:  # O(L + rates), plus O(M + B) when estimating
    """The spend of the run from its host rows (see the module doc), or None when the host reported none. Keys: total,
    agents, coordinator (None: split unknown), unpriced (model names), agents_unpriced, coordinator_priced, session (a
    session total exists), priced (some dollars counted), source (host | host+rates | host+est), host_total (the host rows'
    part of `total`), needed (PRICE NEEDED lines), rows (one dict per kept row: e, usd, src, need, name, covered)."""
    import metrics
    sl = Path(run_dir)
    kept = kept_rows(sl)
    if not kept:
        return None
    prices = metrics.load_prices()
    infos = []
    for i, e in kept:
        usd, src, need, name = row_usd(e, prices, sl)
        infos.append({"i": i, "e": e, "usd": usd, "src": src, "need": need, "name": name,
                      "live": has_usd(e) or _has_tokens(e), "covered": None})
    sess = _sessions(infos)
    by_session: dict[str, float] = {k: 0.0 for k in sess}  # the host dollars of the agent rows each session total covers
    by_rates: dict[str, float] = {k: 0.0 for k in sess}  # their token-only rows at rates: an estimate, it only informs the split
    standalone_agents = standalone_session = 0.0
    agent_ids: set[str] = set()
    unpriced: dict[str, str] = {}  # model -> price-needed line
    unpriced_agent = session_row = session_priced = False
    agent_groups: dict[str, str] = {}  # sessions with agent rows no session total covers -> host
    session_groups: dict[str, str] = {}  # sessions with a session-level token row no session total covers -> host
    for x in infos:
        e = x["e"]
        aid = str(e.get("agent_id") or "")
        if aid:
            agent_ids.add(aid)
        if not x["live"]:
            continue
        if has_usd(e) and not aid:
            continue  # a session dollar row: already in `sess`
        x["covered"] = _attach(x, sess)
        if x["covered"] is None:
            (agent_groups if aid else session_groups)[session_key(e)] = host_of(e)
        if x["covered"] is not None:
            if x["usd"] is not None and aid:
                (by_session if has_usd(e) else by_rates)[x["covered"]] += max(0.0, x["usd"])
            continue
        if x["usd"] is None:
            unpriced.setdefault(x["name"], x["need"] or "")
            unpriced_agent = unpriced_agent or bool(aid)
            session_row = session_row or not aid
        elif aid:
            standalone_agents += max(0.0, x["usd"])
        else:
            standalone_session += max(0.0, x["usd"])
            session_row = session_priced = True
    totals = {k: max(s["usd"], by_session[k]) for k, s in sess.items()}
    covered_total = sum(totals.values())
    covered_agents = sum(min(totals[k], by_session[k] + by_rates[k]) for k in sess)
    agents = covered_agents + standalone_agents
    host_total = covered_total + standalone_agents + standalone_session
    coordinator = host_total - agents
    est_agents = est_co = 0.0
    estimated = False
    co_unpriced: list = []
    coordinator_priced = bool(sess) or session_priced
    split_known = True
    resumed: set = set()
    if estimate:
        recs = metrics.agent_records(sl)
        if sess:  # a session total covers its own agents: only the agents of a session no total covers are estimated
            split_known = any(x["live"] and x["usd"] is not None and x["e"].get("agent_id") for x in infos) or not recs
            loose, resumed = _outside_sessions(sl, recs, agent_ids, sess, _reporting(infos))
            est_agents, miss = _estimate_agents(sl, loose, agent_ids, prices)
            estimated = bool(loose)
            for m in miss:
                unpriced.setdefault(m, "")
            unpriced_agent = unpriced_agent or bool(miss)
            agents += est_agents
        else:
            est_agents, miss = _estimate_agents(sl, recs, agent_ids, prices)
            estimated = bool(recs) and any(str(a["agent"]) not in agent_ids for a in recs)
            for m in miss:
                unpriced.setdefault(m, "")
            unpriced_agent = unpriced_agent or bool(miss)
            if not session_row:
                co = co if co is not None else metrics.coordinator_record(sl)
                est_co = co["cost_usd"] if co else 0.0
                co_unpriced = list((co or {}).get("unpriced") or [])
                coordinator_priced = co is not None and not (co["unpriced"] and not co["cost_usd"])
                estimated = estimated or co is not None
            agents += est_agents
            coordinator += est_co
    gaps = _coordinator_gaps(sl, co, sess, agent_groups, session_groups)
    if resumed:  # a session only its agents' transcripts name: its coordinator share is unknown too
        gaps = sorted(set(gaps) | {f"coordinator ({h or 'host'} session)" for h in {s['host'] for s in sess.values()}})
    for g in gaps:
        unpriced.setdefault(g, "")
    coordinator_priced = coordinator_priced and not (gaps and not (sess or session_priced))
    total = host_total + est_agents + est_co
    srcs = {x["src"] for x in infos}
    source = ("host+est" if estimated else "host" if srcs == {"host"} else
              "host+rates" if any(s.startswith("host+rates") for s in srcs) else "host")
    return {"total": total, "agents": agents if split_known else None, "coordinator": coordinator if split_known else None,
            "unpriced": sorted(set(unpriced) | set(co_unpriced)), "gaps": gaps, "agents_unpriced": unpriced_agent,
            "coordinator_priced": coordinator_priced, "session": bool(sess), "priced": bool(sess) or total > 0 or any(
                x["usd"] is not None and x["live"] and x["covered"] is None for x in infos), "source": source,
            "host_total": host_total, "needed": [n for n in unpriced.values() if n], "rows": infos}
