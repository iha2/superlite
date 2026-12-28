#!/usr/bin/env python3
"""Resolve a host profile (e.g. Cursor) once per run into `.superlite/host-models.json`.

    host_models.py resolve [--host cursor] [--plan P] [--force]
    host_models.py show
    host_models.py job-for --tier haiku|--agent TYPE

Resolve picks the first candidate per job from config/hosts/<host>.json and writes
`.superlite/host-models.json`. Without --force, an existing file is left unchanged.
Host is taken from --host, else plan `**Execution:** host=...`, else $SUPERLITE_HOST.
"""
# Complexity: H = hosts file size, J = jobs
import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import state  # noqa: E402

CFG = HERE.parent / "config" / "hosts"
OUT_NAME = "host-models.json"


def superlite_dir(plan=None) -> Path:
    if plan:
        p = Path(plan).resolve().parent
        for _ in range(8):
            if (p / state.DIR_NAME).is_dir() or (p / ".git").exists():
                d = p / state.DIR_NAME
                d.mkdir(parents=True, exist_ok=True)
                return d
            if p.parent == p:
                break
            p = p.parent
    d = Path(state.DIR_NAME)
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_host_cfg(host: str, root=None) -> dict:  # O(H)
    """Shipped host profile. Overlay `hosts.<host>.<job>.candidates` replaces that job only."""
    path = CFG / f"{host}.json"
    if not path.is_file():
        raise FileNotFoundError(f"host profile not found: {path}")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    root = Path(root).resolve() if root is not None else Path(".").resolve()
    scripts = str(Path(__file__).resolve().parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import project_config
    over = project_config.load(root).get("hosts")
    host_over = over.get(host) if isinstance(over, dict) else None
    if not isinstance(host_over, dict):
        return cfg
    jobs = cfg.setdefault("jobs", {})
    for job, spec in host_over.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("candidates"), list):
            continue
        current = dict(jobs.get(job) or {})
        current["candidates"] = [str(c) for c in spec["candidates"]]
        jobs[job] = current
    return cfg


def parse_execution(plan_text: str) -> dict:  # O(L)
    """Parse `**Execution:** host=cursor, parallel=multitask, swarm_by=tier` into a dict."""
    out = {}
    for ln in plan_text.splitlines():
        if ln.strip().startswith("```"):
            continue
        m = re.match(r"^\*\*Execution:\*\*\s*(.*)$", ln)
        if not m:
            continue
        for part in m.group(1).split(","):
            part = part.strip()
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip().lower()
        break
    return out


def detect_host(plan=None, explicit=None) -> str | None:  # O(L)
    if explicit:
        return explicit
    env = (os.environ.get("SUPERLITE_HOST") or "").strip().lower()
    if env:
        return env
    if plan and Path(plan).is_file():
        ex = parse_execution(Path(plan).read_text(encoding="utf-8"))
        if ex.get("host"):
            return ex["host"]
    return None


def resolve(host: str, plan=None, force=False) -> dict:  # O(H + J)
    sl = superlite_dir(plan)
    out_path = sl / OUT_NAME
    if out_path.is_file() and not force:
        return json.loads(out_path.read_text(encoding="utf-8"))
    cfg = load_host_cfg(host)
    jobs = {}
    for name, spec in (cfg.get("jobs") or {}).items():
        cands = list(spec.get("candidates") or ["inherit"])
        jobs[name] = cands[0] if cands else "inherit"
    data = {
        "host": host,
        "price_unit": cfg.get("price_unit", "est"),
        "dispatch": cfg.get("dispatch", "Task"),
        "parallel": cfg.get("parallel", "multitask"),
        "swarm_by": cfg.get("swarm_by", "tier"),
        "tier_to_job": dict(cfg.get("tier_to_job") or {}),
        "agent_to_job": dict(cfg.get("agent_to_job") or {}),
        "jobs": jobs,
    }
    if plan and Path(plan).is_file():
        ex = parse_execution(Path(plan).read_text(encoding="utf-8"))
        if ex:
            data["execution"] = ex
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def load_resolved(plan=None) -> dict | None:  # O(file)
    p = superlite_dir(plan) / OUT_NAME
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _slot_default_agent(agent: str) -> str | None:  # O(slots)
    """The default agent of the slot a custom agent type fills, else None (also when roles is unavailable or invalid)."""
    try:
        import roles
        slot = roles.slot_for_type(agent, Path.cwd())
        d = roles.DEFAULTS.get(slot) if slot else None
    except (NotImplementedError, ValueError, OSError, AttributeError, ImportError):
        return None
    a = d.get("agent") if d else None
    return a if a and a != "main" else None


