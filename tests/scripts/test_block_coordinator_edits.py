import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "pre-tool"
_GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
BASH = _GIT_BASH if os.name == "nt" and os.path.exists(_GIT_BASH) else shutil.which("bash")
SCRATCH = "/tmp/claude-501/-Users-me-work-app/0000/scratchpad"


@pytest.fixture
def proj(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "pool.json").write_text("{}")
    return tmp_path


def run(proj, tool, tool_input, raw=None, **extra):
    if raw is None:
        raw = json.dumps({"tool_name": tool, "tool_input": tool_input, **extra})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(proj)}
    env.pop("CLAUDE_CODE_SESSION_ID", None)  # the session id comes from the payload only
    return subprocess.run([BASH, str(HOOK)], input=raw, capture_output=True, text=True, env=env)


def bash(proj, cmd, tool="Bash"):
    return run(proj, tool, {"command": cmd})


def test_blocks_coordinator_edit_of_source(proj):
    for tool in ("Edit", "Write"):
        r = run(proj, tool, {"file_path": str(proj / "src" / "app.py")})
        assert r.returncode == 2
    assert run(proj, "NotebookEdit", {"notebook_path": str(proj / "a.ipynb")}).returncode == 2
    assert run(proj, "Write", {"file_path": "src/main.rs"}).returncode == 2
    assert run(proj, "Write", {"file_path": str(proj / "pyproject.toml")}).returncode == 2


def test_message_names_fixer_tiers(proj):
    r = run(proj, "Edit", {"file_path": str(proj / "a.go")})
    for s in ("fixer-sonnet", "fixer-sonnet-high", "fixer-opus",
              "F-<Tn>-<n>", ".superlite/fixes/", "implementer-haiku", "fixing.md"):
        assert s in r.stderr
    incidents = (proj / ".superlite" / "incidents.jsonl").read_text().splitlines()
    assert json.loads(incidents[0])["kind"] == "rule-block"


def test_subagent_allowed(proj):
    r = run(proj, "Edit", {"file_path": str(proj / "src" / "app.py")}, agent_id="a1", agent_type="implementer")
    assert r.returncode == 0 and r.stderr == ""
    assert bash(proj, "sed -i s/a/b/ src/app.py").returncode == 2
    r = run(proj, "Bash", {"command": "sed -i s/a/b/ src/app.py"}, agent_id="a1")
    assert r.returncode == 0


def test_allowed_paths(proj):
    for p in ("docs/plans/x/plan.md", "SPEC.md", "SPEC-v2.md", "docs/guide.md", "docs/a/b/c.md",
              ".superlite/progress.md", ".superlite/fixes/F-T1-1.md", ".superlite/briefs/t1.md",
              str(proj / "docs" / "plans" / "p.md"), "/elsewhere/outside/file.py"):
        assert run(proj, "Write", {"file_path": p}).returncode == 0, p
    assert run(proj, "Write", {"file_path": "docs/code.py"}).returncode == 2


def test_coordinator_can_edit_sandbox_plan_not_code(proj):
    plan = ".superlite/sandboxes/session/topic/docs/plans/prototype.proto.md"
    assert run(proj, "Write", {"file_path": plan}).returncode == 0
    assert run(proj, "Write", {"file_path": ".superlite/sandboxes/session/topic/src/app.py"}).returncode == 2


def test_inactive_run_allowed(tmp_path):
    assert run(tmp_path, "Edit", {"file_path": str(tmp_path / "a.py")}).returncode == 0
    assert bash(tmp_path, "sed -i s/a/b/ a.py").returncode == 0


def test_stable_json_marker_activates_before_wave_0(tmp_path):
    # lint --stable writes stable.json before Wave 0, so the guard is already on when the skeleton is written.
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "stable.json").write_text("{}")
    assert run(tmp_path, "Write", {"file_path": "pyproject.toml"}).returncode == 2


def test_prime_marker_activates(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "prime.md").write_text("x")
    assert run(tmp_path, "Edit", {"file_path": "a.py"}).returncode == 2


