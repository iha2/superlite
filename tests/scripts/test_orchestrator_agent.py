import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "agents"

REQUIRED = {
    "orchestrate": {"Agent", "SendMessage", "Skill", "Read", "Write", "Edit", "Bash"},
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


def test_orchestrator_can_load_the_swarm_skill():
    assert "Skill" in tools("orchestrator")


def test_handoff_only_from_main_session():
    t = (ROOT / "skills/swarm/SKILL.md").read_text(encoding="utf-8")
    roles_line = next(ln for ln in t.splitlines() if ln.startswith("- **Roles**"))
    assert re.search(r"only the main session hands off", roles_line)
    assert re.search(r"falls back to the main session", roles_line)
    assert re.search(r"orchestrator subagent: run superlite:swarm end to end without another handoff", roles_line)
    body = (ROOT / "agents/orchestrator.md").read_text(encoding="utf-8")
    assert re.search(r"never dispatch another orchestrator", body)


def test_skills_use_cli_vars_they_define():
    """A skill that runs `$CLI agent_roles` must define CLI itself (swarm does); others use the plugin-relative path."""
    for p in sorted((ROOT / "skills").glob("*/SKILL.md")):
        t = p.read_text(encoding="utf-8")
        if re.search(r"\$CLI\"? agent_roles", t):
            assert re.search(r"CLI=", t), f"{p.relative_to(ROOT)} uses $CLI without defining it"
