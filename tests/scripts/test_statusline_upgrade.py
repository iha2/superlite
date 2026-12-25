"""After an upgrade the saved status line command follows the new version folder, with no new login."""
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "swarm" / "scripts"))
import cloud_status  # noqa: E402

BASH = shutil.which("bash")
ORIG = '{\n  "model": "opus",\n  "statusLine": {"type": "command", "command": "echo mine", "padding": 0},\n  "x": "é"\n}\n'


def cli(root: Path) -> Path:
    p = root / "skills" / "swarm" / "scripts" / "superlite-cli"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/usr/bin/env bash\n")
    return p


def cmd(root: Path) -> str:
    return f'bash "{root / "skills" / "swarm" / "scripts" / "superlite-cli"}" cloud statusline'


@pytest.fixture
def box(tmp_path):
    tmp_path = tmp_path.resolve()
    cache = tmp_path / "cache" / "superlite"
    for v in ("4.6.1", "4.10.0"):
        cli(cache / v)
    settings = tmp_path / "claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_bytes(ORIG.encode())
    return type("B", (), {"tmp": tmp_path, "old": cache / "4.6.1", "new": cache / "4.10.0", "settings": settings})


def line(box) -> dict:
    return json.loads(box.settings.read_text(encoding="utf-8"))["statusLine"]


def test_an_older_version_folder_is_repointed_and_logout_still_restores(box):
    cloud_status.install(box.settings, cmd(box.old))
    assert cloud_status.refresh(box.settings, box.new) is True
    assert line(box)["command"] == cmd(box.new)
    assert json.loads(cloud_status._side(box.settings).read_text())["prev"]["command"] == "echo mine"
    assert cloud_status.refresh(box.settings, box.new) is False
    cloud_status.restore(box.settings)
    assert box.settings.read_bytes() == ORIG.encode()


def test_only_the_path_changes_in_a_file_the_user_edited(box):
    cloud_status.install(box.settings, cmd(box.old))
    text = box.settings.read_text(encoding="utf-8").replace('"model": "opus"', '"model":   "sonnet"')
    box.settings.write_bytes(text.encode())
    assert cloud_status.refresh(box.settings, box.new)
    assert box.settings.read_text(encoding="utf-8") == text.replace("4.6.1", "4.10.0")
    cloud_status.restore(box.settings)
    assert line(box) == {"type": "command", "command": "echo mine", "padding": 0}


def test_a_deleted_folder_is_repointed(box):
    gone = box.tmp / "elsewhere"
    cloud_status.install(box.settings, cmd(gone))
    assert cloud_status.refresh(box.settings, box.new)
    assert line(box)["command"] == cmd(box.new)


@pytest.mark.parametrize("case", ["newer", "same", "unversioned", "from_checkout", "own_line", "own_line_calls_ours",
                                  "logged_out"])
def test_left_alone(box, case):
    ours = box.new
    if case == "newer":  # an older version still running somewhere never takes the line back
        cloud_status.install(box.settings, cmd(box.new))
        ours = box.old
    elif case == "same":
        cloud_status.install(box.settings, cmd(box.new))
    elif case == "unversioned":  # the marketplace copy is updated in place
        cli(box.tmp / "marketplaces" / "superlite-dev")
        cloud_status.install(box.settings, cmd(box.tmp / "marketplaces" / "superlite-dev"))
    elif case == "from_checkout":
        cloud_status.install(box.settings, cmd(box.old))
        ours = box.tmp / "checkout"
        cli(ours)
    elif case == "own_line":  # the user set another status line after the login
        cloud_status.install(box.settings, cmd(box.old))
        box.settings.write_text('{"statusLine": {"type": "command", "command": "echo other"}}')
    elif case == "own_line_calls_ours":
        cloud_status.install(box.settings, cmd(box.old))
        both = {"statusLine": {"type": "command", "command": f'bash "/me/mine.sh"; {cmd(box.old)}'}}
        box.settings.write_text(json.dumps(both))
    before = box.settings.read_bytes()
    assert cloud_status.refresh(box.settings, ours) is False
    assert box.settings.read_bytes() == before


