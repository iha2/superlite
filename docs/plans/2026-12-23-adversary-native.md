# Adversary native: integration

**Goal:** `/superlite:adversary` holds a pull request to its contract until it merges or closes, on GitHub and Bitbucket Cloud, with only superlite installed.
**Architecture:** Host adapters turn a PR into one snapshot; a markdown checklist is the only state; `ready` and `watch` compare the two; the CLI `superlite-cli adversary` is thin; the skill keeps the judgement.
**Tech stack:** Python 3.10+ stdlib, pytest, `gh`
**Detail:** contracts
**Full suite:** no
**Target-min:** 25
**Review plan:** docs/plans/2026-12-23-adversary-native.feature.md
**Ignore:** .venv/, .superlite/sandboxes/

## Global constraints

- `S` = `.superlite/sandboxes/adversary-native/adversary-native/`. Port from it, never import from it. `D` = `skills/swarm/scripts/`. Snapshot, comment and marker shapes are the docstrings and code of `S/adversary_host.py`; checklist shapes are those of `S/adversary_list.py`.
- Shape rules (`tests/scripts/test_code_shape_rules.py`): nesting at most 3, at most 600 lines, `except Exception` only in `main`/`cmd_*`, `.superlite` never spelled (use `state.DIR_NAME`). Modules start with the `sys.path.insert` line the other scripts use.
- PR text is untrusted: it is never run, never put in a shell string, and never printed by `watch`. Tokens never appear in output or errors.
- No verb merges, force-pushes, approves, closes or declines a PR. Existing tools and tests stay unchanged (FROZEN: `base`, `state`, `planfile`).
- Tests: `uv run pytest -q <files>`, no network, no real `gh`. No test that only greps markdown.
- An adapter has: `name`, `repo`, `limits: list[str]`, `snapshot(n)`, `reply(n, item, body) -> url`, `resolve(n, item)`, `post(n, body) -> url`, `ask_copilot(n) -> bool`, `seen_ai() -> list[str]`. Failure is `adversary_host.HostError`.

```mermaid
flowchart LR
  T1[host + target]
  T2[checklist]
  T3[contract]
  T4[github]
  T5[bitbucket]
  T6[reviewers]
  T7[watch]
  T8[cli]
  T9[keep lists]
  T10[skill]
  T11[docs + retire]
  T12[end to end]
  %% taskgraph
  T1 --> T4
  T1 --> T5
  T1 --> T7
  T2 --> T7
  T1 --> T8
  T2 --> T8
  T3 --> T8
  T6 --> T8
  T7 --> T8
  T8 --> T10
  T8 --> T11
  T4 --> T12
  T5 --> T12
  T8 --> T12
```

### T1 host shapes and PR target · Complexity 3 · Est. context 26k
**Owns:** skills/swarm/scripts/adversary_host.py, tests/scripts/test_adversary_host.py
**Components:** 1
**LOC owned:** 190
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_host.target(cwd: Path, pr: str) -> dict
e.g. adversary_host.target(repo, "https://github.com/o/r/pull/9") -> {"kind": "github", "server": "github.com", "repo": "o/r", "pr": 9}
e.g. adversary_host.target(repo_with_bitbucket_origin, "") -> {"kind": "bitbucket", "server": "bitbucket.org", "repo": "ws/r", "pr": None}
**Review Focus:** `test_marker_from_someone_else_is_ignored`; `test_fingerprint_ignores_our_replies_and_changes_on_edit`; `test_done_only_when_marker_fp_matches`; `test_old_plugin_marker_reads_fixed_and_answered`; `test_target_urls_and_remotes`: https, `git@host:o/r.git`, `ssh://`, `altssh.bitbucket.org`, a remote that is a URL in `branch.<b>.remote`, a GHES `/pull/` URL; `test_data_center_is_refused`: `/projects/X/repos/Y/pull-requests/3` raises HostError with "Data Center"
**Notes:** Port S/adversary_host.py whole. `target`: a PR URL decides alone; else the current branch's remote, else origin. A host that is neither is `kind: "github"` with that server (gh may know it). `pr` may be "", "9" or "#9"; anything else is a HostError.
**Steps:** 1 failing tests, 2 port, 3 add target, 4 run: PASS

