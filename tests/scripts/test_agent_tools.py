import sys
import types
from pathlib import Path

import pytest

SCRIPTS = str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts")
sys.path.insert(0, SCRIPTS)

REQ = {
    "orchestrate": frozenset("Agent SendMessage Read Write Edit Bash".split()),
    "implement.standard": frozenset("Read Edit Write Bash".split()),
    "review": frozenset("Read Edit Write Bash".split()),
    "research": frozenset("Read Bash WebSearch WebFetch".split()),
    "final_review": frozenset({"Read"}),
}


class FakeErr(ValueError):
    pass


@pytest.fixture(autouse=True)
def fake_roles(monkeypatch, tmp_path):
    m = types.ModuleType("roles")
    m.RolesError = FakeErr
    m.REQUIRED_TOOLS = REQ
    m.ALLOWED_ONLY = {"final_review": frozenset({"Read", "Grep", "Glob"})}
    monkeypatch.setitem(sys.modules, "roles", m)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    return m


import agent_tools  # noqa: E402


def mk(path: Path, body: str, nl="\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body.replace("\n", nl).encode())
    return path


def fm(tools=None, extra=""):
    t = f"tools: {tools}\n" if tools is not None else ""
    return f"---\nname: x\n{t}{extra}---\nbody\n"


def test_search_order(tmp_path):
    cfg = tmp_path / "cfg"
    plug = mk(cfg / "plugins" / "a" / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("x", tmp_path)[0] == plug
    glob = mk(cfg / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("x", tmp_path)[0] == glob
    proj = mk(tmp_path / ".claude" / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("x", tmp_path)[0] == proj


def test_plugin_sorted_first_match(tmp_path):
    cfg = tmp_path / "cfg"
    mk(cfg / "plugins" / "b" / "agents" / "x.md", fm("Read"))
    a = mk(cfg / "plugins" / "a" / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("x", tmp_path)[0] == a


def test_superlite_names_resolve_to_repo():
    p, _ = agent_tools.find_definition("superlite:fixer-opus", Path("/nonexistent"))
    assert p == agent_tools.REPO_AGENTS / "fixer-opus.md" and p.is_file()


def test_path_agent(tmp_path):
    mk(tmp_path / "custom" / "rev.md", fm("Read, Edit, Write, Bash"))
    agent_tools.check("review", "custom/rev.md", tmp_path)


def test_not_found_lists_dirs(tmp_path):
    with pytest.raises(FakeErr) as e:
        agent_tools.check("review", "x", tmp_path)
    assert str(e.value).startswith('agent_roles: cannot check the tools of "x": no definition in')
    assert str(tmp_path / ".claude" / "agents") in str(e.value)


def test_missing_tools_message(tmp_path):
    p = mk(tmp_path / ".claude" / "agents" / "strict.md", fm("Read, Grep").replace("name: x", "name: strict"))
    with pytest.raises(FakeErr) as e:
        agent_tools.check("review", "strict", tmp_path)
    s = str(e.value)
    assert s.startswith('agent_roles: review.agent "strict" lacks tools its role needs: Bash, Edit, Write ')
    assert f"{p}: tools: Grep, Read" in s and "agent_roles unset review agent" in s


def test_yaml_list_tools(tmp_path):
    p = mk(tmp_path / "a.md", "---\ntools:\n  - Read\n  - Edit\n  - Write\n  - Bash\nname: z\n---\n")
    assert agent_tools.parse_tools(p) == frozenset({"Read", "Edit", "Write", "Bash"})
    agent_tools.check("implement.standard", str(p), tmp_path)


def test_no_tools_line_is_none_and_all_tools(tmp_path):
    p = mk(tmp_path / "a.md", fm())
    assert agent_tools.parse_tools(p) is None
    agent_tools.check("review", str(p), tmp_path)


def test_disallowed_subtracts(tmp_path):
    p = mk(tmp_path / "a.md", fm(extra="disallowedTools: Bash, WebFetch\n"))
    with pytest.raises(FakeErr) as e:
        agent_tools.check("review", str(p), tmp_path)
    assert "Bash" in str(e.value)


def test_task_alias_agent(tmp_path):
    p = mk(tmp_path / "o.md", fm("Task, SendMessage, Read, Write, Edit, Bash"))
    assert "Agent" in agent_tools.parse_tools(p)
    agent_tools.check("orchestrate", str(p), tmp_path)


def test_final_review_all_tools_refused(tmp_path):
    p = mk(tmp_path / "f.md", fm())
    with pytest.raises(FakeErr) as e:
        agent_tools.check("final_review", str(p), tmp_path)
    assert "not read-only" in str(e.value)


def test_final_review_edit_refused(tmp_path):
    p = mk(tmp_path / "f.md", fm("Read, Edit"))
    with pytest.raises(FakeErr) as e:
        agent_tools.check("final_review", str(p), tmp_path)
    assert "not read-only" in str(e.value) and "Edit" in str(e.value)


def test_final_review_read_only_ok_and_needs_read(tmp_path):
    agent_tools.check("final_review", str(mk(tmp_path / "f.md", fm("Read, Grep, Glob"))), tmp_path)
    with pytest.raises(FakeErr):
        agent_tools.check("final_review", str(mk(tmp_path / "g.md", fm("Grep"))), tmp_path)


def test_crlf_frontmatter(tmp_path):
    p = mk(tmp_path / "c.md", fm("Read, Edit, Write, Bash"), nl="\r\n")
    assert agent_tools.parse_tools(p) == frozenset({"Read", "Edit", "Write", "Bash"})


def test_bom_and_default_agents():
    for n in ("implementer", "final-reviewer", "researcher"):
        assert agent_tools.parse_tools(agent_tools.REPO_AGENTS / f"{n}.md")


def test_final_review_disallowed_read_refused(tmp_path):
    p = mk(tmp_path / "f.md", fm("Read, Grep", extra="disallowedTools: Read\n"))
    with pytest.raises(FakeErr) as e:
        agent_tools.check("final_review", str(p), tmp_path)
    assert "Read" in str(e.value)


def test_inline_quoted_and_parenthesised(tmp_path):
    p = mk(tmp_path / "a.md", fm('[Read, "Edit", Write, Bash(git diff:*)]'))
    assert agent_tools.parse_tools(p) == frozenset({"Read", "Edit", "Write", "Bash"})
    q = mk(tmp_path / "b.md", fm('"Read, Grep"'))
    assert agent_tools.parse_tools(q) == frozenset({"Read", "Grep"})


def test_plugin_name_narrows(tmp_path):
    cfg = tmp_path / "cfg"
    mk(cfg / "plugins" / "a" / "agents" / "x.md", fm("Read"))
    b = mk(cfg / "plugins" / "cache" / "b" / "1.0" / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("b:x", tmp_path)[0] == b


def test_symlink_loop_bounded(tmp_path):
    cfg = tmp_path / "cfg" / "plugins"
    cfg.mkdir(parents=True)
    (cfg / "loop").symlink_to(cfg, target_is_directory=True)
    a = mk(cfg / "p" / "agents" / "x.md", fm("Read"))
    assert agent_tools.find_definition("x", tmp_path)[0] == a


def test_real_roles_agree(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "roles", raising=False)
    import roles
    assert roles.RolesError is not FakeErr
    for slot, need in roles.REQUIRED_TOOLS.items():
        if slot == "final_review":
            continue
        p = mk(tmp_path / f"{slot}.md", fm(", ".join(sorted(need))))
        agent_tools.check(slot, str(p), tmp_path)
    ok = mk(tmp_path / "ro.md", fm(", ".join(sorted(roles.ALLOWED_ONLY["final_review"]))))
    agent_tools.check("final_review", str(ok), tmp_path)
    bad = mk(tmp_path / "bad.md", fm("Read"))
    with pytest.raises(roles.RolesError):
        agent_tools.check("review", str(bad), tmp_path)


@pytest.mark.parametrize("tools", ["read, edit, write, bash", "[read, Edit, WRITE, bash]", "- read\n  - edit\n  - write\n  - bash"])
def test_pi_worker_passes_implement(tmp_path, tools):
    body = f"---\nname: x\ntools: {tools}\n---\nb\n" if "\n" not in tools else \
        "---\nname: x\ntools:\n  - read\n  - edit\n  - write\n  - bash\n---\nb\n"
    agent_tools.check("implement.standard", str(mk(tmp_path / "p.md", body)), tmp_path)


def test_pi_read_only_reviewer_passes_final_review(tmp_path):
    agent_tools.check("final_review", str(mk(tmp_path / "r.md", fm("read, grep, find, ls"))), tmp_path)


def test_pi_bash_in_final_reviewer_refused_with_both_names(tmp_path):
    with pytest.raises(FakeErr) as e:
        agent_tools.check("final_review", str(mk(tmp_path / "r.md", fm("read, bash"))), tmp_path)
    assert "not read-only" in str(e.value) and "bash (Bash)" in str(e.value)


def test_pi_disallowed_native_name_counts(tmp_path):
    p = mk(tmp_path / "a.md", fm(extra="disallowedTools: bash\n"))
    with pytest.raises(FakeErr, match="Bash"):
        agent_tools.check("review", str(p), tmp_path)


def test_pi_missing_tool_message_shows_written_and_canonical(tmp_path):
    with pytest.raises(FakeErr) as e:
        agent_tools.check("implement.standard", str(mk(tmp_path / "p.md", fm("read, edit"))), tmp_path)
    assert "Bash" in str(e.value) and "read (Read)" in str(e.value)


def test_unknown_tool_stays_outside_read_only(tmp_path):
    with pytest.raises(FakeErr, match="mystery"):
        agent_tools.check("final_review", str(mk(tmp_path / "r.md", fm("read, mystery"))), tmp_path)


def test_gemini_kimi_native_names_map_to_canonical(tmp_path):
    for native, canon in {"read_file": "Read", "write_file": "Write", "replace": "Edit", "run_shell_command": "Bash",
                          "FetchURL": "WebFetch", "grep_search": "Grep", "list_directory": "Glob"}.items():
        assert agent_tools.canonical(native) == canon, native
    agent_tools.check("implement.standard",
                      str(mk(tmp_path / "g.md", fm("read_file, write_file, replace, run_shell_command"))), tmp_path)
    agent_tools.check("research", str(mk(tmp_path / "k.md", fm("Read, Bash, WebSearch, FetchURL"))), tmp_path)
    agent_tools.check("final_review", str(mk(tmp_path / "r.md", fm("read_file, grep_search, list_directory"))), tmp_path)
    with pytest.raises(FakeErr, match="not read-only"):
        agent_tools.check("final_review", str(mk(tmp_path / "w.md", fm("read_file, replace"))), tmp_path)
