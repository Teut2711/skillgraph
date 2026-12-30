/**
 * Injects the brief for each prompt into opencode's system context, and offers it as a `skillgraph.brief` tool.
 * Both run the same `sg.py brief` command as the Claude Code hook, minus Claude's private memory.
 */
import { execFile } from "node:child_process"
import { existsSync } from "node:fs"
import { dirname, join, parse } from "node:path"
import { promisify } from "node:util"

const launch = promisify(execFile)
const ENGINE = join(".claude", "skills", "skillgraph", "scripts", "sg.py")
const COMMENTS = join(".claude", "skills", "review-comments", "scripts", "review_comments.py")

/** The nearest folder, from `from` upwards, that has the engine installed. */
const installedAt = (from: string): string | undefined => {
  if (existsSync(join(from, ENGINE))) return from
  return from === parse(from).root ? undefined : installedAt(dirname(from))
}

/** The engine's own Python, which install.sh makes, else the repo's, else whatever is on PATH. */
const interpreter = (repo: string): string => {
  const inside = process.platform === "win32" ? join("Scripts", "python.exe") : join("bin", "python")
  const own = [join(repo, ".claude", "skills", "skillgraph", ".venv", inside), join(repo, ".venv", inside)].find(existsSync)
  if (own) return own
  return process.platform === "win32" ? "python" : "python3"
}

export default {
  id: "skillgraph",
  async setup(ctx: any) {
    const repo = installedAt(ctx.location.directory)
    if (!repo) return

    const ask = async ({ task }: { task: string }) => {
      try {
        const { stdout } = await launch(interpreter(repo), [ENGINE, "brief", task], {
          cwd: repo,
          env: { ...process.env, PYTHONUTF8: "1" },
          timeout: 60_000,
          windowsHide: true,
        })
        return { content: stdout.trim(), ok: true }
      } catch (failure: any) {
        return { content: `skillgraph could not run: ${failure.stderr || failure.message}`, ok: false }
      }
    }

    /** Comments left in the dashboard, the opencode side of the SessionStart hook. */
    const comments = async (): Promise<string> => {
      if (!existsSync(join(repo, COMMENTS))) return ""
      try {
        const options = { cwd: repo, env: { ...process.env, PYTHONUTF8: "1" }, timeout: 30_000, windowsHide: true }
        return (await launch(interpreter(repo), [COMMENTS, "hook"], options)).stdout.trim()
      } catch {
        return ""
      }
    }

    // Context injection, the opencode side of the UserPromptSubmit hook: brief on each prompt, add it to each call.
    if (ctx.session?.hook) {
      const briefs = new Map<string, string>()
      const notes = new Map<string, string>() // read once, at a session's first prompt
      await ctx.session.hook("prompt", async (event: any) => {
        const task = String(event?.prompt?.text ?? "").trim()
        briefs.delete(event.sessionID)
        if (!notes.has(event.sessionID)) notes.set(event.sessionID, (await comments()).slice(0, 4000))
        if (task.startsWith("/") || task.split(/\s+/).length < 3) return
        const { content, ok } = await ask({ task: task.slice(0, 600) })
        // Never inject our own failure; doc and past-mistake lines still count when no skill matched.
        if (ok && content !== "skill: no match, search normally") briefs.set(event.sessionID, content.slice(0, 4000))
      })
      await ctx.session.hook("context", (event: any) => {
        const brief = briefs.get(event.sessionID)
        if (brief) event.system.push({ type: "text", text: `skillgraph (open only what is named here):\n${brief}` })
        const note = notes.get(event.sessionID)
        if (note) event.system.push({ type: "text", text: note })
      })
    }

    await ctx.tool.transform((tools: any) => {
      tools.namespace({ name: "skillgraph", description: "Finds the skill and past mistakes that fit a task" })
      tools.add({
        name: "brief",
        description: "Call before starting a non-trivial task to learn which skill file and section to open.",
        options: { namespace: "skillgraph", codemode: true },
        input: {
          type: "object",
          required: ["task"],
          additionalProperties: false,
          properties: { task: { type: "string", description: "The request, worded as it was given" } },
        },
        execute: async (input: { task: string }) => ({ content: (await ask(input)).content }),
      })
      tools.add({
        name: "reward",
        description: "After using a skill: score 1 if the route helped, -1 if it was a detour. Later briefs learn it.",
        options: { namespace: "skillgraph", codemode: true },
        input: {
          type: "object",
          required: ["task", "skill", "score"],
          additionalProperties: false,
          properties: { task: { type: "string" }, skill: { type: "string" }, score: { type: "integer", enum: [1, -1] } },
        },
        execute: async (input: { task: string; skill: string; score: number }) => {
          try {
            await launch(interpreter(repo), [ENGINE, "reward", input.task, input.skill, String(input.score)], { cwd: repo })
            return { content: "recorded" }
          } catch (failure: any) {
            return { content: `not recorded: ${failure.stderr || failure.message}` }
          }
        },
      })
    })
  },
}