@pytest.mark.parametrize("text", ["", "{broken", "[]"])
def test_unreadable_settings_are_never_written(box, text):
    cloud_status.install(box.settings, cmd(box.old))
    box.settings.write_text(text)
    assert cloud_status.refresh(box.settings, box.new) is False
    assert box.settings.read_text() == text


@pytest.mark.skipif(os.name == "nt", reason="symlinks and modes")
def test_a_linked_settings_file_stays_a_link_and_keeps_its_mode(box):
    real = box.tmp / "dotfiles.json"
    box.settings.rename(real)
    real.chmod(0o600)
    box.settings.symlink_to(real)
    cloud_status.install(box.settings, cmd(box.old))
    assert cloud_status.refresh(box.settings, box.new)
    assert box.settings.is_symlink() and real.stat().st_mode & 0o777 == 0o600
    assert line(box)["command"] == cmd(box.new)
    assert [p.name for p in box.tmp.glob("*.tmp*")] == []


def test_a_half_finished_refresh_never_loses_the_users_line(box, monkeypatch):
    cloud_status.install(box.settings, cmd(box.old))
    real = cloud_status._replace_file

    def fail_on_memory(path, *a):
        if path.name == cloud_status._PREV_NAME:
            raise OSError("disk full")
        return real(path, *a)
    monkeypatch.setattr(cloud_status, "_replace_file", fail_on_memory)
    with pytest.raises(OSError):
        cloud_status.refresh(box.settings, box.new)
    monkeypatch.setattr(cloud_status, "_replace_file", real)
    newer, newest = box.new.with_name("4.11.0"), box.new.with_name("4.12.0")
    cli(newer), cli(newest)
    assert cloud_status.refresh(box.settings, newer)  # the next upgrade still works
    monkeypatch.setattr(cloud_status, "_replace_file", fail_on_memory)
    with pytest.raises(OSError):
        cloud_status.refresh(box.settings, newest)
    cloud_status.install(box.settings, cmd(box.new.with_name("4.13.0")))  # and so does a login
    cloud_status.restore(box.settings)
    assert line(box) == {"type": "command", "command": "echo mine", "padding": 0}


def test_a_login_without_its_memory_never_remembers_our_own_wrapper(box):
    cloud_status.install(box.settings, cmd(box.old))
    cloud_status._side(box.settings).unlink()
    cloud_status.install(box.settings, cmd(box.new))
    assert json.loads(cloud_status._side(box.settings).read_text())["prev"] is None
    cloud_status.restore(box.settings)
    assert "statusLine" not in json.loads(box.settings.read_text(encoding="utf-8"))


@pytest.mark.parametrize("twice", [False, True])
def test_unescaped_letters_in_the_path_survive(box, twice):
    old, new = box.tmp / "Zoë" / "superlite" / "4.6.1", box.tmp / "Zoë" / "superlite" / "4.7.0"
    cli(old), cli(new)
    cloud_status.install(box.settings, cmd(old))
    data = json.loads(box.settings.read_text(encoding="utf-8"))
    if twice:
        data["note"] = cmd(old)
    text = json.dumps(data, ensure_ascii=False, indent=None if not twice else 2) + "\n"
    box.settings.write_text(text, encoding="utf-8")
    assert cloud_status.refresh(box.settings, new)
    data["statusLine"]["command"] = cmd(new)
    want = json.dumps(data, ensure_ascii=False, indent=None if not twice else 2) + "\n"
    assert box.settings.read_text(encoding="utf-8") == want


def test_a_change_saved_meanwhile_is_kept(box, monkeypatch):
    cloud_status.install(box.settings, cmd(box.old))
    real = cloud_status.shutil.copymode

    def busy(src, dst):  # claude code saves its settings while ours are being written
        real(src, dst)
        box.settings.write_text('{"model": "just changed"}')
    monkeypatch.setattr(cloud_status.shutil, "copymode", busy)
    assert cloud_status.refresh(box.settings, box.new) is False
    assert box.settings.read_text() == '{"model": "just changed"}'


