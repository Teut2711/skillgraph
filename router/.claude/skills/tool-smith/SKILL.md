---
name: tool-smith
description: "Create and improve the project's CLI tools from how agents really work here (local transcripts). Use when chores are retyped, scripts pile up loose, a command keeps failing, or asked what tooling is missing."
---

# tool-smith

`python` means the repo's venv interpreter if it has one (here `.venv/Scripts/python.exe`).

1. **Study**: `python .claude/skills/skillgraph/scripts/sg.py tools --write`. It reads this
   project's local agent transcripts and tracked scripts: folders that want a CLI, commands that keep failing,
   commands retyped, problems that recur, and the trend since the first study.
2. **Read a few real calls** behind a finding before believing it. A count is a candidate, not a need.
3. **Propose** at most three, each with: the chore, how often, the subcommand's name and arguments, where it lives,
   and what it saves. Extend an existing CLI first. A new CLI only for a family of scripts with none, for example a
   deploy CLI when deploying is a pile of hand-run scripts, or a media CLI for marketing renders.
4. **Build only what the user picks.** One folder, one entry point, subcommands, `--help` that names the next step,
   safe by default (dry run for anything that changes or deletes), no prompts an agent cannot answer.
5. **Make it findable**: run it, then `sg.py new` for a new tool (or add the command to the owning skill) and a row
   in `curated.json`. For a retired habit, `sg.py learn "<hand-typed thing>" "use <command>"`.
6. **Come back**: study again after a week of use. Fix what still fails or is still typed by hand; remove what
   nobody runs, with the user's agreement.

Transcripts stay on this machine. Never paste their text into a commit, an issue or an outside service.
