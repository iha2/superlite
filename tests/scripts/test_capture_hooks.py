import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = ROOT / "hooks" / "capture-agent-launch"
STOP = ROOT / "hooks" / "capture-agent-stop"
_GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
BASH = _GIT_BASH if os.name == "nt" and os.path.exists(_GIT_BASH) else shutil.which("bash")

LAUNCH_PAYLOAD = {
    "tool_name": "Agent",
    "tool_input": {"subagent_type": "implementer-haiku", "description": "T1 build parser",
                   "prompt": "do it", "model": "haiku"},
    "tool_response": {"status": "async_launched", "agentId": "a123", "description": "T1 build parser",
                      "resolvedModel": "claude-haiku-5-5", "outputFile": "x"},
}
STOP_PAYLOAD = {
    "hook_event_name": "SubagentStop", "agent_id": "a123", "agent_type": "implementer-haiku",
    "agent_transcript_path": "C:\\Users\\me\\.claude\\agent-a123.jsonl", "last_assistant_message": "Done: T1",
    "session_id": "s", "transcript_path": "t",
}


@pytest.fixture
def proj(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "pool.json").write_text("{}")
    return tmp_path


def run(hook, proj, payload=None, raw=None):
    if raw is None:
        raw = json.dumps(payload)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    return subprocess.run([BASH, str(hook)], input=raw, capture_output=True, text=True, env=env)


def records(proj):
    p = proj / ".superlite" / "metrics.jsonl"
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def ms():
    return time.time() * 1000


def test_launch_record(proj):
    t0 = ms()
    r = run(LAUNCH, proj, LAUNCH_PAYLOAD)
    t1 = ms()
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    (rec,) = records(proj)
    t = rec.pop("t")
    assert t0 - 50 <= t <= t1 + 50
    assert rec == {"ev": "launch", "agent_id": "a123", "type": "implementer-haiku",
                   "model": "claude-haiku-5-5", "desc": "T1 build parser", "parent": ""}
    assert list(json.loads((proj / ".superlite" / "metrics.jsonl").read_text()).keys())[:2] == ["ev", "t"]


def test_launch_from_a_subagent_records_its_parent(proj):
    # PostToolUse carries the calling loop's agent_id when a subagent made the Agent call
    r = run(LAUNCH, proj, {**LAUNCH_PAYLOAD, "agent_id": "coord9", "agent_type": "superlite:coordinator-sonnet"})
    assert r.returncode == 0
    (rec,) = records(proj)
    assert rec["agent_id"] == "a123" and rec["parent"] == "coord9"


def test_stop_record(proj):
    t0 = ms()
    r = run(STOP, proj, STOP_PAYLOAD)
    t1 = ms()
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    (rec,) = records(proj)
    t = rec.pop("t")
    assert t0 - 50 <= t <= t1 + 50
    assert rec == {"ev": "stop", "agent_id": "a123", "type": "implementer-haiku",
                   "transcript": "C:/Users/me/.claude/agent-a123.jsonl", "last": "Done: T1"}


def test_records_append(proj):
    run(LAUNCH, proj, LAUNCH_PAYLOAD)
    run(STOP, proj, STOP_PAYLOAD)
    assert [r["ev"] for r in records(proj)] == ["launch", "stop"]


@pytest.mark.parametrize("marker", ["stable.json", "prime.md", "pool.json"])
def test_markers(tmp_path, marker):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / marker).write_text("x")
    run(STOP, tmp_path, STOP_PAYLOAD)
    assert len(records(tmp_path)) == 1


def test_inactive_run_writes_nothing(tmp_path):
    for hook, payload in ((LAUNCH, LAUNCH_PAYLOAD), (STOP, STOP_PAYLOAD)):
        r = run(hook, tmp_path, payload)
        assert r.returncode == 0
    assert not (tmp_path / ".superlite").exists()


def test_other_tool_ignored(proj):
    run(LAUNCH, proj, {**LAUNCH_PAYLOAD, "tool_name": "Bash"})
    assert records(proj) == []


