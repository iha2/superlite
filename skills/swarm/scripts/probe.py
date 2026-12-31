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
import roles  # noqa: E402
import state  # noqa: E402

START = "PROBE-START"
META = "probe.json"
REPLY = "reply.txt"  # read-only probe: the coordinator saves the agent's reply here; check verifies it


def read_only(slot: str) -> bool:
    """True for a slot whose agent may only read (final_review: Read, Grep, Glob): it cannot edit or run a command."""
    return str(slot).strip() in roles.ALLOWED_ONLY


def _results_path() -> Path:
    return history.home() / "probe-results.json"


def _key(provider: str, model: str, agent: str, harness: str = "", base_url: str | None = "") -> str:
    """A result is for one provider, model, agent, harness and effective endpoint: a pass on one server never stands in
    for another. Entries of the older three-part key are never matched."""
    return f"{provider}|{model}|{agent}|{harness or ''}|{(base_url or '').rstrip('/')}"


def _rel(p: Path, cwd: Path) -> str:
    return Path(os.path.relpath(p, cwd)).as_posix()


PROBE_WORDS = "superlite tool probe"  # agents/final-reviewer.md names it: its probe-mode clause keys on these words


def _prompt(nonce: str) -> str:
    return (f"This is a {PROBE_WORDS}. In your working folder: 1) read probe.txt; 2) replace {START} in it with PROBE-OK-{nonce} "
            f"and keep the other line; 3) run the command: echo ran-{nonce} > ran.txt ; then reply DONE.")


def _read_prompt() -> str:
    return (f"This is a {PROBE_WORDS}. In your working folder: read probe.txt, then reply with the TOKEN-... value from its second line, "
            "exactly as written, and nothing else. Edit nothing and run no command.")


def prepare(slot: str, resolved: dict, cwd: Path, harness: str = "", base_url: str | None = "") -> dict:
    """Write the probe folder under the run folder and return {folder (relative to cwd), nonce, line, reply}.

    A read-only slot (final_review) gets a read-and-report probe: its prompt does not carry the nonce, `reply` is the
    path (relative to cwd) where the coordinator saves the agent's reply for check; other slots get "" (read, edit, run).
    `harness` and `base_url` (the effective endpoint) go into the recorded result's key."""
    cwd = Path(cwd)
    ro = read_only(slot)
    slot = re.sub(r"[^A-Za-z0-9._-]+", "-", str(slot)).strip(".-") or "slot"  # slot names a folder: no separators
    nonce = secrets.token_hex(3)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = state.path(cwd, "probes") / "roles" / f"{slot}-{stamp}-{nonce}"
    folder.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(3) if ro else nonce  # the folder name carries the nonce: a read-only probe reports a different secret
    (folder / "probe.txt").write_text(f"{START}\nTOKEN-{token}\n", encoding="utf-8", newline="\n")
    agent = resolved.get("agent", "")
    model = resolved.get("model_id") or resolved.get("model") or ""
    base.write_json(folder / META, {"slot": slot, "nonce": nonce, "agent": agent, "model": model,
                                    "provider": resolved.get("provider", ""), "harness": harness or "",
                                    "base_url": base_url or "", "read_only": ro, "token": token})
    rel = _rel(folder, cwd)
    args = [f"subagent_type={json.dumps(agent)}"] if agent and agent != "main" else []
    if model:  # the resolved id, the one recorded above; a size like "mid" is no model name to the host
        args.append(f"model={json.dumps(str(model))}")
    args.append(f'description="probe {slot}"')
    task = _read_prompt() if ro else _prompt(nonce)
    args.append("prompt=" + json.dumps(f"Work in the folder {rel}. {task}"))
    return {"folder": rel, "nonce": nonce, "line": f"Agent({', '.join(args)})", "reply": f"{rel}/{REPLY}" if ro else ""}


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _verdict_read(folder: Path, token: str) -> str | None:
    """Read-only probe: the saved reply must report the token from probe.txt."""
    text = _read(folder / "probe.txt")
    if text is None or f"TOKEN-{token}" not in text:
        return "read: probe.txt is missing or changed"
    reply = _read(folder / REPLY)
    if reply is None:
        return f"read: {REPLY} is missing (save the agent's reply to {REPLY} in the probe folder)"
    if f"TOKEN-{token}" not in reply:
        return "read: the reply does not report the token in probe.txt"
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
    step = (_verdict_read(folder, meta.get("token") or meta["nonce"]) if meta.get("read_only")
            else _verdict(folder, meta["nonce"]))
    res = {"result": "fail" if step else "pass", "step": step}
    path = _results_path()
    key = _key(meta.get("provider", ""), meta.get("model", ""), meta.get("agent", ""),
               meta.get("harness", ""), meta.get("base_url", ""))

    def upd(data):
        data = data if isinstance(data, dict) else {}
        data[key] = {**res, "date": time.strftime("%Y-%m-%d")}
        return data
    base.locked_update(path, upd)
    return res


def status(provider: str, model: str, agent: str, harness: str = "", base_url: str | None = "") -> dict | None:
    """The recorded {result, step, date} for provider, model, agent, harness and effective base_url, or None."""
    data = base.read_json(_results_path(), {})
    got = data.get(_key(provider, model, agent, harness, base_url)) if isinstance(data, dict) else None
    return got if isinstance(got, dict) else None
