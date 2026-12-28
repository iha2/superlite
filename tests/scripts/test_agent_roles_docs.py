import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLOTS = ("orchestrate implement.mechanical implement.standard fix.tier1 "
         "fix.tier2 fix.tier3 review final_review research").split()


def test_each_ref_has_override_table():
    refs = sorted((ROOT / "skills/using-superlite/references").glob("*-tools.md"))
    assert len(refs) == 8
    for p in refs:
        t = p.read_text(encoding="utf-8")
        assert "agent_roles resolve" in t, p.name
        for f in ("model", "effort", "agent", "instructions", "orchestrate"):
            assert re.search(r"^\| %s \|" % f, t, re.M), (p.name, f)


def test_docs_page_lists_slots():
    sys.path.insert(0, str(ROOT / "skills/swarm/scripts"))
    import roles
    t = (ROOT / "docs/agent-roles.md").read_text(encoding="utf-8")
    rows = {}
    for m in re.finditer(r"^\| `([a-z0-9_.]+)` \| `([^`]+)`[^|]*\|\s*([a-z]*)\s*\|\s*([a-z]*)\s*\|", t, re.M):
        rows[m.group(1)] = (m.group(2), m.group(3), m.group(4))
    assert set(rows) == set(roles.SLOTS)
    for slot, (agent, model, effort) in rows.items():
        d = roles.DEFAULTS[slot]
        assert agent == d["agent"], slot
        if slot != "orchestrate":
            assert (model, effort) == (d["model"], d["effort"]), slot
    need = {s.strip() for r in re.findall(r"^\| `[^|]+` \| ([A-Z][A-Za-z, ]+) \|$", t, re.M) for s in r.split(",")}
    assert need == set().union(*roles.REQUIRED_TOOLS.values()) - {"Grep", "Glob"}


def test_kimi_json_parses():
    d = json.loads((ROOT / ".kimi-plugin/plugin.json").read_text(encoding="utf-8"))
    assert "agent_roles resolve" in d["skillInstructions"]


def test_opencode_and_agents_md_mention():
    assert re.search(r"agent_roles resolve", (ROOT / ".opencode/plugins/superlite.js").read_text(encoding="utf-8"))
    m = re.search(r"(\d+) agents", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
    assert m and int(m.group(1)) == len(list((ROOT / "agents").glob("*.md")))


def test_defaults_not_always_passed():
    t = (ROOT / "skills/swarm/SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"non-default", t)
    assert re.search(r"xhigh and max map to high", (ROOT / "docs/agent-roles.md").read_text(encoding="utf-8"))


def test_effort_rows_match_harness_caps():
    """Each harness reference's effort row agrees with roles._CAPS: no effort, all levels, or only low-high."""
    import sys
    sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))
    import roles
    refs = ROOT / "skills" / "using-superlite" / "references"
    for name, harness in (("claude-code", "claude-code"), ("codex", "codex"), ("cursor", "cursor"), ("pi", "pi"),
                          ("gemini", "gemini"), ("hermes", "hermes"), ("muse", "muse"), ("antigravity", "antigravity")):
        row = re.search(r"^\| effort \| (.*) \|$", (refs / f"{name}-tools.md").read_text(encoding="utf-8"), re.M)
        assert row, name
        levels = roles._CAPS.get(harness, (False, (), False, False))[1]
        if not levels:
            assert row.group(1).startswith("no"), (name, row.group(1))
        elif tuple(levels) == roles.EFFORTS:
            assert row.group(1) == "yes", (name, row.group(1))
        else:
            assert re.search(r"low, medium, high", row.group(1)) and row.group(1) != "yes", (name, row.group(1))


def test_swarm_names_resolved_review_agents():
    t = (ROOT / "skills" / "swarm" / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"Start `superlite:final-reviewer`", t)
    assert not re.search(r"Matching tasks get `superlite:package-reviewer`", t)
    assert re.search(r"agent_roles resolve final_review", t) and re.search(r"agent_roles resolve review", t)


def test_skills_dispatch_fixers_through_agent_roles():
    """A skill that hands work to a fixer names the slot's resolved agent, not a fixed agent type alone."""
    for p in sorted((ROOT / "skills").glob("*/SKILL.md")):
        for ln in p.read_text(encoding="utf-8").splitlines():
            if re.search(r"give the fix to", ln) or re.search(r"\bdispatch\w* (?:a|the) `superlite:fixer-", ln):
                assert re.search(r"agent_roles resolve fix\.tier", ln), f"{p.relative_to(ROOT)}: {ln[:120]}"


def test_tool_name_table_lists_every_mapped_native_name():
    sys.path.insert(0, str(ROOT / "skills/swarm/scripts"))
    import agent_tools
    t = (ROOT / "docs/agent-roles.md").read_text(encoding="utf-8")
    for name in ("read_file", "write_file", "replace", "run_shell_command", "FetchURL"):
        assert f"`{name}`" in t, name
        assert agent_tools.canonical(name) != name, name


def test_codex_dispatch_suffix_prints_model_and_effort_for_defaults(tmp_path):
    sys.path.insert(0, str(ROOT / "skills/swarm/scripts"))
    import roles
    out = roles.dispatch_suffix("implement.standard", tmp_path, "codex")
    assert " model=" in out and " effort=" in out