_SIZE_JOB = {"small": "mechanical", "mid": "build", "large": "judge"}
_MODEL_JOB = {**_SIZE_JOB, "haiku": "mechanical", "sonnet": "build", "opus": "judge"}


def _active_sizes() -> list:
    """The size tables (`sizes`, `sizes_local`) of the active provider profile; [] when it cannot be read."""
    try:
        import providers
        import roles
        host = os.environ.get("SUPERLITE_HOST", "").strip().lower()
        prof = providers.load(roles.provider(Path.cwd(), host if host in roles.HARNESSES else "claude-code")["name"])
    except (ImportError, ValueError, OSError, KeyError, AttributeError):
        return []
    return [prof.get("sizes") or {}, prof.get("sizes_local") or {}]


def _model_job(model: str) -> str | None:
    """The job of a size, an alias or an exact model id (reverse lookup in the active profile's sizes)."""
    job = _MODEL_JOB.get(model)
    if job or not model:
        return job
    for table in _active_sizes():
        for size, model_id in table.items():
            if model_id == model and size in _SIZE_JOB:
                return _SIZE_JOB[size]
    try:
        import providers
        return _SIZE_JOB.get(providers.size_of(model) or "")
    except (ImportError, ValueError, AttributeError):
        return None


def _override_job(agent: str, resolved: dict) -> str | None:  # O(slots)
    """The job for a role whose model or effort is configured: from the resolved model (sonnet at high effort
    or above: build-hard), when the host profile has that job; None for unconfigured roles or invalid settings."""
    try:
        import roles
        slot = roles.slot_for_type(agent, Path.cwd())
        r = roles.resolve(slot, Path.cwd()) if slot else None
    except (ValueError, OSError, ImportError):  # RolesError is a ValueError
        return None
    src = (r or {}).get("sources") or {}
    if not r or all(src.get(f, "default") == "default" for f in ("model", "effort")) or not r.get("model"):
        return None
    job = _model_job(r["model"])
    if job == "build" and r["effort"] in ("high", "xhigh", "max"):
        job = "build-hard"
    return job if job in (resolved.get("jobs") or {}) else None


def job_for(resolved: dict, *, tier=None, agent=None) -> str | None:
    if agent:
        job = _override_job(agent, resolved)
        if job:
            return job
        m = resolved.get("agent_to_job") or {}
        slot_agent = _slot_default_agent(agent)  # the default agent of the slot this type fills
        if slot_agent and agent not in (slot_agent, slot_agent.split(":")[-1]):
            job = m.get(slot_agent) or m.get(slot_agent.split(":")[-1])  # its slot's job, not a same-named built-in's
            if job:
                return job
        if agent in m:
            return m[agent]
        short = agent.split(":")[-1] if ":" in agent else agent
        if short in m:
            return m[short]
    if tier:
        return (resolved.get("tier_to_job") or {}).get(tier)
    return None


def slug_for(resolved: dict, job: str | None) -> str:
    if not job:
        return "inherit"
    return (resolved.get("jobs") or {}).get(job, "inherit")


