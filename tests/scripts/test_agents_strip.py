"""agents_strip: the background-agents lines under the run detail's input box."""
import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import agents_strip as s  # noqa: E402

T0 = 1_800_000_000.0


def at(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()


def ag(eid, i, state, t, task="T1 seed", typ="implementer", **kw):
    return {"id": eid, "kind": "agent", "at": at(t),
            "data": {"id": i, "state": state, "task": task, "type": typ, "tokens": 0, **kw}}


def tool(eid, name, t, target=""):
    return {"id": eid, "kind": "tool", "at": at(t), "data": {"tool": name, "target": target}}


def test_running_agent_line():
    items = s.agents([ag(1, "a", "start", T0), ag(2, "a", "update", T0 + 5, tools=3, tokens=15000)])
    assert [(a["id"], a["state"]) for a in items] == [("a", "running")]
    (line,) = s.lines(items, T0 + 192, {"spin": 0})
    assert line == "  ◐ T1 seed · implementer · 3m12s · 3 tools · 15k tokens"
    assert s.lines(items, T0 + 192, {"spin": 1})[0].startswith("  ◓ ")


def test_finished_shows_briefly_then_drops():
    evs = [ag(1, "a", "start", T0), ag(2, "a", "done", T0 + 240)]
    items = s.agents(evs)
    assert s.lines(items, T0 + 250, {}) == ["  ✓ T1 seed · implementer · 4m"]
    assert s.lines(items, T0 + 240 + s.RECENT_S + 1, {}) == []


def test_failed_and_running_order():
    evs = [ag(1, "a", "start", T0, task="A"), ag(2, "b", "start", T0, task="B"), ag(3, "a", "failed", T0 + 20, task="A")]
    out = s.lines(s.agents(evs), T0 + 25, {"spin": 0})
    assert out[0].startswith("  ◐ B") and out[1] == "  ✗ A · implementer · 20s"


def test_cap_and_more():
    evs = [ag(n, f"a{n}", "start", T0, task=f"T{n}") for n in range(8)]
    out = s.lines(s.agents(evs), T0 + 1, {}, cap=5)
    assert len(out) == 5 and out[-1] == "  +4 more"
    assert s.lines(s.agents(evs), T0 + 1, {}, cap=1) == ["  8 agents running"]
    assert s.lines(s.agents(evs), T0 + 1, {}, cap=0) == []


def test_none_hides_strip():
    assert s.lines(s.agents([tool(1, "Bash", T0)]), T0, {}) == []


def test_ended_run_drops_running_agents():
    assert s.lines(s.agents([ag(1, "a", "start", T0)], ended=True), T0 + 1, {}) == []


def test_untyped_task_first_line_only():
    items = s.agents([ag(1, "a", "start", T0, task="cat > x <<E\n{json}\nE", typ="")])
    assert s.lines(items, T0 + 3, {"spin": 0}) == ["  ◐ cat > x <<E · 3s"]


def test_fallback_from_agent_tool_events_until_turn_ends():
    evs = [tool(1, "Agent", T0), tool(2, "Read", T0 + 1), tool(3, "Task", T0 + 2, "review")]
    items = s.agents(evs)
    assert [a["state"] for a in items] == ["running", "running"]
    assert s.lines(items, T0 + 10, {"spin": 0})[1] == "  ◐ review · 8s"
    ended = s.agents(evs + [{"id": 4, "kind": "result", "at": at(T0 + 30), "data": {}}])
    assert s.lines(ended, T0 + 31, {}) == ["  ✓ agent · 30s", "  ✓ review · 28s"]


def test_agent_events_win_over_tool_fallback():
    items = s.agents([tool(1, "Agent", T0), ag(2, "x", "start", T0)])
    assert [a["id"] for a in items] == ["x"]


def test_ascii_and_color():
    items = s.agents([ag(1, "a", "start", T0), ag(2, "b", "done", T0)])
    out = s.lines(items, T0 + 1, {"ascii": True, "spin": 0})
    assert out == ["  - T1 seed - implementer - 1s", "  + T1 seed - implementer - 0s"]
    col = s.lines(items, T0 + 1, {"color": True, "spin": 0})
    assert "\x1b[" in col[0]


def test_tools_counted_from_tagged_tool_events():
    """Without a server tool count, the agent's own tool events (tagged `agent`) are counted."""
    t = tool(2, "Bash", T0 + 1)
    evs = [ag(1, "a", "start", T0), {**t, "data": {**t["data"], "agent": "a"}},
           {**t, "id": 3, "data": {**t["data"], "agent": "a"}}, tool(4, "Read", T0 + 2)]
    (a,) = s.agents(evs)
    assert a["tools"] == 2


def test_agents_running_when_the_run_ended_are_gone_after_a_reopen():
    """defect_dashboard_on: four implementers were running when the run failed; reopened, the strip showed them
    running for 1h37m. A run end ends every agent still running in it."""
    evs = [ag(1, "a", "start", 0, task="T1 seed"), ag(2, "b", "start", 1, task="T2 metrics"),
           ag(3, "b", "done", 2), {"id": 4, "kind": "status", "data": {"to": "failed"}},
           {"id": 5, "kind": "status", "data": {"to": "queued"}}, {"id": 6, "kind": "status", "data": {"to": "running"}}]
    assert [a["id"] for a in s.agents(evs)] == ["b"]  # the finished one stays (briefly shown); "a" died with the run
    evs.append(ag(7, "c", "start", 10, task="T9 new"))
    assert [(a["id"], a["state"]) for a in s.agents(evs)] == [("b", "done"), ("c", "running")]


def test_a_start_that_arrives_after_the_runs_end_still_ended_with_it():
    """Two streams: the workspace copy of failed #10 can land before the per-run stream's agent start #9."""
    evs = [{"id": 10, "kind": "status", "data": {"to": "failed"}}, ag(9, "a", "start", 1),
           {"id": 11, "kind": "status", "data": {"to": "queued"}}]
    assert s.agents(evs) == []