def test_a_logout_during_a_refresh_waits_and_still_restores(box, monkeypatch):
    cloud_status.install(box.settings, cmd(box.old))
    real, out = cloud_status.base._win_retry, threading.Thread(target=cloud_status.restore, args=(box.settings,))

    def logout_now(fn):  # right before the file is replaced
        if out.ident is None:
            out.start()
            out.join(0.5)
        return real(fn)
    monkeypatch.setattr(cloud_status.base, "_win_retry", logout_now)
    cloud_status.refresh(box.settings, box.new)
    out.join(20)
    assert not out.is_alive()
    assert box.settings.read_bytes() == ORIG.encode()
    assert not cloud_status._side(box.settings).exists()


def test_the_same_command_elsewhere_in_the_file_is_not_touched(box):
    cloud_status.install(box.settings, cmd(box.old))
    data = {"note": cmd(box.old), **json.loads(box.settings.read_text(encoding="utf-8"))}
    text = json.dumps(data)
    head, tail = text.rsplit(json.dumps(cmd(box.old)), 1)
    box.settings.write_text(head + json.dumps(cmd(box.old)).replace("/", "\\/") + tail)
    assert cloud_status.refresh(box.settings, box.new)
    got = json.loads(box.settings.read_text(encoding="utf-8"))
    assert got["note"] == cmd(box.old) and got["statusLine"]["command"] == cmd(box.new)


def test_a_memory_that_names_our_own_wrapper_is_no_previous_line(box, monkeypatch):
    """An older login could remember our wrapper as the user's line: it would then start itself."""
    cloud_status.install(box.settings, cmd(box.old))
    side = cloud_status._side(box.settings)
    mem = json.loads(side.read_text())
    mem.update(prev={"type": "command", "command": cmd(box.old)}, had=True, orig=mem["written"])
    side.write_text(json.dumps(mem))
    monkeypatch.setenv("CLAUDE_HOME", str(box.settings.parent))
    monkeypatch.setattr(cloud_status.subprocess, "run", lambda *a, **k: pytest.fail("started itself"))
    assert cloud_status._prev_output("{}") == ""
    assert cloud_status.refresh(box.settings, box.new)
    cloud_status.restore(box.settings)
    assert "statusLine" not in json.loads(box.settings.read_text(encoding="utf-8"))


@pytest.mark.parametrize("damaged", ["", "{broken", "[]"])
def test_a_damaged_memory_still_lets_refresh_and_logout_work(box, damaged):
    cloud_status.install(box.settings, cmd(box.old))
    cloud_status._side(box.settings).write_text(damaged)
    assert cloud_status.refresh(box.settings, box.new)
    cloud_status._side(box.settings).write_text(damaged)
    cloud_status.install(box.settings, cmd(box.new))  # a login with the same command
    cloud_status.restore(box.settings)
    data = json.loads(box.settings.read_text(encoding="utf-8"))
    assert "statusLine" not in data and data["model"] == "opus"
    assert not cloud_status._side(box.settings).exists()


@pytest.mark.parametrize("text", ['{"statusLine": {"type": "command", "command": "echo other"}}', '{"model": "x"}', ""])
def test_logout_keeps_what_the_user_set_after_the_login(box, text):
    cloud_status.install(box.settings, cmd(box.old))
    box.settings.write_text(box.settings.read_text(encoding="utf-8") + " ", encoding="utf-8")
    cloud_status.refresh(box.settings, box.new)  # an edited file: no byte-for-byte restore any more
    box.settings.write_text(text)
    cloud_status.restore(box.settings)
    assert box.settings.read_text() == text
    assert not cloud_status._side(box.settings).exists()


def test_a_change_saved_while_windows_blocks_the_replace_is_kept(box, monkeypatch):
    cloud_status.install(box.settings, cmd(box.old))

    def blocked_once(fn):  # as on Windows: another process holds the file, saves it, lets go; then the retry
        with monkeypatch.context() as m:
            m.setattr(cloud_status.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError()))
            with pytest.raises(PermissionError):
                fn()
        box.settings.write_text('{"model": "just changed"}')
        return fn()
    monkeypatch.setattr(cloud_status.base, "_win_retry", blocked_once)
    assert cloud_status.refresh(box.settings, box.new) is False
    assert box.settings.read_text() == '{"model": "just changed"}'


