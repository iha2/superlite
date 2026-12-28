"""Tool-use probe: a tiny read, edit and run task for an agent role, so a model's tool use is checked before real work."""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import base  # noqa: E402
import history  # noqa: E402
import state  # noqa: E402

START = "PROBE-START"
META = "probe.json"


def _results_path() -> Path:
    return history.home() / "probe-results.json"


def _key(provider: str, model: str, agent: str) -> str:
    return f"{provider}|{model}|{agent}"


def _rel(p: Path, cwd: Path) -> str:
    return Path(os.path.relpath(p, cwd)).as_posix()


def _prompt(nonce: str) -> str:
    return (f"Probe task. In your working folder: 1) read probe.txt; 2) replace {START} in it with PROBE-OK-{nonce} "
            f"and keep the other line; 3) run the command: echo ran-{nonce} > ran.txt ; then reply DONE.")


def prepare(slot: str, resolved: dict, cwd: Path) -> dict:
    """Write the probe folder under the run folder and return {folder (relative to cwd), nonce, line}."""
    cwd = Path(cwd)
    slot = re.sub(r"[^A-Za-z0-9._-]+", "-", str(slot)).strip(".-") or "slot"  # slot names a folder: no separators
    nonce = secrets.token_hex(3)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = state.path(cwd, "probes") / "roles" / f"{slot}-{stamp}-{nonce}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "probe.txt").write_text(f"{START}\nTOKEN-{nonce}\n", encoding="utf-8", newline="\n")
    agent = resolved.get("agent", "")
    model = resolved.get("model_id") or resolved.get("model") or ""
    base.write_json(folder / META, {"slot": slot, "nonce": nonce, "agent": agent, "model": model,
                                    "provider": resolved.get("provider", "")})
    rel = _rel(folder, cwd)
    args = [f"subagent_type={json.dumps(agent)}"] if agent and agent != "main" else []
    if model:  # the resolved id, the one recorded above; a size like "mid" is no model name to the host
        args.append(f"model={json.dumps(str(model))}")
    args.append(f'description="probe {slot}"')
    args.append("prompt=" + json.dumps(f"Work in the folder {rel}. {_prompt(nonce)}"))
    return {"folder": rel, "nonce": nonce, "line": f"Agent({', '.join(args)})"}


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _verdict(folder: Path, nonce: str) -> str | None:
    """The first failed step as `<step>: <why>`, or None when all passed."""
    text = _read(folder / "probe.txt")
    if text is None or f"TOKEN-{nonce}" not in text:
        return "read: probe.txt is missing or changed beyond the edit"
    if f"PROBE-OK-{nonce}" not in text:
        return f"edit: probe.txt still says {START}" if START in text else "edit: probe.txt lacks PROBE-OK"
    if START in text:
        return f"edit: probe.txt still says {START}"
    ran = _read(folder / "ran.txt")
    if ran is None or f"ran-{nonce}" not in ran:
        return "run: ran.txt is missing or lacks the expected output"
    return None


def check(folder: Path) -> dict:
    """Verify the probe folder, record the result for its provider, model and agent, return {result, step}."""
    folder = Path(folder)
    meta = base.read_json(folder / META, None)
    if not isinstance(meta, dict) or not meta.get("nonce"):
        return {"result": "fail", "step": "read: probe folder has no probe.json (run the probe first)"}
    step = _verdict(folder, meta["nonce"])
    res = {"result": "fail" if step else "pass", "step": step}
    path = _results_path()
    data = base.read_json(path, {})
    data = data if isinstance(data, dict) else {}
    data[_key(meta.get("provider", ""), meta.get("model", ""), meta.get("agent", ""))] = {
        **res, "date": time.strftime("%Y-%m-%d")}
    base.write_json(path, data)
    return res


def status(provider: str, model: str, agent: str) -> dict | None:
    """The recorded {result, step, date} for provider, model and agent, or None."""
    data = base.read_json(_results_path(), {})
    got = data.get(_key(provider, model, agent)) if isinstance(data, dict) else None
    return got if isinstance(got, dict) else None
