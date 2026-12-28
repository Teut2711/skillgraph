---
name: skill-doctor
description: "Fix skills that are wrong, stale, contradictory or routed badly: review with evidence, agree with the user, then edit. Use when a skill misled the agent or the router picked the wrong one."
---

# skill-doctor

`python` means the repo's venv interpreter if it has one (here `.venv/Scripts/python.exe`).

Read `REPO.md` beside this file first: this repo's layout, recorded mistakes and command fixes, kept current by
`sg.py` (first run writes it, each session end improves it).

0. **Wrong turns**: `sg.py review --all` (the session-end hook writes the last one to `REVIEW.md`). For each pushback,
   find the skill or missing rule that led there and `sg.py learn` it, or propose the skill edit below.
1. **Scan**: `python .claude/skills/skillgraph/scripts/sg.py doctor` lists skills without a
   description, dead paths, missing routing rows and ambiguous rows. Read `mistakes.md` beside it too.
2. **Check each finding yourself** (open the line, `git log -L`). A finding is a candidate, not a verdict.
3. **Ask** 2-3 findings at a time: the quote, the evidence, the proposed fix (add, fix, remove, leave).
4. **Apply only what was agreed.** Router faults: fix the row in `curated.json` or the description, never the weights
   to make one phrase win. Ask before removing anything from a skill, even text that looks stale.
5. **Close**: `sg.py build`, `sg.py eval`, and `sg.py learn` for the lesson.
