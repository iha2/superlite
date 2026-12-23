import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "agents"

REQUIRED = {
    "orchestrate": {"Agent", "SendMessage", "Read", "Write", "Edit", "Bash"},
    "implement.mechanical": {"Read", "Edit", "Write", "Bash"},
    "implement.standard": {"Read", "Edit", "Write", "Bash"},
    "fix.tier1": {"Read", "Edit", "Write", "Bash"},
    "fix.tier2": {"Read", "Edit", "Write", "Bash"},
    "fix.tier3": {"Read", "Edit", "Write", "Bash"},
    "review": {"Read", "Edit", "Write", "Bash"},
    "research": {"Read", "Bash", "WebSearch", "WebFetch"},
}
FILES = {
    "orchestrator": "orchestrate", "implementer-haiku": "implement.mechanical",
    "implementer": "implement.standard", "fixer-sonnet": "fix.tier1",
    "fixer-sonnet-high": "fix.tier2", "fixer-opus": "fix.tier3",
    "package-reviewer": "review", "researcher": "research", "final-reviewer": "final_review",
}


def fm(name):
    m = re.match(r"---\n(.*?)\n---\n", (AGENTS / f"{name}.md").read_text(encoding="utf-8"), re.S)
    return dict(ln.split(": ", 1) for ln in m.group(1).splitlines())


def tools(name):
    return {t.strip() for t in fm(name)["tools"].split(",")}


def test_orchestrator_frontmatter():
    d = fm("orchestrator")
    assert d["name"] == "orchestrator" and d["model"] == "sonnet" and d["effort"] == "medium"
    assert {"Agent", "SendMessage", "Read", "Write", "Edit", "Bash"} <= tools("orchestrator")


@pytest.mark.parametrize("name", sorted(FILES))
def test_builtin_agents_meet_required_tools(name):
    slot, have = FILES[name], tools(name)
    if slot == "final_review":
        assert "Read" in have and have <= {"Read", "Grep", "Glob"}
    else:
        have = have | ({"Agent"} if "Task" in have else set())
        assert REQUIRED[slot] <= have


def test_swarm_says_resolve():
    t = (ROOT / "skills/swarm/SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"agent_roles resolve orchestrate", t)
    assert not re.search(r"Never pass `model`\.\*\*", t)
