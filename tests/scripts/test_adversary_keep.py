"""The adversary checklists stay live through finish (run_archive) and session switches (session_registry)."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import run_archive  # noqa: E402
import session_registry  # noqa: E402


def _live(tmp_path: Path) -> Path:
    sl = tmp_path / "live"
    (sl / "adversary").mkdir(parents=True)
    (sl / "adversary" / "x.md").write_text("- [ ] C1 goal\n", encoding="utf-8")
    (sl / "progress.md").write_text("Ruling: a - b - c\n", encoding="utf-8")
    return sl


def test_archive_keeps_the_checklists(tmp_path):
    sl = _live(tmp_path)
    names = [p.name for p in run_archive.entries(sl)]
    assert names == ["progress.md"]


def test_session_move_keeps_the_checklists(tmp_path):
    sl = _live(tmp_path)
    names = [p.name for p in session_registry.run_entries(sl)]
    assert names == ["progress.md"]
