<p align="center">
  <img src="assets/superlite-logo.svg" width="120" alt="superlite: a feather made of neurons">
</p>

<h1 align="center">superlite</h1>

<p align="center">
<picture>
<source srcset="assets/feature-wall/plan-view.gif" type="image/gif">
<img src="assets/feature-wall/plan-view.jpg" alt="A run that waits for approval in the runs pane; its review plan is opened and scrolled, with a table, a diagram and a code change" width="800">
</picture>
</p>

<p align="center">
  <b>A software factory. Approve a plan once, then it builds the code.</b>
</p>

<p align="center">
  superlite plans a build, splits it into tasks that can run side by side, hands each task to the cheapest agent that can do it well, checks the seams, and reviews the result. You decide who orchestrates: you, or the AI.
</p>

<p align="center">
  <a href="#get-started"><b>Get started →</b></a>
  &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a>
  &nbsp;·&nbsp;
  <a href="#what-you-get">What you get</a>
  &nbsp;·&nbsp;
  <a href="#faq">FAQ</a>
  &nbsp;·&nbsp;
  <a href="https://iha2.github.io/superlite/">Docs</a>
</p>

<p align="center">
  <a href="https://iha2.github.io/superlite/"><img src="https://img.shields.io/badge/docs-superlite-6366f1" alt="Docs"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-6366f1" alt="License: MIT"></a>
  <a href="package.json"><img src="https://img.shields.io/github/package-json/v/iha2/superlite?label=version&color=2dd4bf" alt="Version"></a>
  <a href="https://github.com/iha2/superlite/actions/workflows/tests.yml"><img src="https://github.com/iha2/superlite/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="https://github.com/iha2/superlite/actions/workflows/plugin-scanner.yml"><img src="https://github.com/iha2/superlite/actions/workflows/plugin-scanner.yml/badge.svg" alt="HOL Guard Scanner"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-2dd4bf" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/parallel%20agents-up%20to%2018-c084fc" alt="Parallel agents: up to 18">
</p>

## See it work

