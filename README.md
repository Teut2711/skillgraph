# skillgraph

A knowledge compiler for agent skill repositories.

Source files stay authoritative. A deterministic builder derives a searchable
**graph of nodes and edges** with full provenance (file + span + hash), so an
LLM can retrieve the exact bytes it needs and cite them, instead of guessing
which file matters.

## Why

- `grep` is literal; a graph follows `references` / `requires` / `alias_of` edges.
- Every node points at real bytes, so answers are grounded and citations checkable.
- The index is derived and disposable: delete it, rebuild, get the same result from
  unchanged inputs.
- No latent/soft-prompt encodings. API-only workflows stay supported.

## Three layers

```
CST/AST (per file, real parser)  ->  skill tree (merged, stable IDs)  ->  graph (nodes + edges)
                     skill.yaml declares what to extract; the builder stays generic
```

## Agent router (no install, no dependencies)

![skillgraph](assets/router.svg)

**A small set of skills and scripts that creates and manages more skills over time**, from recorded mistakes, rewards and
repeated work, so you do not correct your agent twice for the same thing. A second, standalone part of this repo: on every prompt it names the skill, section and past mistake worth reading. **The installer sets up what it needs**: it installs
[uv](https://docs.astral.sh/uv/) for your user if missing, creates `.claude/skills/skillgraph/.venv` (Python 3.12, no packages)
and adds the base skills (`skillgraph`, `skill-doctor`, `skill-architect`, `tool-smith`, `hook-plugin`, `review-comments`), their scripts,
and the hooks. Your repo's own environment is not touched. From your repo root:

```bash
curl -fsSL https://raw.githubusercontent.com/Teut2711/skillgraph/master/router/install.sh | bash
```

On Windows, the same from PowerShell:

```powershell
irm https://raw.githubusercontent.com/Teut2711/skillgraph/master/router/install.ps1 | iex
```

Or with [`npx skills`](https://github.com/vercel-labs/skills), from your repo root (on Windows in Git Bash):

```bash
npx skills add Teut2711/skillgraph --skill '*' --agent claude-code --copy -y
sh .claude/skills/skillgraph/run.sh skillgraph/scripts/sg.py install .
```

The first command only copies the six skills; the second adds the hooks, without which there are no briefs, learning or
rules. This way needs Python 3.12 or newer, or `uv`, already there, and leaves out the `/` menu entries (typing
`/skillgraph help` works) and the opencode plugin. After either way: `/skillgraph init`, edit the config, `/skillgraph scan`.

The scan reads the `.claude` folder, the Claude Code sessions and the scripts of the repo, and reports what it found;
nothing is read before it. Installing copies the engine and adds hooks on four events to `.claude/settings.json` (Claude Code): `SessionStart` for your
comments, `UserPromptSubmit` for the brief, `Stop` for learning and the token report, `SessionEnd` for the review. They read that repo's Claude Code transcripts and memory on your machine;
what they learn stays there, gitignored. opencode gets a
`skillgraph_brief` tool. Run it again to update; your own rows, mistakes and settings are kept.

```mermaid
flowchart LR
    P([your prompt]) --> R[[router: BM25 + what worked before]]
    S[(skills, docs, mistakes)] --> R
    R --> B[/what to read/] --> A([agent acts])
    A -->|learn, reward| S
    A -->|retyped chores| T[tool-smith: propose a CLI] --> S
```

| Command (`sh .claude/skills/skillgraph/run.sh skillgraph/scripts/sg.py ...`) | Does |
|---|---|
| `brief "<the ask>"` | what to read for this task |
| `learn "<what went wrong>" "<rule>"` | records a mistake; later briefs show it |
| `again <id> --when "<regex>"` | it happened again: proposes a rule that refuses the call, once you type `/skillgraph approve` |
| `user means "<words>" "<meaning>"`, `user mixup ...` | what you mean by your words, what you mixed up; this machine only, `/skillgraph me` shows it |
| `reward "<task words>" <skill> 1` | that route worked (`-1`: detour); counts half as much after two months |
| `review --all` | finds wrong turns in past sessions: records which skills the brief named were used (hit) or not (miss), learns command fixes, lists your pushback (hits and misses also at every stop, the rest at session end) |
| `tools` | studies local agent transcripts: scripts that want a CLI, failing and retyped commands, trend |
| `new <name> "<what>" "<asked as>"` | scaffolds a project tool |
| `resolve` | finishes a git merge conflict in skillgraph's own files |
| `usage --days 7` | token report: by kind, day and session, what loads every time, what to change |
| `doctor [repo or skill]`, `eval` | routing health and accuracy on your own prompts |

### A repo of repos

Install it once, in the folder you start your agent from. `sg.py repos` says what that folder is and what it uses:

```text
shop is a repo of repos
  .  (main folder)  31 skills, 7 mistakes
  backend  (submodule)  4 skills, 2 mistakes
  packages/ui  (package)  1 skills, 0 mistakes
  tools/borrowed  (separate clone)  not used, not part of this repo: set it to true under repos in config.json to use it
```

Each part keeps its own skills and mistakes in its own `.claude/skills`, and the part being worked in comes first.
A single repo needs none of this and works the same as before.

Add a submodule and it is used from your next request on. To see what changed since last time, type `/skillgraph scan`
(no tokens): repos, skills, mistakes and problems added or gone, and new commits per repo. Installing and scanning also give each
submodule its own empty mistakes and routing files, to commit in that repo; `repos_skip` in `config.json` leaves one out.

### Several developers on one repo

Commit what the installer adds. The hooks name no path or Python of your machine, so they run on every clone: with the Python
that `install.sh` made there, else any Python 3.12 or newer, else `uv`. A teammate who has none of these is told so once per
session, and nothing else happens. On Windows the hooks need Git Bash, which comes with
Git for Windows; without it they do nothing, rules included.

| In git, for everybody | Only on your machine |
|---|---|
| mistakes, rules, routing rows, verdicts, settings, skills | rewards, token reports, comments, history, what is kept about you |

- **Who**: the dashboard shows who recorded each mistake, added each skill and approved each rule, by their git `user.name`
  (never the address). For mistakes it is `git blame`: a line only on your disk is yours, a reworded one its last editor's.
- **Two people add a mistake**: no conflict when git merges or pulls on your machine, it keeps both lines. If one rewords a line while the other adds one right next to
  it, both wordings can stay: forget one.
- **A conflict in the JSON files**: hooks and rules go on with both sides, and nothing is written there until
  `sg.py resolve` joins them. Where they contradict each other it asks, and `--take top` or `bottom` settles it.
- **An approved rule refuses for everybody** once it is pulled. The refusal says who approved it.

Tested on Windows 11 and on Linux (Ubuntu). macOS is supported in the code but not tested.

### Dashboard

See and correct what it learned without knowing the folders. From your repo root:

Type this in Claude Code. The prompt hook handles it, so no model is called and it costs no tokens:

```text
/skillgraph init               # writes config.json: turn repos and the dashboard on or off there
/skillgraph scan               # then this reads the repo and sets it up
/skillgraph help               # lists the commands; they are also in the / menu with descriptions
/skillgraph dashboard          # starts it and opens your browser
/skillgraph dashboard stop
```

From a terminal instead:

```bash
uvx --from "skillgraph-py[web] @ git+https://github.com/Teut2711/skillgraph" skillgraph dashboard .
# open http://127.0.0.1:8000
```

| Page | Shows | You can |
|---|---|---|
| Overview | charts per day: suggestions that were used, how often you pushed back, tokens | hover, zoom, open as a table |
| Mistakes | corrections, who recorded them, their rules, and whether a skill states them | record, edit, forget, comment |
| Skills | every skill, newest first: where it came from, its text and files | select a range of lines and comment |
| Comments | what you asked and what the agent answered | comment, resolve |
| Problems | what the doctor found | mark to fix, later, not a problem; comment |
| About you | what you mean by your words, what you mixed up; on this machine only | add, delete |
| Rewards, Tokens, History | which skill worked for what, token use, what was added when | filter |

Comments work like a code review: the skill `review-comments` gives the agent the file, line range and your words at the
start of its next session; it answers, and asks you before resolving. It runs on your machine only and shows your prompts, so do not open it to a network. FastAPI and ReactPy, no
JavaScript build.

On first run it maps the repo (folders, languages, CLIs, READMEs) into `skill-doctor/REPO.md`, and each session end
rewrites it with what was learned. That file and the logs are gitignored.

**What it ships, and what grows.** The install brings a small base, and everything else is built on it from your own work:

| Ships | Grows in your repo |
|---|---|
| `.claude/`: hooks, six base skills and their scripts | new skills, asked for at a stop when work repeats |
| `.opencode/`: a plugin that injects the brief, with `brief` and `reward` tools | `mistakes.md`, `rules.json`, rewards, routing rows |
| `install.sh`: `uv` and a private Python environment | `REPO.md`, what it has understood of the project |

**Context is injected at two moments.** On a prompt: the brief (skill, section, related skills, past mistakes). On a
tool call: rules from `rules.json`, told once per session or, after you approve one, refused. `sg.py learn "<what went
wrong>" "<what to do>" --when "<regex>"` turns a mistake into such a rule. opencode gets the first moment.

**Skills form a graph.** Edges come from shared notes, scripts, words and explicit links; activation spreads from
the matched skills, so the brief also names neighbours and says why. The brief names a skill only when it is
certain, and gets more certain as skills prove right. It suggests the skill's scripts and notes that fit,
and marks scripts that change things as "ask first". `doctor` cross-checks skills (contradictions, one script run two
ways, rules no skill states, orphan scripts) and remembers your verdicts; `skill-architect purge` slims oversize skills.

**Skills grow progressively.** At each stop it asks for at most one thing, once: record a mistake you corrected, write a
skill for work repeated across sessions that no skill explains, or slim an oversize skill that was just loaded. It also
refreshes the token report daily and warns you once when a session's context grows heavy. Rewards
from each session (which skill was really used) tune later routing.

**Skills and memories are kept apart.** A skill says what to do and holds every time; a memory says what happened or how things
stood on a day, and lives in `<skill>/memories/`, linked from the skill. Agents, cheaper models above all, mix the two up. No
script can know how your project does it, so the agent looks first (`/skillgraph architect layout`) and notes your places under
`memory_files` in `config.json`. Patterns, with no model, then only choose what to read first; `/skillgraph architect kinds` has
the agent judge; what nobody judged is counted, never passed off as fine; verdicts are kept in `kinds.json` until the text changes, so nothing is read twice. Text moves only after you agree.

**What it cannot know by itself.** Requests match in any script, but only through words the skill also uses: a question in one
language does not find a skill written in another unless you add example requests in both. Corrections are noticed by pattern in
English and some Hindi. Scripts are listed for common languages, subcommands are recognised in Python only, and whether a script
changes things is guessed from English words. Skills in a folder that is not in `skill_roots` are named by the scan, not read.

Skills are found in nested folders too; a short pointer page is followed to the page it names. Installing never
overwrites a repo's own skill of the same name. `doctor` also flags skills a runtime would silently skip, broken
pointers and scripts that do not parse.

Companion skills: `hook-plugin` (writing hooks and plugins), `skill-architect` (is it in the right place and size), `skill-doctor` (is it right), `tool-smith` (CLI tools).
A cheap model can do the reading: [opencode](https://opencode.ai) summarizes each skill once, and the brief injects
that two-line gist. Off until `config.json` turns it on . Only the skills you list are ever sent.

```json
{
  "opencode": {"enabled": true, "model": "provider/model", "summarize": ["docs-*"]}
}
```

The coach is on by default: every 10 messages the `claude` command sends what you typed since, the commands that failed and the skills
involved to Claude Sonnet, with no tools, in the background. It uses your Claude plan. It reads as doctor, then as architect, and only
suggests: `/skillgraph doctor` lists the suggestions, and nothing is edited before you agree. In `config.json`:

```json
{
  "coach": {"enabled": true, "every": 10, "model": "sonnet"}
}
```

Rewards are recorded at every stop, with one line on screen when there is something new, unless `config.json` says `"rewards": {"enabled": false}`. The dashboard is on unless `config.json` says `"dashboard": {"enabled": false}`; its packages are fetched the first time you open it, never
otherwise.

`sg.py summarize` refreshes changed skills; `sg.py ask "<question>"` asks general questions.

Words your team uses go in `.claude/skills/skillgraph/curated.json`; where to look goes in `config.json`.
Measured on the repo it was built in (22 test prompts with a known answer, a small sample): first pick right 17, in
top three 19; 5 of 6 unrelated prompts left alone. Scoring rules were tuned after looking at misses, so read it
as optimistic. Everything runs locally unless you enable opencode.

To remove it: delete `.claude/skills/{skillgraph,skill-architect,skill-doctor,tool-smith}`, `.claude/commands/skillgraph`,
`.opencode/commands/skillgraph*`, `.opencode/plugins/skillgraph` and the `sg.py` entries in `.claude/settings.json`.

## Install

```bash
pip install skillgraph-py              # core (CLI + graph)
pip install "skillgraph-py[web]"       # + FastAPI/ReactPy UI
pip install "skillgraph-py[treesitter]"  # + richer multi-language parsing
```

From source:

```bash
git clone https://github.com/Teut2711/skillgraph
cd skillgraph
pip install -e ".[dev]"
```

## Quickstart

Run it in the folder you work in; it finds the rest.

```bash
cd your-project
skillgraph scan                        # what changed since last time: repos, skills, mistakes, problems
skillgraph dashboard                   # the same in the browser
```

This needs the agent router installed in the project (see above). In Claude Code, `/skillgraph scan` and
`/skillgraph dashboard` do the same without using tokens.

### One skill folder

To build and search the graph of a single skill folder, run these inside it, or name it as the first argument
(`skillgraph scan path/to/folder`).

```bash
skillgraph init                        # scaffold a new skill folder here
skillgraph scan                        # build graph.nodes.jsonl / graph.edges.jsonl
skillgraph check                       # lint rules (broken refs, orphans, cycles, staleness)
skillgraph report                      # health score
skillgraph query "rollback migration"
skillgraph explain skill.migration
skillgraph context "how do I revert a failed migration" --budget 1500
skillgraph up --port 8000              # scan + serve the UI in one shot
```

`skillgraph --help` lists all commands: `init, scan, check, report, query, explain, context, serve, up, dashboard`.

## Web UI (FastAPI + ReactPy)

```bash
skillgraph serve --port 8000     # serve an existing index
skillgraph up --port 8000        # rebuild the index, then serve
# open http://127.0.0.1:8000
```

The UI is pure Python (no JS build): point it at a `.skill` folder, Scan, search
nodes, click a node to see its exact source span plus in/out edges, run Check, and
assemble Context under a char budget.

Headless API:

```
GET /api/health?root=<path>                    -> {nodes, edges, errors, warnings, score, by_code}
GET /api/node/<node-id>?root=<path>            -> {node, body, out, in}
```

## Node / edge format

`graph.nodes.jsonl`

```json
{"id":"section.migration.safe","type":"section","title":"Safe migrations",
 "file":"SKILL.md","span":[12,28],"hash":"sha256:cd34...","summary":"",
 "tags":[],"aliases":[],"meta":{}}
```

`graph.edges.jsonl`

```json
{"from":"skill.migration","rel":"contains","to":"section.migration.safe"}
```

Node types: `skill section step file symbol config sql_table sql_query example concept`
Edge relations: `contains references requires depends_on implements prerequisite alias_of example_of same_as`

## Layout

```
src/skillgraph/
  model.py          Node / Edge / Graph
  spec.py           skill.yaml loader + defaults
  scanner.py        repo walk + ignore rules
  parsers/          markdown, python_ast, sql
  graph_builder.py  orchestrates extraction + resolution + dedup
  store.py          jsonl + sqlite (FTS5) + search
  dedup.py          exact / title dedupe -> same_as edges
  validate.py       lint rules (E001, E002, W001, W010, ...)
  report.py         health + token budget
  ops.py            shared load / check / context helpers
  scaffold.py       `skillgraph init` project template
  paths.py          package-data access (queries, skill template)
  cli.py            command line
  web/              FastAPI + ReactPy UI
  data/queries/     tree-sitter query files (shipped)
  data/skill/       the agent-facing skill (shipped)
examples/           a sample .skill repo
tests/              pytest suite
```

## Development

```bash
make install-dev    # editable install with dev + web extras
make test           # pytest with coverage
make lint           # pylint (10/10) + ruff
make build          # sdist + wheel
make check          # lint + test
```

## Publishing

Release is tag-driven (trusted publishing). See [PUBLISHING.md](PUBLISHING.md).

```bash
# bump version in pyproject.toml, then:
git tag v0.1.0
git push origin v0.1.0     # .github/workflows/publish.yaml builds + uploads to PyPI
```

## Design rules

1. YAML is policy; parsers are facts. Never encode code semantics in YAML.
2. Every node keeps `file` + `span` + `hash`.
3. Extractors are deterministic; no LLM in the build.
4. Dedup emits `same_as` edges, never rewrites sources.
5. Risky fixes become reviewable patches, not silent writes.