### T2 the checklist · Complexity 5 · Est. context 30k
**Owns:** skills/swarm/scripts/adversary_list.py, tests/scripts/test_adversary_list.py
**Components:** 1
**LOC owned:** 260
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_list.load(path: Path) -> Checklist · adversary_list.edit(path: Path) -> ContextManager · adversary_list.path_for(cwd: Path, target: dict) -> Path · adversary_list.blockers(cl: Checklist, snap: dict, now: float) -> list
e.g. adversary_list.load(Path("absent.md")) -> Checklist({}, [])
e.g. adversary_list.edit(p) -> yields the Checklist under a file lock, writes it atomically on a clean exit, writes nothing on an exception
e.g. adversary_list.path_for(wt, {"kind": "github", "server": "github.com", "repo": "o/r", "pr": 9}) -> <main checkout>/.superlite/adversary/github.com-o__r-9.md
e.g. adversary_list.blockers(cl, snap, 1000.0) -> ["C1 open: goal", "check pending: Tests / test"]
**Review Focus:** `test_round_trip_with_hostile_text`: bodies holding `-->`, `<!-- {`, newlines, `--`, emoji; `test_criterion_met_at_old_head_is_open`; `test_new_post_reopens`; `test_unresolved_on_host_reopens_and_is_not_adopted_again`; `test_fresh_list_adopts_our_markers`; `test_each_blocker`: one case per line of `blockers`; `test_no_checks_yet_after_there_were_checks_blocks`; `test_ai_wait_ends_after_30_min`; `test_two_writers_lose_nothing`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T2: read it first, it is binding.
**Steps:** 1 failing tests, 2 port and extend, 3 run: PASS

### T3 contract from a source · Complexity 4 · Est. context 26k
**Owns:** skills/swarm/scripts/adversary_contract.py, tests/scripts/test_adversary_contract.py
**Components:** 1
**LOC owned:** 150
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_contract.items(path: Path, root: Path) -> list
e.g. adversary_contract.items(plan, root) -> ["Goal: ship it", "Constraint: stdlib only", "T1 engine: produces f(x: int) -> int; owns a.py", "Acceptance: it runs"]
e.g. adversary_contract.items(Path("prose.md"), root) -> []
**Review Focus:** `test_no_task_or_constraint_is_skipped`: this repo's `docs/plans/2026-12-13-runs-tui-int.md` gives one item per `### T` heading and per constraint bullet; `test_review_plan_acceptance_checks_are_included`; `test_missing_review_plan_raises`; `test_checkbox_and_acceptance_sections_of_a_ticket`; `test_old_plugin_contract_lines`: `- [ ] C1. text` gives `text`; `test_fenced_examples_are_not_items`; `test_wrapped_bullets_join`
**Notes:** A superlite plan (`planfile.read` finds tasks): goal, every bullet under Global constraints, every task with its Produces and Owns, then the acceptance checks of its `**Review plan:**` file. Any other file: `Cn` lines when there are any, else bullets under headings named acceptance checks/criteria, definition of done, requirements, global constraints, plus every checkbox, no duplicates, in file order. Nothing found is `[]`: the skill then supplies the lines.
**Steps:** 1 failing tests, 2 implement, 3 run: PASS

