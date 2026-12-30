---
name: review-comments
description: "Handle the review comments the user left in the skillgraph dashboard on a skill, a line range, a mistake or a problem: do what they ask, answer, then ask before resolving. Use when comments arrive at session start or in a brief, or when the user says 'review comments', 'my comments', 'resolve comments'."
---

# review-comments

Works like comments on a pull request. The user selects lines of a skill in the dashboard and writes a comment; you get
it at the start of the next session, with the file and the line range as they are now.

`RC="python .claude/skills/review-comments/scripts/review_comments.py"` (use the same Python as the repo's skillgraph hooks)

## Steps

1. `$RC list`: every open comment, as `file:start-end "the selected text": the comment`.
2. Open the file at those lines and do what the comment asks. "Text changed since" means the selected lines were edited
   later: check whether the comment still applies.
3. `$RC answer <id> "<what was done>"`: one or two sentences, with the file changed. If it was not done, say why.
4. **Ask the user whether to resolve the answered ones**, all in one question. Only after a yes: `$RC resolve <id>...`.
   That clears them; the text stays in `resolved.jsonl` and in the dashboard's history.

Never resolve a comment without that yes. If the comment corrects a habit and not only one line, also record it:
skillgraph's `sg.py learn`.

## Files

| File | Holds |
|---|---|
| `comments.jsonl` | open comments: `on`, `file`, `lines` (start, end), `quote` (selected text), `text`, `reply` |
| `resolved.jsonl` | cleared comments with the date |

Both are local, not committed. The user can also comment and resolve in the dashboard (see skill `skillgraph`).
