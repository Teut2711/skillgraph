---
name: skillgraph
description: "Route a task to the right skill, section and past mistake; learn from outcomes; turn repeated chores into tools. Use before a non-trivial task, after a correction, or when asked to build a project tool."
argument-hint: "[help | init | scan | dashboard [stop] | learn | usage | doctor | architect | tools | approve | reject | me]"
---

# skillgraph

A small set of skills and scripts that creates and manages more skills over time, from recorded mistakes, rewards and
repeated work, so the user does not have to correct the same thing twice.

Generic. `install.sh` gives it its own environment (`.venv` beside this file, made with `uv`), so any repo can run it.
The engine is standard library only: no package is installed, and the dashboard fetches its own the first time it is opened. Into another repo: `sg.py install <repo>`. Project facts live in `config.json` (where skills, docs and ledgers are),
`curated.json` (words people use for each skill, plus held-out test prompts) and `mistakes.md`.

`SG="sh .claude/skills/skillgraph/run.sh skillgraph/scripts/sg.py"` (from the main folder; `run.sh` finds a Python on any machine)

## Setting up

1. `install.sh` puts the engine, hooks and commands in place and writes the config file.
2. `/skillgraph init` writes `config.json` again if it is missing, or adds repos that are new. The user edits it: each repo on or
   off, the dashboard, opencode. It reads nothing else.
3. `/skillgraph scan` reads the repo, its skills and past sessions, and gives each repo that is on its own files.

## Hints

Commands are typed with a space, the same in Claude Code and opencode: `/skillgraph help`, `init`, `scan`, `dashboard [stop]`,
`learn`, `usage`, `doctor` (skill `skill-doctor`), `architect` (skill `skill-architect`), `tools`, `approve`, `reject`, `me`. The `/` menu also lists each with its description, and a new or
cleared session shows one tip.

`learn`, `doctor` and `architect` take a repo as the second word: `/skillgraph doctor backend` (`main` = the main folder);
the others always cover every repo. Doctor asks whether the text is right, architect whether it is in the right place and
size. In Claude Code a wrong command or repo name is answered with the one to type.

## Loop

1. **Before**: `$SG brief "<the user's words>"`. Open only the named sections. The hook does this on every prompt,
   and says each thing once per session (again after a compaction). It names a skill only when that is certain: no
   skill named means use your own list. Past mistakes are shown either way.
2. **After a correction**: `$SG learn "<what went wrong>" "<rule>" --skill <right skill>`. Later briefs show it.
   If it answers that an earlier one looks the same, and it is: `$SG again <id>` (see "Repeats").
3. **Route feedback**: `$SG reward "<task words>" <skill> 1` (worked) or `-1` (detour). Counts half as much after two months.
   Hits (named and used within three requests), misses (named, not used) and skills opened without being named are recorded
   by themselves at every stop, each for the message it was about; `$SG eval` prints the totals. A message no skill fits
   records nothing. `"rewards": {"enabled": false}` in `config.json` turns this off. Misses lower a skill's rank, and one
   that does not stand out from the others is not named.
4. **Tools**: `$SG tools` lists commands typed again and again and problems that recur. Pick one, then
   `$SG new <name> "<what>" "<asked as>"`, write the script, run it, and add a test prompt to `curated.json`.
   Extend an existing tool before making a new one.
5. **Coach**: every 10 messages (`coach.every`) Claude Sonnet (`coach.model`) reads the new part of the session in the
   background: first as doctor, then as architect. It only suggests; `$SG doctor` lists what is left. After a detour that a
   skill caused, do not wait: run `$SG coach`. `"coach": {"enabled": false}` in `config.json` turns it off.
6. **Health**: `$SG doctor` (see `skill-doctor`), `$SG eval` after any change to rows or scoring, and
   `skill-architect` for size.

opencode (set in `config.json`) only summarizes and answers general questions: `$SG summarize` after skills change, so the brief
injects a two-line gist; `$SG ask "<question>"` for general information.

A recorded mistake that a script can check should become that check, not stay a note.

Its patterns only help: a `script` line does not say that the script is safe to run, so read what it does first. Corrections are
noticed in English and some Hindi only; when the user corrects you in any other way or language, record it all the same.

**Before writing anything down**: is it so every time this work is done? Then it goes in the skill. Was it so on a day, or for
one case? Then it goes in `<skill>/memories/<day>-<name>.md`, linked from the skill. `/skillgraph architect kinds` finds the
ones that were mixed up.

## A repo of repos

