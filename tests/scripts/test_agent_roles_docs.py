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