@pytest.mark.parametrize("cmd", [
    "sed -i 's/a/b/' src/app.py",
    "sed -i.bak s/a/b/ src/app.py",
    "perl -pi -e 's/a/b/' src/app.py",
    "echo hi | tee src/app.py",
    "tee -a src/app.py < /dev/null",
    "echo hi > src/app.py",
    "echo hi >> src/app.py",
    "cat > src/app.py <<'EOF'\nprint(1)\nEOF",
    "cat <<EOF > src/app.py\nx\nEOF",
    "python3 -c \"open('src/a.py','w').write('x')\"",
    "node -e \"require('fs').writeFileSync('a.js','x')\"",
    "python - <<'EOF'\nfrom pathlib import Path\nPath('a.py').write_text('x')\nEOF",
    "git apply fix.patch",
    "patch -p1 < fix.patch",
    "mv src/a.py src/b.py",
    "cp /tmp/x.py src/a.py",
    "rm src/a.py",
    "ls && rm -f src/a.py",
    "cp /tmp/x.py src/a.py 2>/dev/null",
    "echo \"multi\nline\" > src/a.py",
    "echo \"x\\\"y\" > src/a.py",
    # after a cd, a relative target is read from the folder it leads to
    "cd src && echo x > a.py",
    "cd src && rm a.py",
    "cd src; cp /tmp/x.py a.py",
    "cd {proj}/src && sed -i s/a/b/ a.py",
    "cd .superlite/sandboxes/x && echo x > a.py",
    "cd .superlite && mv ../src/a.py b.py",
    "cd .superlite && echo x > ../src/a.py",
    "cd docs && echo x > code.py",
    "cd {proj} && echo x > src/a.py",
    "cd /tmp && echo x > a.txt && cd {proj}/src && echo x > b.py",
    "cd $HOME && echo x > a.py",
    "cd ~ && echo x > a.py",
    "cd .. && echo x > a.py",
    "cd -P src && echo x > a.py",
    "cd a b && echo x > a.py",
    "cd /tmp && (cd src && rm a.py)",
    "cd /tmp && { cd src; rm a.py; }",
    "CDPATH=./src cd .superlite && echo x > a.json",
    "export CDPATH=./src; cd .superlite; echo x > a.json",
    # a cd the hook cannot follow leaves a relative target with none of the allow rules
    "cd skills/x && cd .. && echo x > SKILL.md",
    "cd skills/x && cd .. && echo x > README.md",
    "(cd skills/x && echo x > SKILL.md)",
    "{ cd skills/x; echo x > SKILL.md; }",
    "pushd skills/x && echo x > SKILL.md",
    "pushd skills/x >/dev/null; echo x > SKILL.md; popd",
    "cd -P skills/x && echo x > SKILL.md",
    "cd -- skills/x && echo x > SKILL.md",
    "cd .. && echo x > README.md",
    "cd -P . && echo x > README.md",
    "cd && echo x > README.md",
    "cd - && echo x > README.md",
    "cd $HOME/x && echo x > README.md",
    "cd . && cd .. && echo x > README.md",
    "cd .. && cd .superlite && echo x > README.md",
    "cd .. && echo x > .agents/n.txt",
    "cd .. && echo x > spikes/n.md",
    "cd .. && cp x README.md",
    "cd .. && tee README.md",
    "cd .. && sed -i s/a/b/ README.md",
    "cd .. && rm README.md",
    "cd .. && mv x README.md",
    "ls && cd skills/x && cd .. && echo x > SKILL.md",
    "cd skills/x && (cd .. ; echo x > SKILL.md)",
    # a . or .. component: the real file is not worked out
    "cd .superlite/. && echo x > orchestrator.json",
    "cd .superlite/. && echo x > feature.json",
    "cd .superlite/./ && echo x > human-replies.jsonl",
    "cd ./.superlite/. && echo x > orchestrator.json",
    "cd .superlite/./sandboxes && echo x > a.py",
    "cd .superlite/sandboxes/./x && echo x > a.py",
    "cd .superlite && echo x > ./sandboxes/./a.py",
    "echo x > .superlite/./orchestrator.json",
    "echo x > .superlite/../src/a.py",
    "echo x > .agents/../src/a.py",
    "echo x > spikes/../src/a.py",
    "cd .superlite && cp x ./../src/a.py",
    # cp -t DIR files: the folder is not the last word, so a root Markdown name does not vouch for it
    "cp -t src README.md",
    "cp -t skills/x SKILL.md",
    "cp -rt src README.md",
    "cp --target-directory=src README.md",
    "cp --target-directory src README.md",
    "cp -tsrc README.md",
    "cd .agents && cp -t ../src x",
    # a quoted path that is one plain word is still a path
    'rm "src/a.py"',
    "rm 'src/a.py'",
    'echo x > "src/a.py"',
    "echo x >> 'src/a.py'",
    "cp a 'src/b.py'",
    'cp "a.py" "src/b.py"',
    'mv "src/a.py" /tmp/x',
    'echo x | tee "src/a.py"',
    'sed -i "s/a/b/" "src/a.py"',
    'cat > "src/a.py" <<\'EOF\'\nx\nEOF',
    'echo x > src/"a.py"',
    'rm "src/my file.py"',
    "echo x > 'src/a b.py'",
    'cp a "src/my dir/b.py"',
    'mv "src/a b.py" /tmp/x',
    # a file called Q is a file: Q is no placeholder
    "rm Q",
    "echo x > Q",
    'echo "$S" > Q',
    'cd "$S" && echo x > out.txt',   # a cd it cannot read leaves the base at the project root
    "cd .agents; echo x > src/a.py",   # a cd into a missing folder fails, so the shell stays at the root
    "cd spikes/new; echo x > README.md",
])
def test_blocks_bash_writes(proj, cmd):
    cmd = cmd.replace("{proj}", str(proj))
    assert bash(proj, cmd).returncode == 2, cmd


def test_blocks_powershell_write(proj):
    assert bash(proj, "'x' | Out-File a.txt > src/a.py", "PowerShell").returncode == 2


