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


def test_docs_list_the_bridge_as_optional():
    readme_row = next(l for l in read("README.md").splitlines() if "/superlite:adversary" in l)
    assert "optional" in readme_row and "/plugin install adversary@superlite-dev" in readme_row
    help_txt = read("assets/help.txt")
    entry = help_txt[help_txt.index("/superlite:adversary"):][:400]
    assert "optional adversary plugin" in entry
    assert "`adversary` (a bridge" in read("docs/skills-and-agents.md")
    assert "optional `adversary` plugin" in read("docs/skills-and-agents.md")


def test_bridge_reads_the_recorded_plan_and_archived_mode():
    t = read("skills/adversary/SKILL.md")
    assert "`plan:` line" not in t  # the ledger has no plan header
    assert "`.superlite/checkpoints.json`" in t and "`run.json`" in t
    assert "orchestrator status" in t and "`orchestrator.json` in that same archive folder" in t
    assert "if the archive has none" in t  # a feature prototype keeps it live
    assert "Human: add `--approve-contract`. AI or not set: leave it out." in t


def test_plan_falls_back_to_default_plan_before_asking():
    t = read("skills/adversary/SKILL.md")
    assert t.index("`.superlite/plan.md`") < t.index("No plan found")


def test_saved_contract_reused_only_for_the_same_pr():
    assert "only if that contract was made for this PR" in read("skills/adversary/SKILL.md")


def test_all_modes_pass_through():
    assert "[--push] [--check | --status | --stop] [--approve-contract]" in read("skills/adversary/SKILL.md")


def test_status_and_stop_pass_through_before_source_lookup():
    t = read("skills/adversary/SKILL.md")
    assert t.index("`--status` or `--stop`") < t.index("**Contract.**")


def test_saved_contract_needs_the_pr_number_not_just_the_branch():
    t = read("skills/adversary/SKILL.md")
    assert "number or branch" not in t and "a branch name is not enough" in t


def test_archived_plan_resolves_into_the_archive():
    t = read("skills/adversary/SKILL.md")
    assert "read the same file name in the archive folder" in t
    assert "`<archive>/plan.md` for an archived one" in t


def test_archive_found_by_session_slug_after_shipping_and_ambiguity_asks():
    t = read("skills/adversary/SKILL.md")
    assert "whose `slug` matches the PR's head branch (`superlite/sessions/<slug>`" in t
    assert "several runs that fit equally: ask which run" in t
