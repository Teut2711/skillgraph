---
name: skill-architect
description: "Find which skills cost the most context and slim them: size report, repeated paragraphs, and shifting a long section into its own file. Use when a SKILL.md feels huge or tokens are wasted on skills."
---

# skill-architect

**Owns: is the text in the right place and size?** Oversize, repeated, incident detail, sections to shift. Memories kept as
skills and the other way round. It never changes what a rule says.
**Not this**: wrong, stale, contradictory or badly routed text is `skill-doctor` (`/skillgraph doctor`). Asked for that
here, say so in one line and use that skill instead.

`A="sh .claude/skills/skillgraph/run.sh skill-architect/scripts/architect_skills.py"`

- `$A report`: sizes, long descriptions, biggest sections.
- `$A dupes`: paragraphs that appear in two or more places.
- `$A layout`: which folders hold text, to learn where this project keeps its memories.
- `$A kinds`: skill text and memories that may be mixed up, for you to judge (below).
- `$A purge`: preview of what would leave every oversize skill (rules and workflow stay); `--apply` after the user agrees.
- `report`, `dupes`, `kinds` and `purge` take a repo: `$A report backend` (`main` = the main folder).
- `$A split <skill> --heading "Title"`: preview only; add `--apply` to shift that section under `reference/`, linked from where it was.

## Skill or memory

**Skill**: so every time this work is done (steps, rules, commands). **Memory**: so on a day, or for one case (what happened,
what was decided, how things stand). A rule that names its source or date is still a rule. Skills link to their memories.

1. **Learn how this project does it.** No two projects name or lay these out alike, and the script knows only the usual names.
   Once per project, or when folders change: `$A layout`, open samples, and with the user's yes put the places it does not know
   in `memory_files` in `config.json`.
2. `$A kinds` lists what to read first. Its patterns were made on English text: "likely" is often right, "maybe" often not, and
   no match proves nothing. `--all` lists every part not judged yet; go through those in steps where the patterns find
   little, and tell the user how many are left. Never report "nothing mixed up" from the patterns alone.
3. Open each part and judge it yourself: `$A judge <file> --heading "Title" --is skill|memory|both`. The verdict is kept in
   git until the text changes, so nobody reads it again. Never leave this to a cheaper model: this is what they mix up.
4. Show the user what would move where. After they agree: a memory goes out with
   `$A split <skill> --heading "Title" --to memories --apply`, which leaves a link. A rule found in a memory is written into
   the skill without the case's names and numbers, and the memory links to it. A part that is both is divided the same way.

Notes under `~/.claude` are the user's own: never move text between them and the repo.

Rules: one skill, one job. Past about 15k characters, keep the workflow in SKILL.md and move reference material out.
Deduplicate only inside one concern. Do not split what works. Show the user the section and destination before
`--apply`. Then `sg.py build` and `sg.py eval`.
