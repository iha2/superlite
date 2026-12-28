import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import probe  # noqa: E402

R = {"agent": "superlite:package-reviewer", "model": "sonnet", "model_id": "gpt-6.2-sol", "provider": "openai"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))


@pytest.fixture
def cwd(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def do_task(cwd, out, edit=True, run=True):
    f = cwd / out["folder"]
    if edit:
        t = (f / "probe.txt").read_text().replace("PROBE-START", f"PROBE-OK-{out['nonce']}")
        (f / "probe.txt").write_text(t)
    if run:
        (f / "ran.txt").write_text(f"ran-{out['nonce']}\n")
    return f


def test_prepare_writes_files_and_line(cwd):
    out = probe.prepare("review", R, cwd)
    f = cwd / out["folder"]
    assert "PROBE-START" in (f / "probe.txt").read_text()
    assert out["line"].startswith('Agent(subagent_type="superlite:package-reviewer", model="gpt-6.2-sol", description="probe review", prompt="')
    assert out["nonce"] in out["line"] and out["folder"] in out["line"]


def test_line_names_the_resolved_model_id_not_the_size(cwd):
    """F-A-1: the Agent line carries the id that is recorded, never a size like "mid"; no id: the model as set."""
    line = probe.prepare("review", {**R, "model": "mid"}, cwd)["line"]
    assert 'model="gpt-6.2-sol"' in line and 'model="mid"' not in line
    assert 'model="haiku"' in probe.prepare("review", {"agent": "x:y", "model": "haiku"}, cwd)["line"]


def test_folder_under_run_dir(cwd):
    out = probe.prepare("review", R, cwd)
    assert out["folder"].startswith(".superlite/probes/roles/review-") and not Path(out["folder"]).is_absolute()


def test_check_pass_records_result(cwd):
    f = do_task(cwd, probe.prepare("review", R, cwd))
    assert probe.check(f) == {"result": "pass", "step": None}
    assert probe.status("openai", "gpt-6.2-sol", "superlite:package-reviewer")["result"] == "pass"


@pytest.mark.parametrize("kw,step", [({"edit": False}, "edit"), ({"run": False}, "run")])
def test_check_fail_names_step(cwd, kw, step):
    f = do_task(cwd, probe.prepare("review", R, cwd), **kw)
    res = probe.check(f)
    assert res["result"] == "fail" and res["step"].startswith(step + ":")


def test_check_fail_read(cwd):
    out = probe.prepare("review", R, cwd)
    f = cwd / out["folder"]
    (f / "probe.txt").unlink()
    assert probe.check(f)["step"].startswith("read:")
    assert probe.check(cwd / "nothing")["result"] == "fail"


def test_status_by_provider_model_agent(cwd):
    assert probe.status("openai", "gpt-6.2-sol", "x") is None
    probe.check(do_task(cwd, probe.prepare("review", R, cwd)))
    assert probe.status("openai", "gpt-6.2-sol", "superlite:package-reviewer")["date"]
    assert probe.status("google", "gpt-6.2-sol", "superlite:package-reviewer") is None
    assert probe.status("openai", "other", "superlite:package-reviewer") is None


def test_slot_cannot_escape_folder(cwd):
    got = probe.prepare("../../evil", {"agent": 'a"b', "model": "sonnet"}, cwd)
    folder = (cwd / got["folder"]).resolve()
    assert folder.parent == (cwd / got["folder"]).parent.resolve() and ".." not in got["folder"]
    assert '\\"' in got["line"]
