/**
 * Gives opencode a `skillgraph.brief` tool: ask it what to read before starting a task.
 * The tool runs the same `sg.py brief` command as the Claude Code hook, minus Claude's private memory.
 */
import { execFile } from "node:child_process"
import { existsSync } from "node:fs"
import { dirname, join, parse } from "node:path"
import { promisify } from "node:util"

const launch = promisify(execFile)
const ENGINE = join(".claude", "skills", "skillgraph", "scripts", "sg.py")

/** The nearest folder, from `from` upwards, that has the engine installed. */
const installedAt = (from: string): string | undefined => {
  if (existsSync(join(from, ENGINE))) return from
  return from === parse(from).root ? undefined : installedAt(dirname(from))
}

/** The repo's own virtual environment if it has one, else whatever Python is on PATH. */
const interpreter = (repo: string): string => {
  const inside = process.platform === "win32" ? join("Scripts", "python.exe") : join("bin", "python")
  const own = join(repo, ".venv", inside)
  if (existsSync(own)) return own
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
        return { content: stdout.trim() }
      } catch (failure: any) {
        return { content: `skillgraph could not run: ${failure.stderr || failure.message}` }
      }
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
        execute: ask,
      })
    })
  },
}