@pytest.mark.parametrize("cmd", [
    "cat src/app.py", "grep -rn foo src", "ls -la", "git status", "git log --oneline", "git diff",
    "git commit -m 'fix a > b'", "python3 -m pytest -q", "pytest tests 2>&1 | tail -5",
    "npm test 2>/dev/null", 'bash "$CLI" dispatch implementer t1', 'bash "$CLI" fix F-T1-1 > .superlite/out.txt',
    "echo hi > .superlite/progress.md", "cat > docs/plans/p.md <<'EOF'\nuse a -> b > c\nEOF",
    "sed -n 1,5p src/app.py", "sed -i s/a/b/ .superlite/progress.md", "echo hi > /dev/null",
    "echo hi > /tmp/x.txt", "cp src/a.py /tmp/a.py", "rm -f /tmp/x", "python3 -c \"print(open('a.py').read())\"",
    "echo \"a > b\"", "tee .superlite/log.txt",
    # Redirects are not cp operands; escaped and multi-line quotes hide their '>'.
    "cp src/a.py /tmp/a.py 2>/dev/null", "grep -E \"href=\\\"[^>]*>\" x.html",
    "grep -c \"<li[^>]*>\nfoo\" x.html",
    # after a cd, a relative target is read from the folder it leads to
    "cd .superlite && mv stable.json prime.md pool.json archive/",
    "cd .superlite && mkdir -p archive-1 && mv progress.md incidents.jsonl archive-1/ && ls archive-1",
    "cd {proj}/.superlite && mv stable.json archive/",
    "cd {proj}/docs/plans && echo x > p.md",
    "cd docs && sed -i s/a/b/ guide.md",
    "cd docs/plans; rm -f old.md",
    "cd .superlite && cp pool.json pool.bak",
    "cd .superlite && echo x | tee notes.md",
    f"cd {SCRATCH} && echo x > out.txt",
    f"cd {SCRATCH} && rm -f a.py b.py",
    f"cd {SCRATCH} && python3 -c \"print(1)\" > msgs.txt; sed -n 1,3p msgs.txt",
    f"cd {SCRATCH} && cp /tmp/x.py a.py",
    "cd /tmp && cd {proj}/.superlite && mv stable.json archive/",
    "cd .superlite && cd archive && echo x > a.json",
    "cd docs && cd plans && echo x > p.md",
    "cd .superlite/ && mv stable.json archive/",
    "cd .. && echo x > docs/plans/p.md",
    "cd .. && echo x > .superlite/notes.md",
    # a quoted string that is not one plain word is an unknown path, as an unquoted $VAR is
    'rm -rf "$S/home"',
    'mv "$S/a" "$S/b"',
    'cp ~/x.jpg "$S/photo.jpg"',
    'mise run build > "$S/install.log" 2>&1; echo "exit $?"',
    f'S={SCRATCH}; rm -rf "$S/home" "$S/photos"; ls -A "$S" | wc -l',
    'echo x > "$(pwd)/a.txt"',
    'echo x > "/tmp/a b/x"',
    'rm "$S/my dir"',
    'echo "hello world" > /tmp/x.txt',
    'git commit -m "fix a b" && rm "/tmp/my file.txt"',
    'rm "/tmp/x.txt"',
    "cp 'a' '/tmp/b.py'",
    # an operator or a space inside quotes stays inside one word
    'echo x > "docs/plans/$f.md"',
    'echo x > ".superlite/$f.json"',
    'echo "a > b" > /tmp/o.txt',
    'echo "a; rm src/a.py" > /tmp/o.txt',
    'git commit -m "fix src/a.py > b" && ls',
    'cp "/tmp/a b.txt" /tmp/c.txt',
    'echo "x" > /tmp/""o.txt',
    # cp -t outside the project
    "cp -t /tmp README.md", "cp -rt /tmp x.md", "cp --target-directory=/tmp README.md",
])
def test_allows_bash_reads_and_safe_writes(proj, cmd, tmp_path_factory):
    # A cd is followed only into a folder that exists, so make the ones the cases use.
    for d in ("docs/plans", ".superlite/archive", ".agents", "spikes"):
        (proj / d).mkdir(parents=True, exist_ok=True)
    scratch = tmp_path_factory.mktemp("scratchpad")
    cmd = cmd.replace("{proj}", str(proj)).replace(SCRATCH, str(scratch))
    r = bash(proj, cmd)
    assert r.returncode == 0, cmd


def test_other_tools_ignored(proj):
    assert run(proj, "Read", {"file_path": str(proj / "a.py")}).returncode == 0


def test_monitor_command_is_checked_like_bash(proj):
    def monitor(cmd):
        return run(proj, "Monitor", {"command": cmd, "description": "d", "timeout_ms": 1000})
    assert monitor("echo x > src/a.py").returncode == 2
    r = monitor("echo x >> .superlite/human-replies.jsonl")
    assert r.returncode == 2 and "never written directly" in r.stderr
    assert monitor("tail -f .superlite/run.log | grep --line-buffered ERROR").returncode == 0
    assert run(proj, "Monitor", {"ws": {"url": "wss://example.com"}, "description": "d"}).returncode == 0


def test_batch_guard_denies_mismatched_implementer(proj):
    (proj / ".superlite" / "dispatch.json").write_text(
        json.dumps({"batches": [["T1", "T2"], ["T3"]], "lines": ["T1,T2 fresh", "T3 fresh"]}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "implementer", "prompt": "Build T1,T2,T3 now"})
    assert r.returncode == 2
    assert "Printed batches" in r.stderr
    assert "T1 T2" in r.stderr or "T1,T2" in r.stderr.replace(",", " ")


def test_batch_guard_allows_exact_batch(proj):
    (proj / ".superlite" / "dispatch.json").write_text(
        json.dumps({"batches": [["T1", "T2"], ["T3"]]}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "implementer", "prompt": "Your batch: T2 and T1 in order"})
    assert r.returncode == 0, r.stderr


def test_batch_guard_allows_prime_listing_all_tasks(proj):
    """Fresh spawn pastes the shared prime (lists every stable task) and waits for READY."""
    (proj / ".superlite" / "dispatch.json").write_text(
        json.dumps({"batches": [["T1", "T2"], ["T3"], ["T4", "T5"]]}),
        encoding="utf-8",
    )
    prime = (
        "# superlite prime (slim)\n"
        "### T1 Title\n### T2 Title\n### T3 Title\n### T4 Title\n### T5 Title\n"
        "Reply READY after reading this prime, then wait for your task.\n"
    )
    r = run(proj, "Task", {"subagent_type": "implementer", "prompt": prime})
    assert r.returncode == 0, r.stderr


def test_batch_guard_denies_empty_implementer(proj):
    (proj / ".superlite" / "dispatch.json").write_text(
        json.dumps({"batches": [["T1", "T2"], ["T3"]]}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "implementer", "prompt": "Go implement whatever is ready"})
    assert r.returncode == 2
    assert "Printed batches" in r.stderr


def test_batch_guard_allows_t0_wave0_line(proj):
    (proj / ".superlite" / "dispatch.json").write_text(
        json.dumps({"batches": [["T0"], ["T1", "T2"]], "lines": ["T0 wave0", "T1,T2 fresh"]}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "implementer-haiku", "prompt": "Wave 0 brief for T0 only"})
    assert r.returncode == 0, r.stderr


def test_question_guard_denies_fixer_while_waiting(proj):
    (proj / ".superlite" / "questions.json").write_text(
        json.dumps({"waiting": {"T2": {"agent": "a1"}}}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "fixer-sonnet", "prompt": "Fix T2 which is blocked"})
    assert r.returncode == 2
    assert "answer the implementer" in r.stderr.lower()


def test_tier_guard_denies_low_fixer(proj):
    (proj / ".superlite" / "blocked.json").write_text(
        json.dumps({"blocked": {"T2": {"tier": "opus"}}}),
        encoding="utf-8",
    )
    r = run(proj, "Task", {"subagent_type": "fixer-sonnet", "prompt": "Fix BLOCKED T2"})
    assert r.returncode == 2
    assert "opus" in r.stderr.lower()


