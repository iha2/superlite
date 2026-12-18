"""superlite:adversary is a script-free bridge to the optional adversary plugin listed in the marketplace."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_marketplace_lists_adversary_as_optional():
    plugins = {p["name"]: p for p in json.loads(read(".claude-plugin/marketplace.json"))["plugins"]}
    assert plugins["adversary"]["source"] == {"source": "github", "repo": "iha2/adversary"}
    assert plugins["adversary"]["description"].startswith("Optional")


def test_bridge_is_a_lone_skill_that_hands_off_and_says_optional():
    skill = ROOT / "skills" / "adversary"
    assert [p.name for p in skill.iterdir()] == ["SKILL.md"]
    t = read("skills/adversary/SKILL.md")
    assert "optional" in t and "adversary:adversary" in t and "/plugin install adversary@superlite-dev" in t
    assert "Do not add `--push` yourself" in t


def test_docs_call_adversary_optional():
    for rel in ("README.md", "assets/help.txt", "docs/skills-and-agents.md"):
        t = read(rel)
        assert "adversary" in t and "optional" in t, rel
