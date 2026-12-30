---
description: "Is the skill text right? Find what is wrong, stale, contradictory or badly routed. [repo or skill]"
argument-hint: "[repo or skill]"
disable-model-invocation: true
---

Use the skill-doctor skill, starting from `uv run --no-project --python 3.12 .claude/skills/skillgraph/scripts/sg.py doctor [repo or skill]`. Limit it to the repo or skill named here, if any: $ARGUMENTS