Run from the main folder, `$SG repos` says what kind of project it is and lists its parts. Submodules, and folders with a
`.claude/skills` of their own, are used by themselves; a clone inside a git repo is only listed until `repos_add` in
`config.json` names it (`repos_skip` leaves a part out). Each part keeps its own skills, `mistakes.md` and `curated.json`
under its `.claude/skills`; the main folder keeps what is shared. The brief leads with the part being worked in.
`learn` and `new` write to the part you are in, or the one given with `--repo <path>` (`--repo main` for the main folder).
A part's files are committed in that part's repo.

A new submodule or skill is picked up by itself at the next request. `/skillgraph scan` typed in the chat (no model call in Claude Code), or
`$SG scan`, reads everything again and lists what changed since the last scan: repos, skills, mistakes, problems, commits.
Install and scan also set up each submodule: an empty `mistakes.md` and `curated.json` of its own. `repos_skip` keeps a
submodule that is somebody else's code untouched.

## Several people on one repo

Shared through git: `mistakes.md`, `rules.json`, `repeats.json`, `curated.json`, `decisions.json`, `config.json` and the skills.
Everything else here stays on each machine. When one of these has a merge conflict, run `$SG resolve`: it keeps both sides and
stages nothing. Where the sides contradict each other it writes nothing and lists them: ask the user which holds, then
`$SG resolve --take top` or `bottom`. Never choose for the user.

## Learning at each stop

Agents started with the Agent tool get the newest mistake rules by themselves (SubagentStart hook, `sg.py agent`;
`"agents": {"rules": 15}` in `config.json`, 0 turns it off).

The Stop hook asks for one thing at a time, once: record a mistake the user corrected, write a skill for a command
repeated over several sessions, or slim an oversize skill that was loaded. Skills grow from evidence, a little at a
time.

## Token report

`$SG usage --days 7` when the user asks where tokens go: totals by kind and day, heaviest sessions, what loads every
session, tool output, skills loaded, and what to change. Saved to `USAGE.md`, local only. The Stop hook
refreshes it once a day in the background, and tells the user once when a session sends over 150,000 tokens per call.

## Dashboard

The user types `/skillgraph dashboard` (`/skillgraph dashboard stop` ends it): the prompt hook starts it with no model call.
It runs in the background; its output and errors are kept in `dashboard.log` beside this file.
If those words reach you anyway, the hook is not installed: run the command below.

`"dashboard": {"enabled": false}` in `config.json` turns it off.

For the user, to see what was added and learned: charts per day (kept in `days.jsonl`, local), and pages for mistakes, skills, rewards, problems, tokens and history.
There the user can also reword or forget a mistake, judge a problem, and leave comments on a range of
skill lines, a mistake or a problem (skill `review-comments`). From the repo root:

`uvx --from "skillgraph-py[web] @ git+https://github.com/Teut2711/skillgraph" skillgraph dashboard .`

## Rules at tool time

`$SG learn "<what went wrong>" "<what to do>" --when "<regex>"` adds a row to `rules.json` and the PreToolUse hook.
When a tool call's input matches, the rule is injected once per session; with `--block` it also asks
the user to let it refuse the call. Writing hooks and plugins of your own: skill `hook-plugin`.

## Repeats become checks

A note that did not stop the second time will not stop the third. `$SG again <id> --when "<regex>"` counts the repeat and
proposes a rule that refuses the call, with what it would have refused in past sessions. It only reminds until the user
types `/skillgraph approve <name>` (`reject <name>` undoes it). Tell the user what it refuses; never approve it or
edit `rules.json` yourself. No pattern shows it? Put a check in the script that does the work. Rules hold in Claude Code only.

## What the user means, and what they mixed up

Kept in `about-user.jsonl`: this machine only, never in git, never sent to opencode. The user reads and removes it with
`/skillgraph me`, and adds to it on the dashboard's page About you.

- They are annoyed: the hook asks whose mistake it is. Agreeing with a wrong claim does the wrong work; blaming them without
  a check is worse. Check, then say plainly which it was. Two more moments get a line: they state how things are now,
  they narrow the task.
- You misread their words: `$SG user means "<their words>" "<what they meant>"`. Shown when they use those words again.
- They were mistaken: `$SG user mixup "<claim>" "<what was true>" "<how to check>"`. Only when a check made now showed it.
  When they were right, record nothing about them: the mistake is yours, `learn` it.
- When a past mix-up is shown, look again first. If the evidence is against the claim, put the two values side by side in a
  line or two; if it backs them, say so. An old mix-up is never the argument, and never say they did not do what they said they did.
