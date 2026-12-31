import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ("anthropic", "openai", "google", "openai-compatible")
LINES = ("PRICE NEEDED", "RECHECK", "RECHECK ASK", "PROBE NEEDED")


def _text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_providers_doc_lists_profiles_and_lines():
    t = _text("docs/providers.md")
    rows = {}
    for m in re.finditer(r"^\| `([a-z-]+)` \| `([^`]+)` \| `([^`]+)` \| `([^`]+)` \|", t, re.M):
        rows[m.group(1)] = m.groups()[1:]
    assert set(rows) == set(PROFILES)
    for name, sizes in rows.items():
        p = ROOT / "skills/swarm/config/providers" / (name + ".json")
        if not p.exists():
            pytest.skip("profile %s not built yet" % name)
        want = json.loads(p.read_text(encoding="utf-8"))["sizes"]
        assert sizes == (want["small"], want["mid"], want["large"]), name
    found = set(re.findall(r"^`(PRICE NEEDED|RECHECK ASK|RECHECK|PROBE NEEDED)[:` ]", t, re.M))
    assert found == set(LINES)


def test_providers_doc_covers_harnesses_and_cli():
    t = _text("docs/providers.md")
    for h in ("claude-code", "codex", "opencode", "pi", "hermes", "gemini", "antigravity", "cursor", "kimi"):
        assert re.search(r"^\| %s \|" % h, t, re.M), h
    for verb in (r"agent_roles set provider", r"agent_roles probe", r"agent_roles recheck",
                 r"prices (show|set|unset)"):
        assert re.search(verb, t), verb
    assert re.search(r"2026-06-18", t)


def test_swarm_says_how_to_handle_lines():
    t = _text("skills/swarm/SKILL.md")
    for line in LINES:
        assert re.search(r"`%s`" % line, t), line
    assert re.search(r"ask the user in the chat", t, re.I)


def test_refs_and_readme_point_to_providers_doc():
    for p in sorted((ROOT / "skills/using-superlite/references").glob("*-tools.md")):
        t = p.read_text(encoding="utf-8")
        assert re.search(r"^## Provider\b", t, re.M), p.name
        assert re.search(r"docs/providers\.md", t), p.name
    assert re.search(r"\]\(docs/providers\.md\)", _text("README.md"))
    assert re.search(r"providers\.md", _text("docs/agent-roles.md"))


def test_swarm_provider_lines_are_a_list_per_line():
    t = _text("skills/swarm/SKILL.md")
    sec = t.split("## Provider lines", 1)[1].split("\n## ", 1)[0]
    bullets = re.findall(r"^- `([A-Z ]+)[:`]", sec, re.M)
    assert set(bullets) >= {"PRICE NEEDED", "PRICE CHANGED", "RECHECK", "RECHECK ASK", "PROBE NEEDED"}
    assert "prices skip" in sec


def test_profile_notes_and_local_sizes():
    base = ROOT / "skills/swarm/config/providers"
    oc = json.loads((base / "openai-compatible.json").read_text(encoding="utf-8"))
    assert oc["sizes_local"]["small"] == "qwen3.8:27b"
    assert all("cloud" in v for k, v in oc["sizes_local"].items() if k != "small")
    assert oc["notes"]
    g = json.loads((base / "google.json").read_text(encoding="utf-8"))
    assert g["sizes"]["mid"] == "gemini-helium" and "gemini-4-neon" in g["notes"]


def test_coordinator_usage_unknown_is_documented_as_report_only():
    sec = _text("skills/swarm/SKILL.md").split("## Provider lines", 1)[1].split("\n## ", 1)[0]
    assert re.search(r"^- `COORDINATOR USAGE UNKNOWN`.*report only.*closing report", sec, re.M)
    assert re.search(r"closing report", sec.split("AI orchestrator mode", 1)[1].split("\n", 1)[0])
    handling = _text("docs/providers.md").split("## Handling the lines", 1)[1]
    assert "`COORDINATOR USAGE UNKNOWN`" in handling and "report only" in handling
