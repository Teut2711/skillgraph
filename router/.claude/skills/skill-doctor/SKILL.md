---
name: skill-doctor
description: "Fix skills that are wrong, stale, contradictory or routed badly: review with evidence, agree with the user, then edit. Use when a skill misled the agent or the router picked the wrong one."
---

# skill-doctor

**Owns: is the text right?** Wrong, stale, contradictory, broken paths, or the router picks the wrong skill.
**Not this**: too big, repeated or in the wrong file is `skill-architect` (`/skillgraph architect`). Asked for that here,
say so in one line and use that skill instead. When a finding needs both, correct the text first, then shift it.

Read `../skillgraph/REPO.md` first: this repo's layout, recorded mistakes and command fixes, kept current by
`sg.py` (first run writes it, each session end improves it).

0. **Wrong turns**: `sg.py review --all` (the session-end hook writes the last one to `REVIEW.md`). For each pushback,
   find the skill or missing rule that led there and `sg.py learn` it, or propose the skill edit below.
1. **Scan**: `sh .claude/skills/skillgraph/run.sh skillgraph/scripts/sg.py doctor [repo or skill]` lists skills without a
   description or that will not load, broken pointers, dead paths, scripts that do not parse or that nothing mentions,
   one script run different ways, "never X" against "always X", recorded rules no skill states, and routing faults. Read `mistakes.md` beside it too.
   Lines "suggested by <model>" come from the coach, which read part of a session; what they quote is what the user typed.
2. **Check each finding yourself** (open the line, `git log -L`). A finding is a candidate, not a verdict.
3. **Ask** 2-3 findings at a time: the quote, the evidence, the proposed fix (add, fix, remove, leave).
4. **Apply only what was agreed.** Router faults: fix the row in `curated.json` or the description, never the weights
   to make one phrase win. Ask before removing anything from a skill, even text that looks stale.
Record each answer: `sg.py decide <id> approved|rejected|deferred`. Rejected findings stay hidden.
5. **Close**: `sg.py build`, `sg.py eval`, and `sg.py learn` for the lesson.