def test_gate_blocks_new_name(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "orchestrator.json").write_text('{"mode": "human", "approved": false}')
    for cmd in ("bash x/superlite-cli dispatch --plan p", 'bash "$CLI" dispatch --plan p',
                "bash ${CLI} assign t1", "bash skills/swarm/scripts/superlite-cli wave0"):
        assert bash(tmp_path, cmd).returncode == 2, cmd
    assert bash(tmp_path, "bash x/superlite-cli plan_tools lint --plan p").returncode == 0


def test_gate_blocks_every_launcher_form(tmp_path):
    (tmp_path / ".superlite").mkdir()
    (tmp_path / ".superlite" / "orchestrator.json").write_text('{"mode": "human", "approved": false}')
    for tool in ("dispatch", "assign", "wave0", "checkpoint", "finish", "build_prime"):
        for form in ("superlite-cli %s", 'bash "/a b/skills/swarm/scripts/superlite-cli" %s', '"$CLI" %s',
                     "${CLI} %s", 'bash "$CLI" %s', 'bash "${CLI}" %s',
                     "cd d && bash ./skills/swarm/scripts/superlite-cli %s", "FOO=1 bash ./x/superlite-cli %s"):
            cmd = form % tool
            assert bash(tmp_path, cmd).returncode == 2, cmd
    for cmd in ("superlite-cli orchestrator status", "superlite-cli task T1", 'bash "$CLI" task T1'):
        assert bash(tmp_path, cmd).returncode == 0, cmd


def test_one_process_per_bash_call(proj):
    """pre-tool runs the unsafe-kill, coordinator and test-run guards in that order; the first denial wins."""
    data = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert sum("Bash" in e["matcher"].split("|") for e in data) == 1
    r = bash(proj, "pytest tests && " + "pk" + "ill -f node")
    assert r.returncode == 2 and "by name or pattern" in r.stderr and r.stdout == ""
    r = bash(proj, "echo x > src/app.py && pytest tests")
    assert r.returncode == 2 and "must not write project code" in r.stderr
    r = bash(proj, "pytest")
    out = json.loads(r.stdout)
    assert r.returncode == 0
    assert "run_tests --full" in out["hookSpecificOutput"]["updatedInput"]["command"]


def test_allows_notes_and_root_markdown(proj):
    for p in ("spikes/COMPARISON.md", "spikes/a/notes.md", ".agents/handoffs/x.md", ".agents/PROGRESS-app.md",
              ".agents/a/b/c.txt", "README.md", "CHANGELOG.md", str(proj / "spikes" / "COMPARISON.md")):
        for tool in ("Edit", "Write"):
            assert run(proj, tool, {"file_path": p}).returncode == 0, (tool, p)


def test_blocks_code_beside_the_notes_folders(proj):
    # Markdown passes at the root and in spikes/ only: SKILL.md and agents/*.md are product code.
    for p in ("spikes/run-all.sh", "spikes/a/run.py", "src/README.md", "skills/x/SKILL.md", "agents/x.md",
              "handoffs/x.md", "app/pyproject.toml", "typos.toml", "Makefile", "docs/code.py",
              ".superlite/sandboxes/x/notes.md", str(proj / "src" / "README.md")):
        assert run(proj, "Write", {"file_path": p}).returncode == 2, p


@pytest.mark.parametrize("path", [
    ".superlite/./orchestrator.json", ".superlite/sandboxes/../orchestrator.json", ".superlite/x/../feature.json",
    ".superlite/./sandboxes/a.py", ".superlite/../src/a.py", ".agents/../src/a.py", "spikes/../src/a.md",
    "spikes/../a.md", "docs/plans/../../src/a.py", "docs/../src/a.md", ".superlite/./notes.md", "docs/./a.md",
    "././src/a.py",
])
def test_blocks_a_path_with_a_dot_component(proj, path):
    for tool in ("Edit", "Write"):
        assert run(proj, tool, {"file_path": path}).returncode == 2, (tool, path)


def test_dot_component_matters_only_in_a_run_and_for_protected_files(proj):
    (proj / ".superlite" / "pool.json").unlink()
    assert run(proj, "Write", {"file_path": "src/./a.py"}).returncode == 0
    assert run(proj, "Write", {"file_path": "docs/../a.md"}).returncode == 0
    assert bash(proj, "echo x > src/./a.py").returncode == 0
    for path in (".superlite/./orchestrator.json", ".superlite/x/../human-replies.jsonl"):
        r = run(proj, "Write", {"file_path": path})
        assert r.returncode == 2 and "never written directly" in r.stderr, path


@pytest.mark.parametrize("name", ["orchestrator.json", "feature.json", "human-replies.jsonl"])
def test_protected_files_stay_blocked(proj, name):
    assert run(proj, "Write", {"file_path": f".superlite/{name}"}).returncode == 2
    r = bash(proj, f"python3 - <<'EOF'\np = '.superlite/{name}'\nopen(p, 'w').write('x')\nEOF")
    assert r.returncode == 2 and "never written directly" in r.stderr
    r = bash(proj, f"cd .superlite && echo x > {name}")
    assert r.returncode == 2 and "never written directly" in r.stderr


@pytest.mark.parametrize("name", ["orchestrator.json", "feature.json", "human-replies.jsonl"])
@pytest.mark.parametrize("fmt", [
    'echo x > "$PWD/.superlite/{}"',
    "echo x > $PWD/.superlite/{}",
    'cp x "${{P}}/.superlite/{}"',
    'echo x > "$P"/.superlite/{}',
    'echo x > "$P/.superlite"/{}',
    'echo x > "$P"/.superlite/"{}"',
    'echo x > "$P"/"$Q"/.superlite/{}',
    'echo x >> "$P"/.superlite/{}',
    'echo x | tee "$P"/.superlite/{}',
    'cp x "$P"/.superlite/{}',
    'cp x "$P/.superlite"/{}',
    'echo x > "$P"/.SuperLite/{}',
    'cd .superlite && echo x > "$P"/.superlite/{}',
])
def test_blocks_a_protected_file_under_an_unknown_folder(proj, name, fmt):
    r = bash(proj, fmt.format(name))
    assert r.returncode == 2 and "never written directly" in r.stderr, fmt


