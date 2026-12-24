#!/usr/bin/env python3
"""Which server a git URL reaches, as git and ssh would take it. Asks nobody: ssh is only asked with -G. Stdlib only."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adversary_host as host  # noqa: E402
import base  # noqa: E402


SSH = ("ssh://", "git+ssh://", "ssh+git://")
# the ssh URLs that git and urlsplit read alike: git decodes %xx first, and knows no ? or #
PLAIN = re.compile(r"[a-z+]+://([\w.~+-]+@)?(?P<host>[\w.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]+)?/[^%?#\s]*", re.ASCII)


def _ssh_argv(args: list) -> list:
    """The command line of the ssh git would run with `args`, in git's order of precedence."""
    shell = os.environ.get("GIT_SSH_COMMAND") or \
        base.git("config", "--get", "core.sshCommand", cwd=Path.cwd(), check=False).stdout.strip()
    if shell:  # git's own shell runs it, as it does for a push: an alias gets the arguments the same way
        return ["git", "-c", f"alias.sl-ssh=!{shell}", "sl-ssh", *args]
    return [os.environ.get("GIT_SSH") or "ssh", *args]


def ssh_hostname(name: str, user: str = "", port: int | None = None, run=subprocess.run) -> str:
    """The host git's ssh would connect to for `name`, asked with -G, so without connecting; "" when it cannot say."""
    if name.startswith("-") or user.startswith("-"):
        return ""
    # as git passes them: a `Match user` or `Match port` rule can send the same name elsewhere
    where = ["-p", str(port)] if port else []
    try:
        argv = _ssh_argv(["-G", *where, "--", f"{user}@{name}" if user else name])
        got = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    lines = got.stdout.split("\n") if got.returncode == 0 else []
    return next((x.split()[1].lower() for x in lines if x.startswith("hostname ")), "")


def _ssh_target(url: str) -> tuple:
    """(host, user, port) git would hand to ssh, the host as written: ssh config names are case-sensitive."""
    if "://" not in url:
        scp = host.SCP.fullmatch(url)
        return (scp["host"], url[:scp.start("host")].rstrip("@"), None) if scp else ("", "", None)
    plain = PLAIN.fullmatch(url)
    if not plain:
        return "", "", None
    try:
        parts = urlsplit(url)
        return plain["host"].strip("[]"), parts.username or "", parts.port  # urlsplit would lower the name
    except ValueError:
        return "", "", None


def on_server(url: str, server: str, looked: dict) -> bool:
    """Whether this URL reaches `server`. An ssh host is what ssh's own settings make of it, also when it is spelled
    like the server; `looked` keeps those answers so each host is asked once."""
    def known(name: str) -> bool:
        return host.ALIASES.get(name, name) == server

    if "://" in url and not url.startswith(SSH):
        return known(host.split_url(url)[0])
    target = _ssh_target(url)
    if not target[0]:
        return False
    if target not in looked:
        looked[target] = ssh_hostname(*target)
    return known(looked[target])


def repo_path(url: str) -> str:
    return host.split_url(url)[1].strip("/").removesuffix(".git").lower()


def target(cwd: Path, pr: str, listed=lambda found: False) -> tuple:
    """(host.target, False when ssh could not say which server it is). The server of an ssh remote is the one ssh
    connects to, not the name the remote spells. ssh is not asked about a URL, a public server, or one `listed`."""
    found = host.target(cwd, pr)
    if "://" in pr or found["server"] in ("github.com", "bitbucket.org") or listed(found):
        return found, True
    url = host.remote_url(cwd)
    if "://" in url and not url.startswith(SSH):
        return found, True
    name, user, port = _ssh_target(url)
    real = ssh_hostname(name, user, port) if name else ""
    return (host.named(real, found["repo"], found["pr"]), True) if real else (found, False)
