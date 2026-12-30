---
name: skill-architect
description: "Find which skills cost the most context and slim them: size report, repeated paragraphs, and shifting a long section into its own file. Use when a SKILL.md feels huge or tokens are wasted on skills."
---

# skill-architect

**Owns: is the text in the right place and size?** Oversize, repeated, incident detail, sections to shift. It never
changes what a rule says.
**Not this**: wrong, stale, contradictory or badly routed text is `skill-doctor` (`/skillgraph doctor`). Asked for that
here, say so in one line and use that skill instead.

`python` means the repo's venv interpreter if it has one (here `.venv/Scripts/python.exe`).

`A="python .claude/skills/skill-architect/scripts/architect_skills.py"`

- `$A report`: sizes, long descriptions, biggest sections.
- `$A dupes`: paragraphs that appear in two or more places.
- `$A concerns`: skills carrying incident detail that belongs in a note.
- `$A purge`: preview of what would leave every oversize skill (rules and workflow stay); `--apply` after the user agrees.
- `report`, `dupes`, `concerns` and `purge` take a repo: `$A report backend` (`main` = the main folder).
- `$A split <skill> --heading "Title"`: preview only; add `--apply` to shift that section under `reference/`, linked from where it was.

Rules: one skill, one job. Past about 15k characters, keep the workflow in SKILL.md and move reference material out.
Deduplicate only inside one concern. Do not split what works. Show the user the section and destination before
`--apply`. Then `sg.py build` and `sg.py eval`.