def test_a_logout_with_nothing_to_restore_writes_nothing(box):
    box.settings.unlink()
    box.settings.parent.rmdir()
    cloud_status.restore(box.settings)
    assert not box.settings.parent.exists()


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, reason="file modes")
def test_cloud_logout_works_with_a_read_only_claude_folder(box):
    home = box.tmp / "home"
    env = {**os.environ, "CLAUDE_HOME": str(box.settings.parent), "SUPERLITE_HOME": str(home), "HOME": str(box.tmp)}
    box.settings.parent.chmod(0o555)
    try:
        r = subprocess.run([sys.executable, str(ROOT / "skills" / "swarm" / "scripts" / "cloud.py"), "logout"],
                           capture_output=True, text=True, env=env, cwd=box.tmp, timeout=60)
    finally:
        box.settings.parent.chmod(0o755)
    assert (r.returncode, r.stdout) == (0, "logged out\n"), r.stderr


def test_login_and_logout_go_on_without_a_lock_but_a_refresh_waits(box, monkeypatch):
    def no_lock(f):
        raise OSError("no locks on this disk")
    monkeypatch.setattr(cloud_status.base, "_lock", no_lock)
    cloud_status.install(box.settings, cmd(box.old))
    assert line(box)["command"] == cmd(box.old)
    with pytest.raises(OSError):
        cloud_status.refresh(box.settings, box.new)
    assert line(box)["command"] == cmd(box.old)
    cloud_status.restore(box.settings)
    assert box.settings.read_bytes() == ORIG.encode()


@pytest.mark.parametrize("was, now, moves", [
    ("cache/a/superlite/4.8.0-rc1", "cache/a/superlite/4.8.0", True),
    ("cache/a/superlite/4.8.0-rc.2", "cache/a/superlite/4.8.0-rc.10", True),
    ("cache/a/superlite/4.8.0", "cache/a/superlite/4.8.0-rc1", False),
    ("cache/a/superlite/4.8.0", "cache/b/superlite/4.9.0", True),  # reinstalled from another marketplace
    ("cache/a/superlite/4.8.0", "other/a/superlite/4.9.0", False),
    ("cache/a/superlite/4.8.0", "cache/a/other/4.9.0", False),
])
def test_which_version_folder_is_newer(box, was, now, moves):
    cli(box.tmp / was), cli(box.tmp / now)
    assert cloud_status._outdated(cmd(box.tmp / was), box.tmp / now) is moves


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, reason="file modes")
def test_a_read_only_settings_file_is_left_alone(box):
    cloud_status.install(box.settings, cmd(box.old))
    box.settings.chmod(0o444)
    assert cloud_status.refresh(box.settings, box.new) is False
    assert line(box)["command"] == cmd(box.old)


@pytest.mark.skipif(not BASH, reason="bash not available")
@pytest.mark.parametrize("logged_in, host", [(True, None), (False, None), (True, "COPILOT_CLI"),
                                             (True, "CURSOR_PLUGIN_ROOT"), (True, "MUSE_PLUGIN_ROOT")])
@pytest.mark.parametrize("python", [
    lambda box: {"SUPERLITE_PYTHON": sys.executable},
    pytest.param(lambda box: {"SUPERLITE_PYTHON": f"{sys.executable} -I"},
                 marks=pytest.mark.skipif(" " in sys.executable, reason="a path with spaces")),
], ids=["one-word", "two-words"])
def test_the_session_start_hook_repoints(box, logged_in, host, python):
    """The real hook from a real version folder: the next session is enough."""
    shutil.copytree(ROOT / "hooks", box.new / "hooks")
    shutil.copytree(ROOT / "skills" / "swarm" / "scripts", box.new / "skills" / "swarm" / "scripts",
                    dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    if logged_in:
        cloud_status.install(box.settings, cmd(box.old))
    others = ("COPILOT_CLI", "CURSOR_PLUGIN_ROOT", "MUSE_PLUGIN_ROOT")
    env = {**{k: v for k, v in os.environ.items() if k not in others},
           "CLAUDE_HOME": str(box.settings.parent), **python(box)}
    if host:  # another program with a plugin folder of its own: not its settings
        env[host] = "1"
    r = subprocess.run([BASH, str(box.new / "hooks" / "statusline-refresh")], input="{}", capture_output=True,
                       text=True, env=env, cwd=box.tmp, timeout=60)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert line(box)["command"] == (cmd(box.old if host else box.new) if logged_in else "echo mine")
