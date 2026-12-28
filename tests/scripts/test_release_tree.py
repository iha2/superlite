"""The release branch is `git archive` of a tag, so .gitattributes export-ignore decides what installs get."""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

LEFT_OUT = ["bench/", "tests/", "docs/plans/", "docs/specs/", ".github/", ".githooks/", "scripts/", "uv.lock",
            "assets/feature-wall/"]
SHIPPED = [".claude-plugin/plugin.json", "hooks/session-start", "skills/swarm/scripts/superlite-cli",
           "docs/mvp-flow.md", "docs/sessions.md", "docs/feature-flow.md", "docs/benchmark-report.md",
           "python/superlite/__init__.py", "package.json", "README.md"]


@pytest.fixture(scope="module")
def archived():
    """Paths `git archive` would put in the release tree (committed files, current .gitattributes)."""
    tar = subprocess.run(["git", "archive", "--worktree-attributes", "HEAD"], cwd=ROOT,
                         capture_output=True, check=True).stdout
    names = subprocess.run(["tar", "-t"], input=tar, capture_output=True, check=True).stdout
    return set(names.decode().splitlines())


@pytest.mark.parametrize("path", LEFT_OUT)
def test_dev_only_paths_are_left_out(archived, path):
    assert not [n for n in archived if n == path or n.startswith(path) and path.endswith("/")], \
        f"{path} would ship in the release branch"


@pytest.mark.parametrize("path", SHIPPED)
def test_runtime_paths_ship(archived, path):
    assert path in archived, f"{path} would be missing from the release branch"


def test_marketplace_installs_superlite_from_release_branch():
    m = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    entry = next(p for p in m["plugins"] if p["name"] == "superlite")
    assert entry["source"] == {"source": "github", "repo": "iha2/superlite", "ref": "release"}