def test_blocks_a_protected_file_under_an_unknown_folder_without_a_run(proj):
    (proj / ".superlite" / "pool.json").unlink()
    for name in ("orchestrator.json", "feature.json", "human-replies.jsonl"):
        for cmd in (f'echo x > "$P"/.superlite/{name}', f"echo x > $P/.superlite/{name}"):
            r = bash(proj, cmd)
            assert r.returncode == 2 and "never written directly" in r.stderr, cmd


@pytest.mark.parametrize("cmd", [
    # an empty pair of quotes, or a quoted piece inside a word, does not hide the word
    'echo x > sr""c/a.py',
    'echo x > src/a"".py',
    "echo x > src/''a.py",
    'rm src/a"".py',
    "rm sr''c/a.py",
    'cp x src/a""',
    'tee src/a"".py',
    'mv x src/a"".py',
    'sed -i s/a/b/ src/a"".py',
    'cd .superlite && cat > orch""estrator.json',
    'cd .superlite && echo x > feature.json""',
    'echo x > .superlite/human-repl""ies.jsonl',
    # a quoted piece with a $ keeps the text before it: src/ is still project code
    'echo x > "src/$f.py"',
    'cp x "src/$f.py"',
    'rm -rf "src/$d"',
    'sed -i "s/$x/y/" "src/$f"',
    'echo x > src/"$f"',
    'echo x > src/"$f".py',
    'rm src/"$f"',
    'rm -rf src/"$d"',
    'cp x src/"$f"',
    'mv x src/"a$f"',
    'tee src/"$f"',
    "echo x > src/'$f'*",
    'sed -i s/a/b/ src/"$f"',
    'echo x > "src"/"$f"',
])
def test_blocks_a_word_broken_up_by_quotes(proj, cmd):
    r = bash(proj, cmd)
    assert r.returncode == 2, cmd
    protected = any(s in cmd for s in ("estrator", "feature.json", "ies.jsonl"))
    assert ("never written directly" in r.stderr) == protected, cmd


def test_incident_line_stays_valid_json(proj):
    for cmd in ('echo x > "src/$f.py"', 'echo x > src/"$f"', 'rm -rf "src/my dir/$f"', 'echo x > "$P"/.superlite/orchestrator.json'):
        assert bash(proj, cmd).returncode == 2, cmd
    lines = (proj / ".superlite" / "incidents.jsonl").read_text().splitlines()
    assert len(lines) == 4
    rows = [json.loads(line) for line in lines]
    assert rows[0]["target"] == "> src/$"
    assert rows[2]["target"] == "rm src/my dir/$"


def test_many_quoted_variables_are_decided_quickly(proj):
    import time

    cmd = "mkdir -p " + " ".join(f'"$S/f{i}"' for i in range(1500)) + " && echo done"
    t = time.perf_counter()
    assert bash(proj, cmd).returncode == 0
    assert time.perf_counter() - t < 3
    t = time.perf_counter()  # with a session id the run-claim check runs too
    assert run(proj, "Bash", {"command": cmd}, session_id="s1").returncode == 0
    assert time.perf_counter() - t < 3


# --- session ownership and stop: a run gates only the session that owns it -----------------------------------

def _edit(proj, sid=None):
    extra = {"session_id": sid} if sid else {}
    return run(proj, "Edit", {"file_path": str(proj / "src" / "app.py")}, **extra)


def _claim(proj, sid, cmd='bash "$CLI" dispatch --plan docs/plans/p.md'):
    return run(proj, "Bash", {"command": cmd}, session_id=sid)


def test_other_session_not_gated_by_owned_run(proj):
    _claim(proj, "owner-1")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "owner-1"
    assert _edit(proj, "owner-1").returncode == 2
    assert _edit(proj, "other-2").returncode == 0
    assert run(proj, "Bash", {"command": "sed -i s/a/b/ src/app.py"}, session_id="other-2").returncode == 0


def test_unowned_run_still_gates_every_session(proj):
    assert _edit(proj, "any").returncode == 2
    assert _edit(proj).returncode == 2


def test_claim_commands(proj):
    for i, cmd in enumerate(('bash "$CLI" build_prime --plan p.md', "superlite-cli wave0",
                             'bash "$CLI" plan_tools lint --plan p.md --spec S.md --stable')):
        _claim(proj, f"s{i}", cmd)
        assert (proj / ".superlite" / "run-owner").read_text().strip() == f"s{i}", cmd
    _claim(proj, "nope", 'bash "$CLI" plan_tools lint --plan p.md')  # lint without --stable does not claim
    _claim(proj, "nope", "echo dispatch")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "s2"


def test_subagent_does_not_claim(proj):
    run(proj, "Bash", {"command": "superlite-cli dispatch"}, session_id="sub", agent_id="a1")
    assert not (proj / ".superlite" / "run-owner").exists()


def test_nested_worktree_session_not_gated(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')  # up_to_run finds the parent run by it
    _claim(proj, "owner-1")
    wt = proj / ".claude" / "worktrees" / "side"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")

    def edit_in_wt(sid):
        raw = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(wt / "a.py")},
                          "session_id": sid, "cwd": str(wt)})
        return run(wt, None, None, raw=raw)

    assert edit_in_wt("owner-1").returncode == 2  # the parent run is found and gates its owner
    assert edit_in_wt("side-2").returncode == 0


