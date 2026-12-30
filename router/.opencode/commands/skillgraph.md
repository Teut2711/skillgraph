---
description: "help | init | scan | dashboard [stop] | learn | usage | doctor | architect | tools"
---

The user typed `/skillgraph $ARGUMENTS`. Run `uv run --no-project --python 3.12 .claude/skills/skillgraph/scripts/sg.py <command>` and show the output:
nothing or `help` = `help opencode`; `init`, `scan`, `dashboard`, `dashboard stop`, `usage`, `doctor`, `tools` = the same word.
`learn` = record the mistake just corrected, as the skillgraph skill says. `architect` = use the skill-architect skill. `doctor`, `architect` and `learn` take a repo as the second word.
`approve`, `reject`, `me`: run nothing, tell the user to type it in Claude Code; those are the user's own.
A misspelt or unknown command: run `help opencode` and say which one was probably meant. Anything else is a task for that skill.