def parse_dispatch_line(line: str) -> dict | None:  # O(w)
    """Parse one `superlite-cli dispatch` stdout line into tasks/decision/tier/agent."""
    line = line.strip()
    if not line or line.startswith("evict=") or line.startswith("budget:") or line.startswith("SWARM"):
        return None
    parts = line.split()
    if len(parts) < 2:
        return None
    tasks = parts[0]
    rest = parts[1:]
    decision = "fresh"
    if rest[0].startswith("agent="):
        decision = "resume"
    elif rest[0] == "fresh" or rest[0] == "wave0":
        decision = "fresh"
    elif rest[0] == "poll" or rest[0].startswith("poll"):
        decision = "poll"
    tier_m = re.search(r"\btier=(\S+)", line)
    agent_ms = re.findall(r"\bagent=(\S+)", line)
    tier = tier_m.group(1) if tier_m else "sonnet"
    # resume: first agent= is the pool id; fresh: last agent= is the type
    agent = (agent_ms[0] if decision == "resume" else (agent_ms[-1] if agent_ms else None))
    model_m, effort_m = re.search(r"\bmodel=(\S+)", line), re.search(r"\beffort=(\S+)", line)
    return {"tasks": tasks, "decision": decision, "tier": tier, "agent": agent,
            "model": model_m.group(1) if model_m else None, "effort": effort_m.group(1) if effort_m else None}


def _printed_job(parsed: dict, resolved: dict) -> str | None:
    """The job for a dispatch line that prints the role's model (a configured slot): it names the slot's own
    model even when one agent type fills two implement tiers."""
    job = _model_job(parsed.get("model") or "")
    if job == "build" and parsed.get("effort") in ("high", "xhigh", "max"):
        job = "build-hard"
    return job if job and job in (resolved.get("jobs") or {}) else None


def swarm_lines(dispatch_lines, resolved: dict) -> list[str]:  # O(R)
    """Group dispatch stdout lines into a SWARM block by tier. Multitask when agents>1."""
    by_tier: dict[tuple, list[dict]] = {}
    for raw in dispatch_lines:
        parsed = parse_dispatch_line(raw)
        if not parsed:
            continue
        job = job_for(resolved, tier=parsed["tier"], agent=parsed["agent"] if parsed["decision"] == "fresh" else None)
        if parsed["decision"] == "fresh" and parsed["agent"]:
            job = _printed_job(parsed, resolved) or job_for(resolved, agent=parsed["agent"]) or job
        job = job or "build"
        parsed["job"] = job
        parsed["slug"] = slug_for(resolved, job)
        by_tier.setdefault((parsed["tier"], job), []).append(parsed)  # one group per tier and job
    if not by_tier:
        return []
    out = [
        "SWARM host=%s parallel=%s swarm_by=%s"
        % (resolved.get("host", "?"), resolved.get("parallel", "multitask"), resolved.get("swarm_by", "tier"))
    ]
    for (tier, _job), items in by_tier.items():
        n = len(items)
        mode = "multitask" if n > 1 else "task"
        out.append(
            f"  tier={tier} job={items[0]['job']} slug={items[0]['slug']} mode={mode} agents={n}"
        )
        for i in items:
            out.append(f"    {i['tasks']} {i['decision']} agent={i['agent'] or '-'}")
    return out


def main(argv=None):  # O(H + J)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve")
    r.add_argument("--host")
    r.add_argument("--plan")
    r.add_argument("--force", action="store_true")
    sub.add_parser("show")
    j = sub.add_parser("job-for")
    j.add_argument("--tier")
    j.add_argument("--agent")
    j.add_argument("--plan")
    a = ap.parse_args(argv)
    if a.cmd == "resolve":
        host = detect_host(a.plan, a.host)
        if not host:
            print("host_models: no host (pass --host, set SUPERLITE_HOST, or **Execution:** host=...)", file=sys.stderr)
            return 2
        data = resolve(host, a.plan, force=a.force)
        print(f"host-models: {data['host']} jobs={','.join(f'{k}={v}' for k, v in data['jobs'].items())}")
        return 0
    if a.cmd == "show":
        data = load_resolved()
        if not data:
            print("host-models: none")
            return 0
        print(json.dumps(data, indent=2))
        return 0
    if a.cmd == "job-for":
        data = load_resolved(getattr(a, "plan", None))
        if not data:
            print("job: none")
            return 0
        job = job_for(data, tier=a.tier, agent=a.agent)
        print(f"job={job or 'none'} slug={slug_for(data, job)}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