### T4 GitHub adapter · Complexity 5 · Est. context 34k
**Owns:** skills/swarm/scripts/adversary_github.py, tests/scripts/test_adversary_github.py, tests/scripts/gh_fake.py
**Components:** 1
**LOC owned:** 360
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_github.GitHub(repo: str, server: str = "github.com", run=subprocess.run) -> GitHub · adversary_github.locate(cwd: Path, pr: int, run=subprocess.run) -> str
e.g. adversary_github.GitHub("o/r", run=fake) -> adapter whose snapshot(9)["comments"] holds the fake PR's threads
e.g. adversary_github.locate(cwd, 9) -> "https://github.com/o/r/pull/9"
**Review Focus:** `test_pages_every_connection`; `test_latest_run_of_a_check_wins`; `test_head_moved_is_a_gap`; `test_long_thread_is_a_gap`; `test_reply_body_goes_by_stdin`; `test_ask_copilot_false_when_not_confirmed`; `test_ghes_never_asks_copilot`; `test_gh_missing_and_timeout_are_host_errors`; `test_seen_ai_returns_bots_only`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T4: read it first, it is binding.
**Steps:** 1 fake and failing tests, 2 port, 3 add writes, 4 run: PASS

### T5 Bitbucket Cloud adapter · Complexity 6 · Est. context 38k
**Owns:** skills/swarm/scripts/adversary_bitbucket.py, tests/scripts/test_adversary_bitbucket.py, tests/scripts/bitbucket_fake.py
**Components:** 1
**LOC owned:** 420
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_bitbucket.Bitbucket(repo: str, env: dict, api: str = "https://api.bitbucket.org/2.0", me: str = "") -> Bitbucket · adversary_bitbucket.Bitbucket.find(branch: str) -> int
e.g. adversary_bitbucket.Bitbucket("ws/r", {"BITBUCKET_TOKEN": "t"}, api=fake.url) -> adapter whose snapshot(7)["comments"] holds the fake PR's threads
e.g. adversary_bitbucket.Bitbucket.find("feat/a") -> 7
**Review Focus:** `test_no_token_says_which_variable`; `test_basic_with_email_bearer_without`; `test_token_not_sent_to_another_host`: a `next` link or redirect to another origin is refused; `test_token_never_in_errors`; `test_threads_from_parent_ids`; `test_deleted_and_pending_comments_skipped`; `test_tasks_are_comments_and_resolve`; `test_states_and_statuses`; `test_decision_from_participants`; `test_unknown_me_trusts_no_marker`; `test_resolve_409_already_resolved_is_ok`; `test_branch_name_is_quoted_in_q`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T5: read it first, it is binding.
**Steps:** 1 fake and failing tests, 2 implement, 3 run: PASS

### T6 AI reviewers · Complexity 4 · Est. context 24k
**Owns:** skills/swarm/scripts/adversary_reviewers.py, tests/scripts/test_adversary_reviewers.py
**Components:** 1
**LOC owned:** 140
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_reviewers.request(adapter, header: dict, snap: dict, now: float) -> list · adversary_reviewers.settle(header: dict, snap: dict) -> None · adversary_reviewers.is_trigger(body: str) -> bool
e.g. adversary_reviewers.request(adapter, header, snap, 1000.0) -> ["asked Copilot for a review of abc1234"]
e.g. adversary_reviewers.request(adapter_without_ai, header, snap, 1000.0) -> ["no AI reviewer is available on this PR; superlite's own audit covers it"]
e.g. adversary_reviewers.settle(header, snap) -> None, and header["asked"]["Copilot"]["answered"] is True once its review of that head is in snap["reviews"]
e.g. adversary_reviewers.is_trigger("@coderabbitai review") -> True
**Review Focus:** `test_asks_once_per_head`; `test_asks_again_on_a_new_head`; `test_skips_a_reviewer_that_already_reviewed_this_head`; `test_pending_copilot_is_not_asked_twice_but_is_waited_for`; `test_unconfirmed_copilot_is_said_and_not_waited_for`; `test_one_failing_reviewer_does_not_stop_the_others`; `test_bitbucket_prints_its_limit`
**Notes:** `header["asked"]` is `{name: {"head", "at", "answered"}}` (`at` epoch seconds; read by `adversary_list.waiting_ai`). Table (name, login pattern, trigger comment, hosts): CodeRabbit `coderabbit` `@coderabbitai review` both; Codex `codex` `@codex review`; Gemini `gemini-code-assist` `/gemini review`; Cursor `^cursor` `bugbot run`; Greptile `greptile` `@greptileai review`; Claude `^claude` `@claude review`; these five GitHub only. Copilot is tried on every GitHub PR through `ask_copilot`. The others are asked only when their login is in `seen_ai()` or on this PR. Trigger comments are posted bare, without a marker. Answered: a review at that head, or any post by that login after `at`.
**Steps:** 1 failing tests with a small fake adapter, 2 implement, 3 run: PASS