def test_env_assignment_prefix_claims(proj):
    _claim(proj, "owner-1")
    _claim(proj, "new-2", 'SUPERLITE_PYTHON=python3 bash "$CLI" dispatch --plan p.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"
    _claim(proj, "new-3", 'A=1 B="x y" superlite-cli wave0')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3"


def test_nested_worktree_claim_targets_its_own_run(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    _claim(proj, "hub-1")
    wt = proj / ".claude" / "worktrees" / "side"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")

    def call(tool, tool_input, sid):
        raw = json.dumps({"tool_name": tool, "tool_input": tool_input, "session_id": sid, "cwd": str(wt)})
        return run(wt, None, None, raw=raw)

    assert call("Bash", {"command": 'bash "$CLI" build_prime --plan docs/plans/p.md'}, "side-2").returncode == 0
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"  # the hub run keeps its owner
    assert (wt / ".superlite" / "run-owner").read_text().strip() == "side-2"
    assert _edit(proj, "hub-1").returncode == 2  # the hub coordinator is still gated
    (wt / ".superlite" / "prime.md").write_text("prime")  # what build_prime writes in the worktree
    assert call("Edit", {"file_path": str(wt / "src" / "a.py")}, "side-2").returncode == 2
    assert call("Edit", {"file_path": str(wt / "src" / "a.py")}, "hub-1").returncode == 0


def test_nested_worktree_run_uses_its_own_state_for_checks(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    (proj / ".superlite" / "dispatch.json").write_text(json.dumps({"batches": [["T9"]]}))
    _claim(proj, "hub-1")
    wt = proj / ".claude" / "worktrees" / "side"
    (wt / ".superlite").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    (wt / ".superlite" / "prime.md").write_text("prime")
    (wt / ".superlite" / "run-owner").write_text("side-2\n")
    (wt / ".superlite" / "dispatch.json").write_text(json.dumps({"batches": [["T1"]]}))

    def call(tool, tool_input):
        raw = json.dumps({"tool_name": tool, "tool_input": tool_input, "session_id": "side-2", "cwd": str(wt)})
        return run(wt, None, None, raw=raw)

    assert call("Task", {"subagent_type": "implementer", "prompt": "Your batch: T1"}).returncode == 0
    assert call("Task", {"subagent_type": "implementer", "prompt": "Your batch: T9"}).returncode == 2  # hub-only
    assert call("Write", {"file_path": str(wt / ".superlite" / "stopped.md")}).returncode == 0
    assert call("Write", {"file_path": str(wt / "src" / "a.py")}).returncode == 2
    assert call("Write", {"file_path": str(proj / ".superlite" / "orchestrator.json")}).returncode == 2


def test_quoted_claim_words_still_claim(proj):
    _claim(proj, "owner-1")
    _claim(proj, "new-2", 'bash "$CLI" "dispatch" --plan p.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"
    _claim(proj, "new-3", 'bash "$CLI" plan_tools lint --plan p.md "--stable"')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3"
    _claim(proj, "nope", 'git commit -m "superlite-cli dispatch"')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3"


def test_cd_into_worktree_claims_the_worktree_run(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    (proj / ".git").mkdir()
    _claim(proj, "hub-1")
    wt = proj / ".claude" / "worktrees" / "side"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    r = _claim(proj, "side-2", 'cd .claude/worktrees/side && bash "$CLI" dispatch --plan docs/plans/p.md')
    assert r.returncode == 0
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (wt / ".superlite" / "run-owner").read_text().strip() == "side-2"
    for amb in ('cd "$W" && bash "$CLI" dispatch', 'cd a && cd b && bash "$CLI" dispatch',
                'pushd x && bash "$CLI" dispatch', 'cd .. && bash "$CLI" dispatch'):
        _claim(proj, "amb-3", amb)
        assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1", amb


def test_claim_elsewhere_does_not_move_this_calls_checks(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    (proj / ".git").mkdir()
    _claim(proj, "hub-1")
    wt = proj / ".claude" / "worktrees" / "side"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    cmd = f'sed -i s/a/b/ {proj}/src/a.py; cd .claude/worktrees/side && bash "$CLI" dispatch --plan docs/plans/p.md'
    assert _claim(proj, "hub-1", cmd).returncode == 2
    assert not (wt / ".superlite" / "run-owner").exists()  # denied: nothing claimed


def test_worktree_run_gated_when_hub_has_no_superlite(tmp_path):
    (tmp_path / ".git").mkdir()
    wt = tmp_path / ".claude" / "worktrees" / "side"
    (wt / ".superlite").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    (wt / ".superlite" / "prime.md").write_text("prime")
    (wt / ".superlite" / "run-owner").write_text("side-2\n")
    raw = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(wt / "src" / "a.py")},
                      "session_id": "side-2", "cwd": str(wt)})
    assert run(tmp_path, None, None, raw=raw).returncode == 2


def test_resume_without_session_id_rearms_guard(proj):
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    assert _edit(proj).returncode == 0
    assert run(proj, "Bash", {"command": 'bash "$CLI" dispatch --plan p.md'}).returncode == 0
    assert (proj / ".superlite" / "stopped.prev.md").read_text() == "note\n"
    assert not (proj / ".superlite" / "run-owner").exists()
    assert _edit(proj).returncode == 2


def _hub_and_worktree(proj, wt_run=False):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    (proj / ".git").mkdir()
    _claim(proj, "hub-1")
    wt = proj / ".claude" / "worktrees" / "side"
    (wt / ".superlite").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    if wt_run:
        (wt / ".superlite" / "prime.md").write_text("prime")
        (wt / ".superlite" / "run-owner").write_text("side-old\n")
        (wt / ".superlite" / "stopped.md").write_text("note\n")
    return wt


def test_lint_claims_the_plans_checkout(proj):
    wt = _hub_and_worktree(proj)
    r = _claim(proj, "side-2", 'superlite-cli plan_tools lint --stable --plan .claude/worktrees/side/docs/plans/p.md')
    assert r.returncode == 0
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (wt / ".superlite" / "run-owner").read_text().strip() == "side-2"
    _claim(proj, "side-3", 'bash "$CLI" dispatch --plan "$P/p.md"')  # unknown plan folder: no claim
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"


def test_claim_into_other_checkout_still_checks_writes(proj):
    wt = _hub_and_worktree(proj, wt_run=True)
    r = _claim(proj, "side-2", 'cd .claude/worktrees/side && bash "$CLI" dispatch; sed -i s/a/b/ src/app.py')
    assert r.returncode == 2
    assert (wt / ".superlite" / "run-owner").read_text() == "side-old\n"
    assert (wt / ".superlite" / "stopped.md").exists()


def test_claim_into_sibling_worktree_checks_its_writes(proj):
    (proj / ".git").mkdir()
    a = proj / ".claude" / "worktrees" / "A"
    b = proj / ".claude" / "worktrees" / "B"
    for wt, owner in ((a, "a-1"), (b, "b-1")):
        (wt / ".superlite").mkdir(parents=True)
        (wt / ".git").write_text("gitdir: elsewhere\n")
        (wt / ".superlite" / "prime.md").write_text("prime")
        (wt / ".superlite" / "run-owner").write_text(f"{owner}\n")
    (b / ".superlite" / "stopped.md").write_text("note\n")
    cmd = f'cd {b} && bash "$CLI" dispatch --plan docs/plans/p.md; sed -i s/a/b/ src/app.py'
    raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "session_id": "a-1", "cwd": str(a)})
    assert run(proj, None, None, raw=raw).returncode == 2
    assert (b / ".superlite" / "run-owner").read_text() == "b-1\n"
    assert (b / ".superlite" / "stopped.md").exists()


def test_build_prime_out_and_dispatch_pool_claim_their_checkout(proj):
    wt = _hub_and_worktree(proj)
    _claim(proj, "side-2", 'bash "$CLI" build_prime --plan .claude/worktrees/side/docs/plans/p.md '
                           '--out .claude/worktrees/side/.superlite/prime.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (wt / ".superlite" / "run-owner").read_text().strip() == "side-2"
    _claim(proj, "side-3", 'superlite-cli dispatch --pool .claude/worktrees/side/.superlite/pool.json')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (wt / ".superlite" / "run-owner").read_text().strip() == "side-3"
    _claim(proj, "side-4", 'bash "$CLI" build_prime --out "$X/prime.md"')  # unknown output folder: no claim
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"


def test_claim_without_superlite_dir_still_checks_writes(tmp_path):
    r = _claim(tmp_path, "owner-1", 'bash "$CLI" build_prime --plan docs/plans/p.md; sed -i s/a/b/ src/app.py')
    assert r.returncode == 2
    assert not (tmp_path / ".superlite" / "run-owner").exists()


def test_worktree_run_protects_files_through_variable_paths(tmp_path):
    (tmp_path / ".git").mkdir()
    wt = tmp_path / ".claude" / "worktrees" / "side"
    (wt / ".superlite").mkdir(parents=True)
    (tmp_path / ".superlite").mkdir()  # idle hub
    (wt / ".git").write_text("gitdir: elsewhere\n")
    (wt / ".superlite" / "prime.md").write_text("prime")
    cmd = 'P=.; echo x > "$P/.superlite"/orchestrator.json'
    for sid in ("side-2", "other-3"):
        raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "session_id": sid, "cwd": str(wt)})
        assert run(tmp_path, None, None, raw=raw).returncode == 2, sid