Every GIF is a recording of the installed product. The runs shown are on a local [superlite cloud](https://github.com/iha2/superlite-cloud) server.

<table>
<tr>
<td width="42%" valign="top">
<h4>Approve once, then it builds</h4>
<p>Read the plan, type <code>/approve</code>, and the run starts building. With a human orchestrator, no agent is dispatched before you approve.</p>
<p><a href="https://iha2.github.io/superlite/run/plan-and-approval/"><sub>Docs · Plan and approval</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="https://iha2.github.io/superlite/run/plan-and-approval/">
<picture>
<source srcset="assets/feature-wall/approve.gif" type="image/gif">
<img src="assets/feature-wall/approve.jpg" alt="A run waiting for plan approval; /approve is typed in the box and the run goes from waiting to running" width="100%">
</picture>
</a>
</td>
</tr>
<tr>
<td width="42%" valign="top">
<h4>Agents side by side</h4>
<p>Tasks that do not depend on each other run at the same time. The tree shows each agent with its tier, task, clock and tokens.</p>
<p><a href="https://iha2.github.io/superlite/run/parallel-build/"><sub>Docs · Parallel build</sub></a></p>
<p><a href="#watch-a-run"><sub>Watch a run</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="https://iha2.github.io/superlite/run/parallel-build/">
<picture>
<source srcset="assets/feature-wall/watch.gif" type="image/gif">
<img src="assets/feature-wall/watch.jpg" alt="The watch pane: two implementer agents start in parallel, with a live agent tree below the feed" width="100%">
</picture>
</a>
</td>
</tr>
<tr>
<td width="42%" valign="top">
<h4>Send a run from your terminal</h4>
<p>Press <code>n</code>, say what you want done, and pick who approves the plan: you or the AI.</p>
<p><a href="#runs-pane"><sub>Runs pane</sub></a></p>
<p><a href="https://iha2.github.io/superlite-cloud/use/asking/"><sub>superlite cloud docs · Ask for a run</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="#runs-pane">
<picture>
<source srcset="assets/feature-wall/new-run.gif" type="image/gif">
<img src="assets/feature-wall/new-run.jpg" alt="The new run form in the runs pane: a request is typed, plan approval is set to you, and the run appears in the list as queued, then running" width="100%">
</picture>
</a>
</td>
</tr>
<tr>
<td width="42%" valign="top">
<h4>Answer and steer</h4>
<p>A run that needs you says so. Answer its question, or send a nudge while it works.</p>
<p><a href="#runs-pane"><sub>Runs pane</sub></a></p>
<p><a href="https://iha2.github.io/superlite-cloud/use/commands/"><sub>superlite cloud docs · Commands</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="#runs-pane">
<picture>
<source srcset="assets/feature-wall/steer.gif" type="image/gif">
<img src="assets/feature-wall/steer.jpg" alt="A run waiting on a question; an answer is typed in the box and the run goes back to running" width="100%">
</picture>
</a>
</td>
</tr>
<tr>
<td width="42%" valign="top">
<h4>Every run in one pane</h4>
<p>The list is live. Filter by time or status, and press <code>?</code> for every key.</p>
<p><a href="#runs-pane"><sub>Runs pane</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="#runs-pane">
<picture>
<source srcset="assets/feature-wall/runs-pane.gif" type="image/gif">
<img src="assets/feature-wall/runs-pane.jpg" alt="The runs pane: the welcome screen, the list of runs, and the help screen with every key" width="100%">
</picture>
</a>
</td>
</tr>
<tr>
<td width="42%" valign="top">
<h4>Every command on one screen</h4>
<p><code>/superlite:intro</code> shows how a build runs and every command.</p>
<p><a href="https://iha2.github.io/superlite/start/commands/"><sub>Docs · Commands</sub></a></p>
</td>
<td width="58%" valign="top">
<a href="https://iha2.github.io/superlite/start/commands/">
<picture>
<source srcset="assets/feature-wall/intro.gif" type="image/gif">
<img src="assets/feature-wall/intro.jpg" alt="The /superlite:intro command typed in Claude Code, printing the intro screen" width="100%">
</picture>
</a>
</td>
</tr>
</table>

---

## Get started

### Prerequisites

You need Claude Code, git, Python 3.12 or newer (the tools are Python; the project you build can be in any language), and `bash` (Git Bash on Windows). `uv` is optional.

### Install

```
/plugin marketplace add iha2/superlite
/plugin install superlite@superlite-dev
```

Optional, for the agent map pane in Claude Desktop: `/plugin install claude-agent-map@superlite-dev`. Superlite works without it; in a terminal use `/superlite:tail`.

Or load a local checkout for one session: `claude --plugin-dir <path-to-superlite>`

### First run

Open a fresh session: the superlite intro appears once. Then send `Let's make a react todo list`; a working install starts `inventing` before any code is written. Installs for Codex, Cursor, Gemini CLI, OpenCode and the other harnesses are in [Other harnesses](#installation) below.

superlite shows a one-screen intro the first time; `/superlite:intro` brings it back and `/superlite:help` has every detail.

Each run starts its own session automatically (`superlite-cli session ensure`): a branch `superlite/sessions/<topic>` in your checkout, or a parallel worktree if another run is still open. Shipping closes it. See [Sessions](docs/sessions.md).

### Say what you want

| Situation | Say something like | What happens |
|---|---|---|
| **MVP, a new project** | "Build me a static site generator from this spec" | One batch of questions, a plan, then parallel tasks on Sonnet and Haiku, package reviews and one fresh final review |
| **A feature on existing code** | "Add CSV export with column widths to the existing app" | Feature mode: it researches the code (Graphify on a large codebase, never installed without your yes), writes a feature plan you validate, builds a small prototype in a sandbox inside your checkout for you to try, then ports it into your code with frozen interfaces and seam checks. The report shows both builds |
| **Debug** | "This test fails on leap days: find the root cause and fix it" | `diagnosis` finds the cause first; fixes go to fix-only agents by tier, each leaving a note, and escalate after two failed rounds |
| **Research** | "Research the state of the art in vector search, for a VP" | Research mode: parallel researchers fill a sourced ledger, contradictions are listed with causes, and the report is written at your level (Director, VP, Researcher or Simple) with the same claims and citations at every level |
| **A small change** | "Rename `build` to `render` everywhere" | Small work stays inline, with a reviewer always |
| **Review and harden** | "Review this branch and fix what you find" | Package reviewers fix their own findings; the final reviewer reports findings with tiers and never edits |
| **You approve first** | "Build X. I will approve the plan" | A human orchestrator: you get a plain-language review plan with diagrams; nothing runs until you say yes |
| **Hands off** | "Build X. I am away, decide yourself" | The AI orchestrator plans, lints, dispatches and rules on open choices without stopping |
| **Ship it** | "We are done: finish the branch" | Verification first, then merge or PR options. It never pushes without you |

<a id="installation"></a>

### Other harnesses

Installation differs by harness. If you use more than one, install superlite separately for each one. Every integration loads `using-superlite` at session start; to verify, open a fresh session and send `Let's make a react todo list`. A working install triggers `inventing` before any code is written.

Each harness has a tool-mapping file in `skills/using-superlite/references/` (Antigravity, Codex, Gemini, Hermes, Muse, Pi, plus Claude Code notes). Where a harness has no plugin agents, each agent in `agents/` (`implementer`, `implementer-haiku`, `package-reviewer`, `final-reviewer` and the three fixers) runs as that harness's generic subagent with `agents/<name>.md` as its instructions.

<details>
<summary><b>Claude Code</b></summary>

Load for one session from a local checkout:

    claude --plugin-dir <path-to-superlite>

Or add a local checkout as a marketplace:

    /plugin marketplace add <path-to-superlite>
    /plugin install superlite@superlite-dev

Or install from GitHub:

    /plugin marketplace add iha2/superlite
    /plugin install superlite@superlite-dev

</details>

<details>
<summary><b>Antigravity</b></summary>

Install superlite as a plugin from this repository:

```bash
agy plugin install https://github.com/iha2/superlite
```

Antigravity runs the plugin's session-start hook, so superlite is active from the first message. Reinstall with the same command to update.

</details>

<details>
<summary><b>Codex App</b></summary>

> Unverified: superpowers ships on Codex through the official Codex marketplace, which superlite isn't listed in. This repo includes `.agents/plugins/marketplace.json` for a repo marketplace, but the command below hasn't been tested yet.

- Add this repository as a plugin marketplace:

  ```bash
  codex plugin marketplace add iha2/superlite
  ```

- In the Codex app, click on Plugins in the sidebar, find `Superlite` in the Coding section, and click the `+` next to it.
- Add `[features]` `multi_agent = true` to `~/.codex/config.toml` for subagent dispatch.

</details>

<details>
<summary><b>Codex CLI</b></summary>

> Unverified: superpowers ships on Codex through the official Codex marketplace, which superlite isn't listed in. This repo includes `.agents/plugins/marketplace.json` for a repo marketplace, but the command below hasn't been tested yet.

- Add this repository as a plugin marketplace:

  ```bash
  codex plugin marketplace add iha2/superlite
  ```

- Open the plugin search interface:

  ```bash
  /plugins
  ```

- Search for `superlite` and select `Install Plugin`.

</details>

<details>
<summary><b>Cursor</b></summary>

- In Cursor Agent chat, install from marketplace:

  ```text
  /add-plugin superlite
  ```

- Or search for "superlite" in the plugin marketplace.
- Or load a local checkout of `https://github.com/iha2/superlite` as a local plugin; Cursor reads `.cursor-plugin/plugin.json`.

</details>

<details>
<summary><b>Devin CLI</b></summary>

- Install the plugin from this repository:

  ```bash
  devin plugins install iha2/superlite
  ```

- Update to the latest version with:

  ```bash
  devin plugins update superlite
  ```

</details>

<details>
<summary><b>Factory Droid</b></summary>

- Register the marketplace:

  ```bash
  droid plugin marketplace add https://github.com/iha2/superlite
  ```

- Install the plugin:

  ```bash
  droid plugin install superlite@superlite-dev
  ```

</details>

<details>
<summary><b>Gemini CLI</b></summary>

- Install the extension:

  ```bash
  gemini extensions install https://github.com/iha2/superlite
  ```

- Update later:

  ```bash
  gemini extensions update superlite
  ```

</details>

<details>
<summary><b>GitHub Copilot CLI</b></summary>

- Register the marketplace:

  ```bash
  copilot plugin marketplace add iha2/superlite
  ```

- Install the plugin:

  ```bash
  copilot plugin install superlite@superlite-dev
  ```

</details>

<details>
<summary><b>Grok Build CLI</b></summary>

> Unverified: superpowers ships on Grok through the official xAI marketplace, which superlite isn't listed in. The commands below haven't been tested yet.

- Register this repository as a marketplace:

  ```bash
  grok plugin marketplace add iha2/superlite
  ```

- Install the plugin:

  ```bash
  grok plugin install superlite@superlite-dev --trust
  ```

- Or open the marketplace in the TUI, search for Superlite, and install it:

  ```text
  /marketplace
  ```

</details>

<details>
<summary><b>Kimi Code</b></summary>

- Open Kimi Code's plugin manager:

  ```text
  /plugins
  ```

- Install directly from this repository:

  ```text
  /plugins install https://github.com/iha2/superlite
  ```

- Start a fresh session with `/new` afterwards.
- Detailed docs: [docs/README.kimi.md](docs/README.kimi.md)

</details>

<details>
<summary><b>OpenCode</b></summary>

OpenCode uses its own plugin install; install superlite separately even if you already use it in another harness.

- Tell OpenCode:

  ```
  Fetch and follow instructions from https://raw.githubusercontent.com/iha2/superlite/refs/heads/main/.opencode/INSTALL.md
  ```

- Detailed docs: [docs/README.opencode.md](docs/README.opencode.md)

</details>

<details>
<summary><b>Pi</b></summary>

Install superlite as a Pi package from this repository:

```bash
pi install git:github.com/iha2/superlite
```

For local development, run Pi with a checkout loaded as a temporary package:

```bash
pi -e /path/to/superlite
```

The Pi package loads the superlite skills and a small extension that injects the `using-superlite` bootstrap at session startup and again after compaction. Subagent and task-list tools remain optional Pi companion packages.

</details>

<details>
<summary><b>Qwen Code</b></summary>

Qwen Code installs plugins from Claude Code marketplaces directly.

- Install the plugin from this repository:

  ```bash
  qwen extensions install iha2/superlite
  ```

- Update later:

  ```bash
  qwen extensions update superlite
  ```

</details>

<details>
<summary><b>Hermes Agent</b></summary>

Install superlite as a Hermes plugin from this repository:

```bash
hermes plugins install iha2/superlite --enable
```

Restart any active Hermes sessions after installing. Hermes has no post-compaction hook, so a very long session that compacts over its first turn loses the bootstrap; start a fresh session if skills stop triggering.

</details>

<details>
<summary><b>Muse</b></summary>

Superlite is a native Muse plugin. The `using-superlite` bootstrap is injected via the native `SessionStart` hook, with no per-session opt-in.

- Install from a local checkout:

  ```bash
  muse plugins install ./
  muse plugins approve superlite
  ```

  Or clone and install:

  ```bash
  git clone https://github.com/iha2/superlite.git
  muse plugins install ./superlite
  muse plugins approve superlite
  ```

- Update later:

  ```bash
  muse plugins update superlite
  ```

Restart any active Muse sessions after installing so the `SessionStart` hook takes effect; hooks require approval on first install.

</details>

---

## How it works

```mermaid
flowchart LR
  A([Your request]) --> B[Plan]
  B --> C[Build in parallel]
  C --> D[Review and fix]
  D --> E([Done])
```

superlite plans a build, splits it into tasks that can run side by side, hands each task to the cheapest agent that can do it well, checks the seams, and reviews the result. You decide **who orchestrates**: you, or the AI.

- **Autonomous.** Describe the project, pick the AI orchestrator, and walk away. Decisions it has to make are recorded as rulings, not asked as questions.
- **Fast.** Up to 18 agents at once (measured in run k1; the dispatch cap is now 10 running tasks), a plan written for parallelism, and mechanical work on Haiku.

### Who orchestrates

- **Human orchestrator.** You get a plain-language review plan with diagrams (a `.review.md`, about two pages, with a rough time and cost), and nothing is linted, dispatched or sent to an agent until you reply approve. Any clear approval counts (yes, go ahead, looks good, or similar), including a longer note. After that you are not asked again: any change to scope is recorded as a ruling and listed at the end under "Changed from the approved plan". Small inline work needs only your yes in chat.
- **AI orchestrator.** It plans, lints, dispatches and rules on open choices itself, with no review plan and no questions.

<p align="center">
  <img src="assets/review-plan.webp" width="720" alt="A review plan open in a split pane beside the session: the chat on the left, and on the right the plan's diagrams for a feature prototype: what is kept and what is thrown away, how a sandbox is linked to its session and run, and how it gets built in waves.">
</p>

Both stop for destructive, outward (push, merge, publish) or security-sensitive actions, and superlite never commits during a run: finished tasks are hidden checkpoints. A checkpoint is a hidden save of one task under `refs/superlite/*`. At session end, shipping asks once: "Commit to <session branch>" or "Leave uncommitted".

### Watch a run

**Let it run.** Watch `.superlite/` in your project: `progress.md` has the rulings and the log, `test-summary.json` the latest test result, `metrics.jsonl` and the run history the time and cost per agent. A finished run is archived in `.superlite/runs/<id>/`.

<p align="center">
  <img src="assets/agent-map.webp" width="720" alt="The agent map pane: the main session at the top, the coordinator under it, each implementer, reviewer and fixer under the agent that spawned it, with tier, time, tokens and tasks; a blocked agent in red. Below it, the live feed of agent starts, finishes and ledger lines.">
</p>

A read-only view, offered when you approve the plan (reply `approve map`), or opened any time:

- `/superlite:agents` opens the **agent map** in Claude Desktop: a tree from the main session down, each agent under the one that spawned it, green while it runs, red if it was aborted or blocked, grey when done. Each node shows its tier, time, tokens and tasks (✓ once checkpointed); click a row for its details and its ledger lines. It needs the `claude-agent-map` mod: `/plugin install claude-agent-map@superlite-dev`.
- Without the mod (a terminal session, another harness), `/superlite:tail` prints the same run as a **live feed**: every agent start and finish from `metrics.jsonl` and every ledger line from `progress.md` (`superlite-cli tail --dir .superlite`).
- `/superlite:watch <ref>`: opens a watch pane on a cloud run. On a real terminal the feed scrolls at the top, a pinned agent tree shows each agent's tier, task, clock and tokens (green running, grey done, red failed), and an input line at the bottom sends nudges, `/approve` and `/cancel`. With no tty or a dumb terminal it prints plain lines. Works on macOS, Linux and Windows.

### Runs pane

`superlite-cli runs_tui` (or `/superlite:runs-tui`) opens a side pane in herdr or tmux that lists every run you can see on your factory, live: a symbol and a word per status (`⠋ running`, `? answer?`, `▤ approve?`, `✔ done`, `✘ failed`), a step bar, and the age of the last change. It opens by itself after `/superlite:send` and `/superlite:attach`, never at session start.

- Keys: `↑↓` move, `n` start a new run (a form: repo from this folder's origin, what you want done, who approves the plan; `⏎` sends, `Ctrl-J` adds a line, `Esc` goes back; runs start with superlite like `/superlite:send --superlite`), `⏎` open a run (feed, plus a box to nudge, answer or `/approve`: `i`, `Tab` or `⏎` focuses it and every key is then text, `⏎` sends and `Esc` leaves it; `/cancel` asks `y/N` first), `p` plan, `t` time window, `l` live only, `w` needs-you, `s` status, `c` symbols only, `?` help, `q` quit. In a run, `Esc` goes back and `[` `]` switch runs.
- It closes on: `q`; `superlite-cli runs_tui close`; the session ending; the owning session dying; 20 idle minutes with no live run; `auto off`.
- Auto off: `superlite-cli runs_tui auto off` (this project), `prefer off` (every project) or `SUPERLITE_NO_RUNS_PANE=1` (one shell).
- Plans open in [innomd](https://pypi.org/project/innomd/) when installed (`uv tool install innomd==0.5.1`), else in a built-in viewer.

---

## What you get

### Commands

| Command | What it does |
|---|---|
| `/superlite:start [mode] [what]` | A menu: superlite suggests the mode for your request (regular, MVP, feature, debug, small, review, research), you confirm it and pick who orchestrates |
| `/superlite:mvp <what>` | Plan the smallest working version on a clickable HTML prototype, then build it |
| `/superlite:feature <change>` | Change existing code: a plan you validate, a prototype you try, then the integration with seam checks |
| `/superlite:debug <bug>` | Root cause first, then a fix with a regression test |
| `/superlite:research <topic>` | Research a topic with parallel agents: a sourced ledger, then a report at your level |
| `/superlite:small <change>` | A small change inline, without the planning flow |
| `/superlite:human`, `/superlite:ai`, `/superlite:approve` | Choose who orchestrates; approve the review plan |
| `/superlite:status`, `/superlite:stop`, `/superlite:resume` | Watch, stop or resume a build |
| `/superlite:agents`, `/superlite:tail` | Watch a run: the agent map pane, or the same run as a terminal feed without the mod |
| `/superlite:send <text>`, `/superlite:factory <verb>` | Send a run to the active factory (`--plan FILE`, `--superlite`) and manage factories: `list`, `add`, `use`, `login`, `logout`, `mcp`. superlite-cloud is built in; `superlite-warp` is an optional plugin: install it only if you use Warp Factories (`/plugin install superlite-warp@superlite-dev`) |
| `/superlite:runs`, `/superlite:watch`, `/superlite:attach`, `/superlite:give`, `/superlite:detach` | Work with runs on a factory; `<factory>:<ref>` (for example `warp:1a2b3c4d`) names a run on that factory, a bare ref uses the active one |
| `/superlite:review`, `/superlite:report`, `/superlite:finish` | Review a branch, read build reports, finish the branch |
| `/superlite:adversary [source] [PR] [--check\|--status\|--stop]` | Hold the PR to its plan or ticket until it merges: checks each criterion and comment, asks AI reviewers, fixes, pushes, replies and watches without asking. Never merges. GitHub and Bitbucket Cloud ([details](docs/adversary.md)) |
| `/superlite:merged [slug\|branch\|PR]` | After the PR merges: confirm it with `gh`, update local main, close the session, delete the local branch |
| `/superlite:close [slug\|branch]` | End a session without a merge: archive its run, remove its worktree, keep or delete the local branch |
| `/superlite:setup`, `/superlite:intro`, `/superlite:help [section]` | First-run check, the intro screen, the detailed help |

Plain words work just as well; the commands are shortcuts.

### It is fast

Same machine, same task: build a Python site generator and a spreadsheet engine from one spec (`sitegen` + `minisheet`, 177 hidden tests), headless on Opus.

| What we measured | superpowers | superlite |
|---|---|---|
| Wall-clock to a finished build | 33.6 min (stock, 3 runs: 21.2 / 31.9 / 47.6)<br>23.5 min (orchestrated, 3 runs) | **16.1 min** |
| Faster than superpowers | | **52%** vs stock, **31%** vs orchestrated |
| Fastest-to-slowest spread, 3 runs | 26.4 min | **9.1 min** |
| Agents working at once | 3 to 4 | **up to 18** (k1; dispatch now caps at 10 running tasks) |
| Hidden tests passed | 177 / 177 | 177 / 177 (a tie, at higher speed) |
| Earlier 9-module benchmark (1 run each) | 34.4 min | **8.8 min** |
| superlite against its own first version | 26.9 min | **16.1 min** (40% faster) |

And it is not tied to one language. A TypeScript site generator went from spec to 132 / 132 hidden tests in **8.5 minutes**.

<sub>The 16.1 min figure is one run of the current build. The superpowers figures, the spread row (3 runs of each, on an earlier superlite build) and the 9-module row (the first version, 1 run each) come from earlier runs on the same machine, so treat the gaps as indications, not a statistical proof. superlite can cost more than superpowers and scores lower on the extra robustness probes (4 of 7 against about 5.7 of 7). Details, runs and caveats: [bench/](bench/) and the [Benchmark](#benchmark) section below.</sub>

### Configuration

- **`detail` (plan switch).** `drafting` records `**Detail:** contracts | tests | full` in the plan header, and a task can override it. `contracts` gives files, signatures and named tests with exact values. `tests` (the default) adds the test code verbatim and leaves the implementation to the implementer. `full` includes implementation code too, for tricky algorithms. `inventing` asks for it in its single batched question, and picks the default itself when unattended.
- **Final review.** The coordinator runs at medium effort. The final review is a fresh Opus `final-reviewer` at high effort: one turn, findings only, reading a review packet built from the logs, with a target under 30 s. It is not a fork, so `CLAUDE_CODE_FORK_SUBAGENT` is not needed.
- **Implementer cache TTL.** Set `CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL=1h` in the environment to keep an implementer's history cached when fix rounds arrive waves later. The agent files no longer set it: a nested `experimental:` block in agent frontmatter made Claude Code ignore `model:`.
- **Context-budgeted sizing.** Each task in a plan carries an `Est. context` line, predicted from the lines it writes, the lines it reads and the docs it is handed, on top of the implementer's fixed ~18k prefix. Tasks predicted above 80k are split, tasks whose variable part is smaller than the prefix are flagged by lint with a NOTE to merge, tasks sit in a 1.5 to 6 minute band (`predictor.json`), there is no fixed wave size (the task graph sets the parallel width), and the whole plan stays under 15k chars because it doubles as the shared prime. The coefficients are fit on one project, so treat them as a guide.

### Benchmark

`bench/` holds a head-to-head harness: both plugins build the same 9-module project (`bench/task/SPEC.md`) headless on Opus, and a hidden 89-test suite scores the result. Run 1 (n=1 per arm; the runs overlapped):

| | superpowers 6.4.1 | superlite 0.1.0 (the version benchmarked) |
|---|---|---|
| Wall-clock | 34.4 min | **8.8 min** (3.9× faster) |
| Hidden tests | 89 / 89 | 89 / 89 |
| Cost (API-equivalent) | $8.15 | **$3.28** (60% cheaper) |

Full write-up: [docs/benchmark-report.md](docs/benchmark-report.md). (An earlier version of these numbers overstated both costs because of a scoring bug; see the correction note in the report.)

#### Running it

From the repo root. `harness.py` runs one arm headless and scores it against the hidden suite; `BENCH_TASK` picks a task from `bench/tasks/` (`combo`, `combo-planted`, `brownfield`, `ts-wordstat`, `ts-textkit`, `ts-logflow`, `ts-logflow-plus`, `ts-sitegen`).

    uv run --no-project python bench/harness.py run <arm> <rep> [--smoke]
    uv run --no-project python bench/harness.py score <arm> <rep>
    uv run --no-project python bench/harness.py rescore-tasks <arm> <rep>
    uv run --no-project python bench/harness.py report

Arms are `superpowers` and `superlite`. Environment variables: `SUPERLITE_PLUGIN_DIR` points the superlite arm at another plugin directory (for example a worktree of an older commit, as a frozen baseline); `BENCH_PROMPT_SUFFIX` appends text to the task prompt.

Analysis scripts:

    python bench/report_mechanical.py bench/results/combo-superlite-x1.mechanical.json bench/results/*.json
    python bench/report_mechanical.py --history $XDG_DATA_HOME/superlite/history.jsonl [--focus opus,haiku] [--baseline sonnet]
    python bench/mechanical_ab.py RUN_DIR [--tasks T8,T5] [--n 3] [--cost-cap 2.0] [--timeout 300] [--dry-run] [--wait]
    python bench/routing_evidence.py [--write]
    python bench/build_shape_audit.py [--runs DIR] [--write]
    python bench/predict_calibration.py [--write]

`report_mechanical` compares tasks by agent and model. `mechanical_ab` replays `Kind: mechanical` tasks on Haiku and on the Sonnet implementer. `routing_evidence` gives per-band outcomes by model and a routing recommendation. `build_shape_audit` shows what each task graph costs and which edges could go. `predict_calibration` shows why predicted times miss and fits a model on real runs.

---

## FAQ

### Not a rival to superpowers

superlite is **not a competitor** to [superpowers](https://github.com/obra/superpowers). superpowers is a careful, collaborative workflow that keeps a human close to every step, and it is excellent at that. superlite starts from its ideas (the plugin layout, the session-start hook, the lifecycle skills, with credit) and tunes them for a different job: **autonomous development, at speed**. If you want to steer each step, use superpowers. If you want to hand over a spec and come back to working code, use superlite. A superlite run suspends superpowers until `superlite-cli finish`; after that, superpowers can be used again.

### What happens to superpowers during a run?

While a superlite run is in progress, superpowers is suspended (`superlite-cli orchestrator set` writes `.superlite/peers.json` and, on Claude Code, turns `superpowers@claude-plugins-official` off in `.claude/settings.local.json`). The lifecycle skills are named `inventing`, `drafting`, `swarm`, `testing`, `diagnosis`, `proof`, and `shipping`, so a short-name lookup does not open the superpowers file. Both plugins still inject a session bootstrap. `superlite-cli finish` removes the marker and restores the previous setting, so superpowers or anything like it can be used again.

### Does it commit or push without me?

It never commits during a run: finished tasks are hidden checkpoints under `refs/superlite/*`. At session end, shipping asks once whether to commit to the session branch. It never pushes without you. The exception is `/superlite:adversary`, which you start on a PR: it fixes, pushes and replies without asking, and never merges.

### Does my project have to be in Python?

No. The tools are Python, and the project you build can be in any language. See [language support](docs/language.md).

### Do I need Claude Desktop?

No. Only the agent map pane needs it. In a terminal, use `/superlite:tail`.

### Do I need superlite cloud?

No. Builds run on your machine. A factory such as superlite cloud is for runs you send with `/superlite:send`, and for the runs pane.

### Is it cheaper than superpowers?

Not always. It was cheaper in the 9-module benchmark, but it can cost more, and it scores lower on the extra robustness probes. See [It is fast](#it-is-fast) and [bench/](bench/).

---

## Docs

The full guide, with walkthroughs and diagrams, is on the [documentation site](https://iha2.github.io/superlite/).

How it works, in [docs/](docs/): [how a run works](docs/how-a-run-works.md) · [skills and agents](docs/skills-and-agents.md) · [hooks](docs/hooks.md) · [tools](docs/tools.md) · [config](docs/config.md) · [language support](docs/language.md) · [how the rules are enforced](docs/gates.md) · [an example review plan](docs/example-review-plan.md).

---

## Contribute

Read [AGENTS.md](AGENTS.md) first. Run the tests from the repo root:

```bash
uv run pytest tests/scripts tests/bench/test_real_formats.py -m "not slow"
```

### Keeping versions in sync

The version lives in every manifest listed in `.version-bump.json`. Bump all of them with one command, and check for drift with `--check` or `--audit`:

```bash
scripts/bump-version.sh <new-version>
scripts/bump-version.sh --check
```

### Tasks

- [ ] **The task-graph flow (planned as 0.3, shipped in 1.0): reach half of superpowers' time.** The design is in `docs/specs/2026-10-17-superlite-architecture-design.md` (D10-D18, G1, R1). Steps:
  - Smoke-test the 0.3 tools and agents.
  - Combined task (`bench/tasks/combo`), 3 reps, arms in parallel.
  - E12: planted defects (`bench/tasks/combo-planted`), 3 reps with and without the incident log.
  - E13: brownfield (`bench/tasks/brownfield`), 3 reps with and without Graphify.

  Done when the superlite median is at most 0.5x superpowers' on the combined task (G1) at equal hidden-test score and robustness of at least 6/7, and the E12 and E13 effects are measured.

## Star history

<a href="https://www.star-history.com/#iha2/superlite&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=iha2/superlite&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=iha2/superlite&type=Date" />
    <img alt="Star history chart for iha2/superlite" src="https://api.star-history.com/svg?repos=iha2/superlite&type=Date" />
  </picture>
</a>

## License

MIT. See [LICENSE](LICENSE).