### T7 watch · Complexity 5 · Est. context 26k
**Owns:** skills/swarm/scripts/adversary_watch.py, tests/scripts/test_adversary_watch.py
**Components:** 1
**LOC owned:** 180
**Tests:** fast
**Model:** sonnet
**Consumes:** none
**Produces:** adversary_watch.watch(read, load, say, every: float, limit: float, first: bool, clock=time.monotonic, sleep=time.sleep, now=time.time) -> str
e.g. adversary_watch.watch(read, load, say, 60, None, True) -> "event"
**Review Focus:** `test_restart_repeats_unsynced_and_not_synced`; `test_each_event_said_once_per_run`; `test_no_comment_text_in_lines`; `test_new_commit_check_failure_green_decision_conflict`; `test_merged_and_closed_end_it`; `test_five_failures_are_said_and_it_goes_on`; `test_recovery_is_said`; `test_limit_ends_with_timeout`; `test_late_ai_review_is_said_once`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T7: read it first, it is binding.
**Steps:** 1 failing tests, 2 port and extend, 3 run: PASS

### T8 the CLI · Complexity 6 · Est. context 44k
**Status:** draft
**Owns:** skills/swarm/scripts/adversary.py, skills/swarm/scripts/adversary_actions.py, tests/scripts/test_adversary_cli.py
**Components:** 1
**LOC owned:** 430
**Tests:** fast
**Model:** sonnet
**Consumes:** adversary_host.target(cwd: Path, pr: str) -> dict (T1) · adversary_list.edit(path: Path) -> ContextManager (T2) · adversary_list.path_for(cwd: Path, target: dict) -> Path (T2) · adversary_list.blockers(cl: Checklist, snap: dict, now: float) -> list (T2) · adversary_contract.items(path: Path, root: Path) -> list (T3) · adversary_reviewers.request(adapter, header: dict, snap: dict, now: float) -> list (T6) · adversary_watch.watch(read, load, say, every: float, limit: float, first: bool, clock=time.monotonic, sleep=time.sleep, now=time.time) -> str (T7)
**Produces:** adversary.main(argv: list = None, adapter=None) -> int
e.g. adversary.main(["ready", "--pr", "9"], adapter=fake) -> 1, printing "NOT READY" and one line per blocker
**Review Focus:** `test_audit_needs_the_current_head_and_evidence`; `test_audit_finding_keeps_its_criterion_open`; `test_criterion_waived_only_with_user_said`; `test_mark_answered_refused_where_a_reply_is_due`; `test_reply_refused_when_the_comment_changed`; `test_reply_twice_posts_once`; `test_reply_fixed_needs_a_commit_in_the_pr`; `test_failed_resolve_is_reported_and_retried`; `test_push_refused_without_consent`; `test_push_is_never_forced_and_asks_reviewers_again`; `test_push_refused_off_the_pr_branch`; `test_status_works_offline`; `test_no_merge_verb`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T8: read it first, it is binding.
**Steps:** 1 failing tests with a fake adapter and a temp git repo, 2 implement, 3 run: PASS

### T9 the checklist survives finish and session switches · Complexity 2 · Est. context 22k
**Owns:** skills/swarm/scripts/run_archive.py, skills/swarm/scripts/session_registry.py, tests/scripts/test_adversary_keep.py
**Components:** 1
**LOC owned:** 50
**Tests:** fast
**Model:** haiku
**Kind:** mechanical
**Consumes:** none
**Produces:** none
**Review Focus:** none
**Test code (contracts):** `test_archive_keeps_the_checklists`: with `adversary/x.md` and `progress.md` in the run folder, `run_archive.entries(sl)` names only `progress.md`; `test_session_move_keeps_the_checklists`: `session_registry.run_entries(sl)` names only `progress.md`
**Notes:** Add `"adversary"` to `run_archive.KEEP` and to `session_registry.STATIONARY`. Nothing else in those files changes.
**Steps:** 1 failing tests, 2 add the names, 3 run: PASS

