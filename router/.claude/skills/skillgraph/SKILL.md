---
name: skillgraph
description: "Route a task to the right skill, section and past mistake; learn from outcomes; turn repeated chores into tools. Use before a non-trivial task, after a correction, or when asked to build a project tool."
---

# skillgraph

`python` means the repo's venv interpreter if it has one (here `.venv/Scripts/python.exe`).

Generic, stdlib only. Into another repo: `sg.py install <repo>`. Project facts live in `config.yaml` (where skills, docs and ledgers are),
`curated.json` (words people use for each skill, plus held-out test prompts) and `mistakes.md`.

`SG="python .claude/skills/skillgraph/scripts/sg.py"`

## Loop

1. **Before**: `$SG brief "<the user's words>"`. Open only the named sections. The hook does this on every prompt.
2. **After a correction**: `$SG learn "<what went wrong>" "<rule>" --skill <right skill>`. Later briefs show it.
3. **Route feedback**: `$SG reward "<task words>" <skill> 1` (worked) or `-1` (detour). Counts half as much after two months.
4. **Tools**: `$SG tools` lists commands typed again and again and problems that recur. Pick one, then
   `$SG new <name> "<what>" "<asked as>"`, write the script, run it, and add a test prompt to `curated.json`.
   Extend an existing tool before making a new one.
5. **Health**: `$SG doctor` (see `skill-doctor`), `$SG eval` after any change to rows or scoring, and
   `skill-architect` for size.

opencode (set in `config.yaml`) only summarizes and answers general questions: `$SG summarize` after skills change, so the brief
injects a two-line gist; `$SG ask "<question>"` for general information.

A recorded mistake that a script can check should become that check, not stay a note.
