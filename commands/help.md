---
description: Show the detailed superlite help: modes, who decides, how a build runs, every command, models, rules, files and commits.
argument-hint: "[section]"
---

Read `${CLAUDE_PLUGIN_ROOT}/assets/help.txt` (if the variable is not expanded, it is `assets/help.txt` in the superlite plugin directory). With no argument, print it verbatim inside one ```text block. With an argument ($ARGUMENTS), print only the section whose heading matches it (for example `modes`, `commands`, `commits`), verbatim, in a ```text block. Add nothing else, change nothing, and run nothing else. (Agent roles setting: `superlite-cli agent_roles status|check|snapshot|set|unset|resolve`.)