def test_escaping_round_trips(proj):
    nasty = 'say "hi" \\ back\\slash\nnew\tline {x}'
    p = json.loads(json.dumps(LAUNCH_PAYLOAD))
    p["tool_response"]["description"] = nasty
    p["tool_input"]["description"] = nasty
    run(LAUNCH, proj, p)
    s = {**STOP_PAYLOAD, "last_assistant_message": nasty + "é" * 10, "agent_type": 'a"b'}
    run(STOP, proj, s)
    launch, stop = records(proj)
    assert launch["desc"] == 'say "hi" \\ back\\slash new line {x}'
    assert stop["last"].startswith('say "hi" \\ back\\slash new line {x}')
    assert stop["type"] == 'a"b'


def test_truncation(proj):
    p = json.loads(json.dumps(LAUNCH_PAYLOAD))
    p["tool_input"]["description"] = "d" * 300
    run(LAUNCH, proj, p)
    run(STOP, proj, {**STOP_PAYLOAD, "last_assistant_message": 'q"' * 200})
    launch, stop = records(proj)
    assert len(launch["desc"]) == 120
    assert len(stop["last"]) == 160


def test_cursor_hooks_register_capture():
    data = json.loads((ROOT / "hooks" / "hooks-cursor.json").read_text(encoding="utf-8"))["hooks"]
    assert "capture-agent-launch" in data["subagentStart"][0]["command"]
    assert "capture-agent-stop" in data["subagentStop"][0]["command"]


CURSOR_START = {
    "hook_event_name": "subagentStart", "subagent_id": "abc-123", "subagent_type": "explore",
    "task": "Prototype container rules", "subagent_model": "claude-haiku-5-5",
    "parent_conversation_id": "conv-1", "tool_call_id": "tc-1",
}
CURSOR_STOP = {
    "hook_event_name": "subagentStop", "subagent_id": "abc-123", "subagent_type": "explore",
    "status": "completed", "task": "Prototype container rules", "description": "Prototype container rules",
    "summary": "Web keep is the shell.", "duration_ms": 45000,
    "agent_transcript_path": "C:\\Users\\me\\.cursor\\agent.jsonl",
}


def test_cursor_payloads_record_when_the_orchestrator_is_set(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "orchestrator.json").write_text('{"mode":"ai"}')
    assert run(LAUNCH, tmp_path, CURSOR_START).returncode == 0
    assert run(STOP, tmp_path, CURSOR_STOP).returncode == 0
    launch, stop = records(tmp_path)
    assert launch["agent_id"] == "abc-123" and launch["type"] == "explore"
    assert launch["model"] == "claude-haiku-5-5" and launch["desc"] == "Prototype container rules"
    assert launch["parent"] == ""
    assert stop["agent_id"] == "abc-123" and stop["type"] == "explore"
    assert stop["transcript"].endswith("agent.jsonl") and stop["last"] == "Web keep is the shell."


def test_feature_json_is_a_run_marker(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "feature.json").write_text("{}")
    run(STOP, tmp_path, CURSOR_STOP)
    assert len(records(tmp_path)) == 1



def test_capture_host_usage_records_the_session_id(proj):
    """Claude's total_cost_usd restarts per session: the row names its session so two sessions add up."""
    usage = ROOT / "hooks" / "capture-host-usage"
    payload = {"hook_event_name": "Stop", "session_id": "sess-1", "cwd": str(proj), "total_cost_usd": 1.25,
               "model": "claude-sonnet-5-5"}
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj), "CLAUDE_PLUGIN_ROOT": str(ROOT)}
    r = subprocess.run([BASH, str(usage)], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert r.returncode == 0
    rows = [json.loads(ln) for ln in (proj / ".superlite" / "metrics.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["session_id"] == "sess-1" and rows[0]["usd"] == 1.25
    assert rows[0]["host"] == "claude" and rows[0]["generation_id"] == "" and rows[0]["conversation_id"] == ""