def test_help_invocations_do_not_claim(proj):
    _claim(proj, "owner-1")
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    for cmd in ("superlite-cli dispatch --help", 'bash "$CLI" build_prime -h', 'bash "$CLI" dispatch "--help"',
                'bash "$CLI" plan_tools lint --stable --help'):
        _claim(proj, "other-2", cmd)
        assert (proj / ".superlite" / "run-owner").read_text().strip() == "owner-1", cmd
        assert (proj / ".superlite" / "stopped.md").exists(), cmd
    _claim(proj, "new-3", 'superlite-cli dispatch --help; bash "$CLI" dispatch --plan p.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3"


def test_next_commands_words_do_not_leak_into_the_claim(proj):
    wt = _hub_and_worktree(proj)
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    _claim(proj, "new-2", "superlite-cli dispatch; echo --help")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"
    assert not (proj / ".superlite" / "stopped.md").exists()
    _claim(proj, "new-3", "superlite-cli dispatch\necho --plan .claude/worktrees/side/docs/plans/p.md")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3"
    assert not (wt / ".superlite" / "run-owner").exists()


def test_subshell_cd_does_not_move_the_claim(proj):
    wt = _hub_and_worktree(proj, wt_run=True)
    _claim(proj, "new-2", '(cd .claude/worktrees/side && :); superlite-cli dispatch --plan docs/plans/p.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (wt / ".superlite" / "run-owner").read_text() == "side-old\n"


def test_build_prime_claims_the_folder_it_writes(proj):
    (proj / ".git").mkdir()
    _claim(proj, "hub-1")
    app = proj / "app"
    app.mkdir()
    raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": 'bash "$CLI" build_prime --plan ../docs/plans/p.md'},
                      "session_id": "app-2", "cwd": str(app)})
    assert run(proj, None, None, raw=raw).returncode == 0
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"
    assert (app / ".superlite" / "run-owner").read_text().strip() == "app-2"
    (app / ".superlite" / "prime.md").write_text("prime")  # what build_prime writes there
    edit = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(app / "src" / "a.py")},
                       "session_id": "app-2", "cwd": str(app)})
    assert run(proj, None, None, raw=edit).returncode == 2  # later checks select that run
    _claim(proj, "x-3", 'bash "$CLI" build_prime --out /tmp/elsewhere/prime.md')  # not a run folder: no claim
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-1"


def test_dispatch_claims_checkout_root_not_nested_run(proj):
    (proj / ".git").mkdir()
    _claim(proj, "hub-1")
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    app = proj / "app"
    (app / ".superlite").mkdir(parents=True)
    (app / ".superlite" / "prime.md").write_text("prime")
    _claim(proj, "hub-2", "superlite-cli dispatch --plan app/docs/plans/p.md")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "hub-2"
    assert not (proj / ".superlite" / "stopped.md").exists()
    assert not (app / ".superlite" / "run-owner").exists()


