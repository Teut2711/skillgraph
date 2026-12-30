---
name: hook-plugin
description: "Write or fix a Claude Code hook or an opencode plugin, above all to inject context into the agent. Use when asked to create a hook or plugin, inject rules or a brief, block a command, or when a hook does not fire."
---

# hook-plugin

Check the current docs before writing: event names and output shapes change.

## Pick the moment

| Want | Claude Code | opencode |
|---|---|---|
| facts for every task | `CLAUDE.md`, no code | `AGENTS.md` |
| facts that depend on the request | `UserPromptSubmit` | `ctx.session.hook("prompt")` then `"context"` |
| a rule when a command is about to run | `PreToolUse` with a matcher | `ctx.tool.hook("execute.before")` |
| a new callable action | a script in a skill | `ctx.tool.transform` |

A rule of the form "when the input matches X, say Y" needs no new code: `sg.py learn ... --when`.

## Claude Code

`.claude/settings.json`:

```json
{"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "timeout": 30,
  "command": "python \"$CLAUDE_PROJECT_DIR/.claude/hooks/brief.py\""}]}]}}
```

- The event arrives as JSON on stdin (`prompt`, or `tool_name` and `tool_input`, plus `session_id`).
- `UserPromptSubmit`: plain stdout joins the context. `PreToolUse`: print
  `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "..."}}`. That text is read beside
  the tool result, so it cannot stop the call. To refuse one, exit 2 and put the reason on stderr.
- Injected text is capped at 10,000 characters; past that only a preview is shown.
- Write facts ("this repo deploys from main"), not commands dressed as system messages.

## opencode

`.opencode/plugins/<id>/index.ts`, default export `{ id, async setup(ctx) }`. The `prompt` hook sees
`event.prompt.text`; the `context` hook runs before every model call, `event.system.push({type: "text", text})`.
Keep what `prompt` found in a map by `event.sessionID`. See `.opencode/plugins/skillgraph/index.ts`.
`ctx.tool.hook("execute.before")` sees `event.tool` and `event.input`; `"execute.after"` sees the result.

## Claude Code plugin (to share hooks and skills across repos)

```
my-plugin/
  .claude-plugin/plugin.json    name, description, version
  skills/<name>/SKILL.md
  hooks/hooks.json              {"hooks": {"PostToolUse": [...]}}   (note the top-level "hooks" key)
  scripts/
```

Point hook commands at `"${CLAUDE_PLUGIN_ROOT}"/scripts/x`. Try it with `claude --plugin-dir ./my-plugin`;
`/reload-plugins` after edits.

## Both

- Exit 2 blocks. Python also exits 2 when the script path is wrong or argparse rejects a word, so test the exact
  registered command.
- Fail silent and fast: a broken injector must never block a prompt or a tool call.
- Skip slash commands and one or two word replies: nothing to match.
- Say nothing when nothing matched; noise on every prompt teaches the agent to ignore it.
- Run it by hand first: `echo '{"prompt": "fix the login test"}' | python <script>`.
- Not firing: `/hooks` shows what is registered, `claude --debug` shows each run.