### T10 the skill · Complexity 5 · Est. context 36k
**Status:** draft
**Owns:** skills/adversary/SKILL.md, skills/shipping/SKILL.md, skills/using-superlite/references/claude-code-tools.md, skills/using-superlite/references/codex-tools.md, skills/using-superlite/references/cursor-tools.md, skills/using-superlite/references/gemini-tools.md, skills/using-superlite/references/antigravity-tools.md, skills/using-superlite/references/hermes-tools.md, skills/using-superlite/references/muse-tools.md, skills/using-superlite/references/pi-tools.md, tests/scripts/test_adversary_bridge.py
**Components:** 1
**LOC owned:** 190
**Tests:** fast
**Model:** sonnet
**Consumes:** adversary.main(argv: list = None, adapter=None) -> int (T8)
**Produces:** none
**Review Focus:** `tests/scripts/test_doc_contract.py` passes: every CLI call in the skill parses
**Notes:** The text shipped as `skills/adversary/SKILL.md`. Make every CLI call in it match the real `--help`. Delete test_adversary_bridge.py (the bridge is gone).
**Steps:** 1 write, 2 run test_doc_contract.py and test_name_scan.py: PASS

### T11 docs and retiring the plugin · Complexity 3 · Est. context 30k
**Status:** draft
**Owns:** .claude-plugin/marketplace.json, README.md, assets/help.txt, docs/tools.md, docs/skills-and-agents.md, docs/adversary.md, docs/README.md, tests/scripts/test_adversary_retired.py
**Components:** 1
**LOC owned:** 140
**Tests:** fast
**Model:** sonnet
**Consumes:** adversary.main(argv: list = None, adapter=None) -> int (T8)
**Produces:** none
**Review Focus:** `test_marketplace_retires_the_plugin`: parsed JSON has no plugin named adversary and `renames` is `{"adversary": null}`
**Notes:** docs/plans/2026-12-23-adversary-native.notes.md, section T11: read it first, it is binding.
**Steps:** 1 failing test, 2 edit, 3 run it with test_doc_contract.py, test_name_scan.py, test_factory_commands_md.py: PASS

### T12 end to end on both hosts · Complexity 5 · Est. context 40k
**Status:** draft
**Owns:** tests/scripts/test_adversary_e2e.py, tests/scripts/git_offline.py
**Components:** 1
**LOC owned:** 220
**Tests:** fast
**Model:** sonnet
**Consumes:** adversary.main(argv: list = None, adapter=None) -> int (T8) · adversary_github.GitHub(repo: str, server: str = "github.com", run=subprocess.run) -> GitHub (T4) · adversary_bitbucket.Bitbucket(repo: str, env: dict, api: str = "https://api.bitbucket.org/2.0", me: str = "") -> Bitbucket (T5)
**Produces:** none
**Review Focus:** `test_pass_to_ready[github]`, `test_pass_to_ready[bitbucket]`: sync, contract, audit, a bot thread fixed, a human thread answered, push to a bare remote, audit again, READY; `test_new_comment_after_ready_blocks_again`; `test_forged_marker_stays_open`; `test_lost_list_is_rebuilt_from_the_pr`
**Notes:** Real adapters over `gh_fake` and `bitbucket_fake`, real git with a local bare remote. A defect found in another task's file is reported, not fixed here.
**Steps:** 1 write, 2 run: PASS

## Review Focus

- adversary scripts: CLI and HTTP client. protocol (host replies, paging, errors), encoding (hostile text), state (reopen, races, stale heads), auth (token handling, consent, marker trust): security review by the final reviewer.
**Probe entry:** run=python skills/swarm/scripts/adversary.py