def test_cd_dot_does_not_hide_project_paths(proj):
    (proj / ".git").mkdir()
    _claim(proj, "owner-1")
    cmd = f'cd . && bash "$CLI" dispatch; sed -i s/a/b/ {proj}/src/app.py'
    assert _claim(proj, "owner-1", cmd).returncode == 2


def test_worktree_run_cannot_reach_hub_protected_files(proj):
    (proj / ".superlite" / "orchestrator.json").write_text('{"mode": "ai"}')
    wt = proj / ".claude" / "worktrees" / "side"
    (wt / ".superlite").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n")
    (wt / ".superlite" / "prime.md").write_text("prime")
    (wt / ".superlite" / "run-owner").write_text("side-2\n")

    def write(path):
        raw = json.dumps({"tool_name": "Write", "tool_input": {"file_path": path}, "session_id": "side-2", "cwd": str(wt)})
        return run(wt, None, None, raw=raw)

    for path in (f"{proj}/.superlite/./orchestrator.json", f"{proj}/.superlite/x/../feature.json",
                 "../../../.superlite/orchestrator.json"):
        assert write(path).returncode == 2, path


def test_first_build_prime_claims_without_superlite_dir(tmp_path):
    r = _claim(tmp_path, "owner-1", 'bash "$CLI" build_prime --plan docs/plans/p.md')
    assert r.returncode == 0
    assert (tmp_path / ".superlite" / "run-owner").read_text().strip() == "owner-1"
    (tmp_path / ".superlite" / "prime.md").write_text("prime")  # what build_prime then writes
    assert _edit(tmp_path, "owner-1").returncode == 2
    assert _edit(tmp_path, "other-2").returncode == 0


def test_monitor_dispatch_claims(proj):
    _claim(proj, "owner-1")
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    run(proj, "Monitor", {"command": 'bash "$CLI" dispatch --plan p.md'}, session_id="new-2")
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"
    assert not (proj / ".superlite" / "stopped.md").exists()


def test_claiming_call_is_checked_as_coordinator(proj):
    _claim(proj, "owner-1")
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    r = _claim(proj, "owner-1", 'bash "$CLI" dispatch; sed -i s/a/b/ src/app.py')
    assert r.returncode == 2
    assert (proj / ".superlite" / "stopped.md").read_text() == "note\n"  # denied: nothing claimed


def test_rewrite_denial_claims_nothing(proj):
    _claim(proj, "owner-1")
    (proj / ".superlite" / "stopped.md").write_text("note\n")
    r = _claim(proj, "other-2", 'bash "$CLI" dispatch; pytest tests >/dev/null')
    assert r.returncode == 2
    assert (proj / ".superlite" / "run-owner").read_text() == "owner-1\n"
    assert (proj / ".superlite" / "stopped.md").read_text() == "note\n"


def test_stopped_run_releases_guard_and_resume_rearms(proj):
    _claim(proj, "owner-1")
    (proj / ".superlite" / "stopped.md").write_text("stopped\n")
    assert _edit(proj, "owner-1").returncode == 0
    assert _edit(proj).returncode == 0
    _claim(proj, "owner-1")  # resume dispatches again
    assert not (proj / ".superlite" / "stopped.md").exists()
    assert (proj / ".superlite" / "stopped.prev.md").read_text() == "stopped\n"
    assert _edit(proj, "owner-1").returncode == 2


def test_mentioning_claim_commands_does_not_claim(proj):
    _claim(proj, "owner-1")
    for cmd in ('rg "superlite-cli dispatch" docs/', "echo 'superlite-cli wave0'", "grep -r 'build_prime' .",
                'cat x | grep "superlite-cli plan_tools lint --stable"', 'git commit -m "x; superlite-cli dispatch"',
                "echo 'a|superlite-cli wave0'", 'echo "(superlite-cli build_prime)"'):
        _claim(proj, "other-2", cmd)
        assert (proj / ".superlite" / "run-owner").read_text().strip() == "owner-1", cmd
    for cmd in ("cd app && superlite-cli dispatch", 'bash /x/skills/swarm/scripts/superlite-cli build_prime --plan p',
                'CLI=/x/superlite-cli; bash "$CLI" wave0'):
        _claim(proj, "new-3", cmd)
        assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-3", cmd
        _claim(proj, "owner-1")


def test_non_owner_session_keeps_test_rewrite(proj):
    _claim(proj, "owner-1")
    owner = run(proj, "Bash", {"command": "pytest tests"}, session_id="owner-1")
    other = run(proj, "Bash", {"command": "pytest tests"}, session_id="worker-2")
    assert other.returncode == owner.returncode and other.stdout == owner.stdout


def test_multiline_dispatch_claims(proj):
    _claim(proj, "owner-1")
    _claim(proj, "new-2", 'cd app\nbash "$CLI" dispatch --plan p.md')
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"
    _claim(proj, "new-3", 'bash "$CLI" plan_tools lint --plan p.md\necho --stable')  # --stable on another line
    assert (proj / ".superlite" / "run-owner").read_text().strip() == "new-2"


def test_protected_files_ignore_ownership_and_stop(proj):
    sl = proj / ".superlite"
    sl.joinpath("run-owner").write_text("owner-1\n")
    cmd = 'P=.; echo x > "$P/.superlite"/orchestrator.json'
    assert run(proj, "Bash", {"command": cmd}, session_id="other-2").returncode == 2
    sl.joinpath("stopped.md").write_text("note\n")
    assert run(proj, "Bash", {"command": cmd}, session_id="owner-1").returncode == 2


def test_denied_dispatch_claims_nothing(proj):
    sl = proj / ".superlite"
    sl.joinpath("run-owner").write_text("owner-1\n")
    sl.joinpath("stopped.md").write_text("note\n")
    sl.joinpath("orchestrator.json").write_text('{"mode": "human", "approved": false}')
    r = _claim(proj, "other-2")
    assert r.returncode == 2
    assert sl.joinpath("run-owner").read_text() == "owner-1\n"
    assert sl.joinpath("stopped.md").read_text() == "note\n"
