"""The guard of the adversary tests that run real git: no push can reach a real host, also when a test fails or the
developer's git config rewrites URLs. Import `offline` into a test module to apply it to every test there."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import adversary_actions  # noqa: E402


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No git here can reach a host: no config of this machine, no prompt, no http, no real ssh."""
    for key in ("GIT_SSH_COMMAND", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_ASKPASS", "SSH_ASKPASS"):
        monkeypatch.delenv(key, raising=False)
    # GIT_SSH names no program: a repository that has not set a stand-in (core.sshCommand) gets no ssh at all
    for key, value in (("GIT_CONFIG_GLOBAL", os.devnull), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_TERMINAL_PROMPT", "0"),
                       ("GIT_ALLOW_PROTOCOL", "ssh:file"), ("GIT_SSH", os.devnull)):
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(adversary_actions, "ssh_hostname", lambda name, *_: name, raising=False)  # never the developer's


def stand_in_ssh(repo_dir):
    """The config value that makes "ssh" run the script `ssh.sh` in `repo_dir`, whatever host is named."""
    return f'sh "{(repo_dir / "ssh.sh").as_posix()}"'
