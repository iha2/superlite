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


FINAL = {"agent": "superlite:final-reviewer", "model": "opus", "model_id": "gpt-6.3-astra", "provider": "openai"}


def test_final_review_probe_is_read_only(cwd):
    """P103: final_review may only Read/Grep/Glob, so its probe asks for no edit and no command; the reply is checked."""
    out = probe.prepare("final_review", FINAL, cwd)
    line = out["line"].lower()
    assert "edit nothing" in line and "echo" not in line and "ran.txt" not in line
    assert out["reply"] == f"{out['folder']}/reply.txt"
    assert probe.prepare("review", R, cwd)["reply"] == ""  # other roles keep read, edit and run
    f = cwd / out["folder"]
    token = (f / "probe.txt").read_text().split("TOKEN-")[1].strip()
    assert token not in out["line"] and token != out["nonce"]  # the folder name has the nonce: the reply needs the file's token
    assert probe.check(f)["step"].startswith("read: reply.txt is missing")
    (f / "reply.txt").write_text("nothing useful", encoding="utf-8")
    assert probe.check(f)["step"].startswith("read: the reply does not report")
    (f / "reply.txt").write_text(f"TOKEN-{out['nonce']}\n", encoding="utf-8")
    assert probe.check(f)["result"] == "fail"  # the folder's nonce is not the token
    (f / "reply.txt").write_text(f"TOKEN-{token}\n", encoding="utf-8")
    assert probe.check(f) == {"result": "pass", "step": None}
    assert probe.status("openai", "gpt-6.3-astra", "superlite:final-reviewer")["result"] == "pass"


def test_read_only_probe_does_not_pass_on_edit_and_run_steps(cwd):
    """The edit and run steps of the other roles are not asked of a read-only agent: a reply with the token is all."""
    out = probe.prepare("final_review", FINAL, cwd)
    f = cwd / out["folder"]
    assert "PROBE-START" in (f / "probe.txt").read_text()  # nobody edits it
    (f / "reply.txt").write_text("The token is " + (f / "probe.txt").read_text().split("\n")[1], encoding="utf-8")
    assert probe.check(f)["result"] == "pass"


def test_concurrent_checks_do_not_lose_a_result(cwd, monkeypatch):
    import threading
    import time
    base = probe.base
    real = base.write_json

    def slow(path, data):
        time.sleep(0.05)
        real(path, data)

    monkeypatch.setattr(base, "write_json", slow)
    folders = []
    for i in range(4):
        sub = cwd / f"c{i}"
        sub.mkdir()
        f = do_task(sub, probe.prepare("review", R, sub))
        meta = base.read_json(f / probe.META, {})
        meta["agent"] = f"agent{i}"
        base.write_json(f / probe.META, meta)
        folders.append(f)
    ts = [threading.Thread(target=probe.check, args=(f,)) for f in folders]
    [t.start() for t in ts]
    [t.join() for t in ts]
    data = base.read_json(probe._results_path(), {})
    assert len(data) == 4 and all(v["result"] == "pass" for v in data.values())


def test_status_is_per_harness_and_base_url(cwd):
    """P151: a pass on one server or harness does not count on another; old three-part entries never count."""
    f = do_task(cwd, probe.prepare("review", R, cwd, "codex", "http://a:1/v1"))
    assert probe.check(f)["result"] == "pass"
    args = ("openai", "gpt-6.2-sol", "superlite:package-reviewer")
    assert probe.status(*args, "codex", "http://a:1/v1")["result"] == "pass"
    assert probe.status(*args, "codex", "http://a:1/v1/")["result"] == "pass"
    assert probe.status(*args, "codex", "http://b:2/v1") is None
    assert probe.status(*args, "claude-code", "http://a:1/v1") is None
    assert probe.status(*args) is None
    import json
    path = probe._results_path()
    path.write_text(json.dumps({"|".join(args): {"result": "pass"}}))
    assert probe.status(*args) is None and probe.status(*args, "codex", "http://a:1/v1") is None


def test_probe_brief_and_final_reviewer_clause_use_the_same_words(cwd):
    reviewer = (Path(__file__).resolve().parents[2] / "agents" / "final-reviewer.md").read_text(encoding="utf-8")
    clause = next(ln for ln in reviewer.splitlines() if ln.startswith("Probe mode:"))
    assert probe.PROBE_WORDS in clause
    for slot in ("final_review", "review"):
        assert probe.PROBE_WORDS in probe.prepare(slot, R, cwd)["line"]
