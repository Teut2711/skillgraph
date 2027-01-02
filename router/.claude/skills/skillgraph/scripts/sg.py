"""Skill graph: find the one skill/section a task needs, learn from outcomes, propose tools.

    sg.py brief "<user's words>"                 ranked skills + sections + docs + past problems
    sg.py reward "<task words>" <skill> 1|-1     that route worked / was a detour (feeds the router)
    sg.py tools [--write]                        repeated commands and recurring problems -> tool candidates
    sg.py review [--all]                         wrong turns in past sessions: rewards, command fixes, pushback
    sg.py coach                                  a model reads what is new in this session: doctor, then architect
    sg.py summarize                              opencode writes the gist the brief injects, per changed skill
    sg.py ask "<question>" [--file f]            general information from opencode (model in config.json)
    sg.py doctor [repo or skill]                 what is broken, stale or contradictory in the skills
    sg.py usage [--days 7]                       token report for the user, saved to USAGE.md
    sg.py decide <id> approved|rejected|deferred verdict on a doctor finding; rejected ones stay hidden
    sg.py eval                                   router accuracy on curated test prompts
    sg.py learn "<what went wrong>" "<rule>"     recorded mistake, shown by later briefs
    sg.py amend <id> "<what>" "<rule>"           reword a recorded mistake (ids: sg.py state, or the dashboard)
    sg.py forget <id>                            drop a recorded mistake; its text stays in history.jsonl
    sg.py new <name> "<what>" "<asked as>"       scaffold a project tool (skill + script + routing row)
    sg.py hook                                   the brief, for Claude Code's UserPromptSubmit hook
    sg.py agent                                  newest mistake rules, for Claude Code's SubagentStart hook
    sg.py help                                   the commands, as /skillgraph help lists them
    sg.py dashboard [stop]                       start or stop the dashboard
    sg.py hint                                   one tip at session start (SessionStart hook)
    sg.py stop                                   at each stop: ask for one missing lesson or skill (Stop hook)
    sg.py guard                                  rules.json, for Claude Code's PreToolUse hook
    sg.py install <repo>                         put the engine and its hook into another repo
    sg.py scan                                   read every repo again and say what changed since the last scan
    sg.py resolve [--take top|bottom]            finish a git merge conflict in skillgraph's own files
    sg.py repos                                  what kind of project this folder is, and the parts found in it
    sg.py state                                  everything recorded so far, as JSON, for `skillgraph dashboard`
    sg.py build                                  rebuild graph.json (brief does it when stale)

Everything is derived from disk. Curated routing rows live in curated.json.
"""
from __future__ import annotations

import argparse
import difflib
import fnmatch
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import checks
import kinds
import manifest
import repos
import shared
from graph import activate, edges

from router import Router, fields, tokens, weigh, words

sys.path.append(str(Path(__file__).resolve().parents[2] / "review-comments" / "scripts"))
try:
    import review_comments
except ImportError:  # a repo may have a skill of its own under that name
    review_comments = None

HERE = Path(__file__).resolve().parent
DATA = HERE.parent
# The skill lives at <repo>/<agent dir>/skills/skillgraph/scripts; everything project-specific is in config.json.
ROOT = HERE.parents[3].resolve()
GRAPH = DATA / "graph.json"
CONFIG = DATA / "config.json"
CURATED = DATA / "curated.json"
LOG = DATA / "log.jsonl"
STUDY = DATA / "study.jsonl"
FIXES = DATA / "fixes.json"
REVIEW = DATA / "REVIEW.md"
DOCTOR = DATA / "REPO.md"
SUMMARIES = DATA / "summaries.json"
BATCH = DATA / "summarize.tmp"
IDEAS = DATA / "TOOL_IDEAS.md"
RULES = DATA / "rules.json"
SEEN = DATA / "seen.json"
DECISIONS = DATA / "decisions.json"
HISTORY = DATA / "history.jsonl"
KINDS = DATA / "kinds.json"  # what was judged a skill or a memory; in git, so a team reads each text once
IDLE = 3600  # seconds without a new line, after which a session counts as over
BASE = {"skillgraph", "skill-doctor", "skill-architect", "tool-smith", "hook-plugin", "review-comments"}
ROW_SHARE, EARNED = 0.4, 1.0  # scored on 300 real prompts: right names 22% -> 67%, silent when none fits 52% -> 95%
SHARE = 0.3  # of the router's belief a skill needs to be named: on 2,382 real requests misses fell 146 -> 89, hits 42 -> 40
SUGGESTED = 0.5  # reward for opening a skill the brief had named; also what a miss takes away
WAIT = 2         # requests after the brief in which the skill it named may still be opened
RESULTS = {"hit": SUGGESTED, "miss": -SUGGESTED, "found": 1}  # found: opened though the brief did not name it
# A script whose path or first lines name a change is shown with a warning, not as something to just run.
MUTATES = re.compile(r"(?<![a-z])(delete|truncate|drop|destroy|wipe|remove|overwrite|reset|restart|rollout|deploy|release|publish|send|apply|push|kill|purge|migrate|backfill)(?:e?s)?(?![a-z])", re.I)
DEFAULTS = {"skill_roots": [".claude/skills", ".agents/skills", "~/.claude/skills"],
            "doc_dirs": [".claude/agents", ".claude/commands", ".claude/codemaps", ".claude/flows", ".claude/incidents", "docs"],
            "problem_tables": [], "lesson_files": [], "memory_files": [], "repos": {}, "repos_add": [], "repos_skip": [],
            "rewards": {"enabled": True},
            "agents": {"rules": 15},  # newest mistake rules handed to every agent that starts; 0 = off
            "coach": {"enabled": True, "every": 10, "model": "sonnet"}, "dashboard": {"enabled": True}, "opencode": {"enabled": False, "model": "", "summarize": []}}


def settings() -> dict:
    """config.json over the defaults. A key that starts with // is a note."""
    if CONFIG.is_file():
        chosen = DEFAULTS | shared.load(CONFIG)
        # "repos": {"path": true or false} is what init writes; the two lists do the same by hand.
        for key, wanted in (("repos_add", True), ("repos_skip", False)):
            chosen[key] = [*chosen[key], *(name for name, used in chosen["repos"].items() if used is wanted)]
        return chosen
    if CONFIG.with_suffix(".yaml").is_file():  # going on with the defaults would look in the wrong places
        raise SystemExit("skillgraph's settings are now in config.json: run its install.sh again to convert config.yaml")
    return DEFAULTS


SETTINGS = settings()


def located(name: str) -> Path:
    path = Path(name).expanduser()
    return path if path.is_absolute() else ROOT / path


kinds.declare(SETTINGS["memory_files"])
SKILL_ROOTS = [located(p) for p in SETTINGS["skill_roots"]]
PARTS = repos.inspect(ROOT, SETTINGS["repos_add"], SETTINGS["repos_skip"])
INNER = {part["path"]: part["folder"] for part in PARTS if not part["why"]}
OWN_GIT = {name: folder for name, folder in INNER.items() if (folder / ".git").exists()}
DOC_DIRS = [located(p) for p in SETTINGS["doc_dirs"]]
DOC_DIRS += [folder / p for folder in INNER.values() for p in SETTINGS["doc_dirs"] if p.startswith(".")]
TRANSCRIPTS = (Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
               / (os.environ.get("CLAUDE_CODE_PROJECT_DIR_NAME") or re.sub(r"[^A-Za-z0-9]", "-", str(ROOT))))
SCRIPTS = {".py", ".ps1", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".lua", ".go", ".bat", ".cmd"}
SKIPPED_DIRS = {".venv", "node_modules", "__pycache__", "reference", "templates", "examples", "memories"}
HEADING = re.compile(r"^(#{2,3})\s+(.*?)\s*$")
FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def rel(path: Path) -> str:
    if path.is_relative_to(ROOT):
        return path.relative_to(ROOT).as_posix()
    return f"~/{path.relative_to(Path.home()).as_posix()}" if path.is_relative_to(Path.home()) else path.as_posix()


def description(text: str) -> str:
    front = FRONT.match(text)
    if not front:
        return ""
    found = re.search(r"^description:[ \t]*(.*(?:\n[ \t]+.*)*)", front.group(1), re.M)
    return " ".join(found.group(1).split()).lstrip(">|- ").strip("\"'") if found else ""


def headings(text: str) -> list[dict]:
    out, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        found = None if fenced else HEADING.match(line)
        if found:
            out.append({"heading": found.group(2), "line": number})
    return out


def declared_name(text: str) -> str:
    front = FRONT.match(text)
    found = re.search(r"^name:[ \t]*[\"']?([^\"'\r\n]+)", front.group(1), re.M) if front else None
    return found.group(1).strip() if found else ""


def pointer_target(page: Path) -> str:
    """What a pointer stub names: a short SKILL.md that only sends the reader to another SKILL.md."""
    body = FRONT.sub("", read(page))
    found = re.search(r"`([^`\n]+/SKILL\.md)`|\]\(([^)\n]+/SKILL\.md)\)", body) if len(body) < 700 else None
    return (found.group(1) or found.group(2)) if found else ""


def home_of(file: str) -> str:
    """The submodule a shown path belongs to; "" is the main folder (or the user's home)."""
    return repos.holding(file, list(INNER))


def project() -> str:
    """For `sg.py repos`: the layout, and what each part has of its own."""
    count = Counter(home_of(rel(folder / "SKILL.md")) for folder in skill_dirs().values() if folder.is_relative_to(ROOT))
    out = [f"{ROOT.name} is {repos.layout(PARTS)}"]
    for name, kind, why in [("", "main folder", ""), *((p["path"], p["kind"], p["why"]) for p in PARTS)]:
        ledger = None if why else data_file(name, "mistakes.md")
        told = sum(line.startswith("- ") for line in read(ledger).splitlines()) if ledger and ledger.is_file() else 0
        out.append(f"  {name or '.'}  ({kind})  " + (f"not used, {why}" if why else f"{count[name]} skills, {told} mistakes"))
    return "\n".join(out)


def data_file(repo: str, name: str) -> Path:
    """mistakes.md and curated.json live with the repo they are about."""
    return (INNER[repo] / ".claude" / "skills" / "skillgraph" / name) if repo else DATA / name


def kept(name: str) -> list[Path]:
    return [file for repo in ("", *INNER) if (file := data_file(repo, name)).is_file()]


def followed(page: Path, name: str) -> Path:
    """The real page behind a stub. It must call itself by the same name, so a mere cross-reference stays put."""
    target = pointer_target(page)
    for candidate in (ROOT / target, page.parent / target, *(top / target for top in INNER.values())) if target else ():
        if candidate.is_file() and declared_name(read(candidate)) == name:
            return candidate.resolve()
    return page.resolve()


def skill_dirs() -> dict[str, Path]:
    """Every skill by name, nested folders included, each at the page that holds its text."""
    found: dict[str, Path] = {}
    claimed: set[Path] = set()
    inner_roots = [(repo, top / p) for repo, top in INNER.items() for p in SETTINGS["skill_roots"] if not p.startswith("~")]
    for repo, base in [*(("", base) for base in SKILL_ROOTS), *inner_roots]:
        # Flat skills first: they are what a runtime discovers, and their stubs claim the nested pages.
        # Nested folders only inside the repo: under the home folder a runtime reads one level, and so do we.
        pages = base.rglob("SKILL.md") if base.resolve().is_relative_to(ROOT) else base.glob("*/SKILL.md")
        for page in sorted(pages, key=lambda p: (len(p.parts), p.as_posix())):
            inside = page.parent.relative_to(base).parts
            if not inside or SKIPPED_DIRS.intersection(inside) or page.resolve() in claimed:
                continue
            name = inside[0] if len(inside) == 1 else declared_name(read(page)) or "-".join(inside)
            if repo and name in BASE:
                continue  # its own copy of these; the main folder's is the one that runs
            # Same name in two repos: the later one is told apart the way Claude Code does it.
            name = f"{repo}:{name}" if repo and name in found and found[name] != page.parent.resolve() else name
            if name not in found:
                real = followed(page, name.rpartition(":")[2])
                claimed |= {page.resolve(), real}
                found[name] = real.parent
    return found


def cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def problem_files() -> list[Path]:
    return [f for pattern in SETTINGS["problem_tables"] for f in sorted(ROOT.glob(pattern))]


def lesson_files() -> list[Path]:
    return [f for pattern in SETTINGS["lesson_files"] for f in sorted(ROOT.glob(pattern))]


def lessons() -> list[dict]:
    """Every recorded problem or lesson: the improvement loop's memory."""
    out = []
    for table in problem_files():
        for number, line in enumerate(read(table).splitlines(), 1):
            row = cells(line) if line.startswith("|") else []
            # | number | problem | found by | cause | fix | state |
            if len(row) == 6 and row[0].isdigit():
                out.append({"text": row[1], "cause": row[3], "fix": row[4], "state": row[5],
                            "where": f"{rel(table)}:{number}"})
    for file in kept("mistakes.md"):
        for number, line in enumerate(read(file).splitlines(), 1):
            if line.startswith("- "):
                out.append({"text": line[2:], "cause": "", "fix": "", "state": "mistake", "where": f"{rel(file)}:{number}"})
    for key, sessions in (json.loads(read(FIXES)) if FIXES.is_file() else {}).items():
        if len(sessions) >= 2:
            wrong, right = key.split(" => ")
            out.append({"text": f"`{wrong}` fails here; use `{right}`", "cause": "", "fix": "", "state": "mistake",
                        "where": f"{len(sessions)} sessions"})
    for file in lesson_files():
        for number, line in enumerate(read(file).splitlines(), 1):
            if line.startswith("- ") and len(line) > 40 and not re.search(r"https?://|\((pass|FAIL)\b|\bFAIL \(", line):
                out.append({"text": line[2:], "cause": "", "fix": "", "state": "lesson", "where": f"{rel(file)}:{number}"})
    return out


def newest_rules(most: int) -> list[str]:
    """The rules of the newest recorded mistakes: an agent that starts work never saw the prompt the brief went with."""
    rows = [line[2:] for file in kept("mistakes.md") for line in read(file).splitlines()
            if line.startswith("- ") and " Rule: " in line]
    rows.sort(key=lambda row: row[:10], reverse=True)  # each starts with its date
    return [row.partition(" Rule: ")[2][:200] for row in rows[:max(most, 0)]]


def memories(query: str) -> list[str]:
    """Claude's own memory notes that match this prompt, ranked like any other lesson."""
    notes = []
    for file in sorted((TRANSCRIPTS / "memory").glob("*.md")):
        if file.name != "MEMORY.md":
            text = read(file)
            notes.append({"text": f"{file.stem.replace('_', ' ')} {description(text)}", "about": description(text), "file": file})
    if not notes:
        return []
    return [f"memory {n['file'].name}: {n['about'][:110]}" for score, n in idf_rank(query, notes, "text")[:2] if score >= 0.35]


def outcomes() -> list[dict]:
    """log.jsonl as signed evidence for the router; a result loses half its weight every two months."""
    if not LOG.is_file():
        return []
    out = []
    for line in read(LOG).splitlines():
        row = json.loads(line)
        age = (date.today() - date.fromisoformat(row["date"])).days
        out.append({"skill": row["skill"], "value": 0.8 * row["score"] * 0.5 ** (age / 60),
                    "words": sorted(words(row["task"]))})
    return out


SOURCES: list[Callable[[dict[str, Path]], Iterable[Path]]] = []


def source(find: Callable[[dict[str, Path]], Iterable[Path]]) -> Callable[[dict[str, Path]], Iterable[Path]]:
    """Marks a function that names files the graph is made from, given the skill folders. The graph then follows them:
    a new kind of source is a new function with this mark, and nothing that is here already changes.

    Not the repo's own code, which the map only counts: listing it costs more than all the rest, so it is renewed with each build.
    """
    SOURCES.append(find)
    return find


@source
def settings_files(_: dict[str, Path]) -> list[Path]:
    return [CONFIG, ROOT / ".gitmodules", *kept("curated.json")]


@source
def learned_files(_: dict[str, Path]) -> list[Path]:
    return [LOG, FIXES, *kept("mistakes.md"), *problem_files(), *lesson_files()]


@source
def skill_files(folders: dict[str, Path]) -> list[Path]:
    out = []
    for folder in folders.values():
        inside = manifest.walk(folder, "SKILL.md")
        out += [folder / "SKILL.md", *folder.glob("reference/*.md"), *scripts_of(folder, inside), *kinds.memory_files(folder, ROOT, inside)]
    return out


@source
def doc_files(_: dict[str, Path]) -> list[Path]:
    return [f for folder in DOC_DIRS for f in folder.rglob("*.md") if f.parent.name != "skillgraph"]


@source
def engine_files(_: dict[str, Path]) -> list[Path]:
    """Another version of this program may read the same files differently."""
    return list(HERE.glob("*.py"))


def inputs(folders: dict[str, Path]) -> list[Path]:
    return [f for f in dict.fromkeys(f for find in SOURCES for f in find(folders)) if f.is_file()]


def curation() -> dict:
    """Project routing rows; a project without them still routes on skill text."""
    out = {"tasks": {}, "test": []} | shared.load(CURATED)
    dirs = skill_dirs() if INNER else {}
    for repo in INNER:
        rows = shared.load(data_file(repo, "curated.json"))
        # A submodule names its skills plainly; here one may carry the submodule's name.
        full = {name: f"{repo}:{name}" if f"{repo}:{name}" in dirs else name for name in rows.get("tasks", {})}
        out["tasks"] |= {full[name]: asked for name, asked in rows.get("tasks", {}).items()}
        out["test"] = [*out["test"], *([p, full.get(want, want)] for p, want in rows.get("test", []))]
    return out


def walked(patterns: tuple[str, ...]) -> list[str]:
    """The same for a folder that is not in git: everything but what tools put there."""
    out = []
    for top, inner, names in os.walk(ROOT):
        inner[:] = sorted(d for d in inner if d not in {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "dist", "build"})
        shown = [Path(top, name).relative_to(ROOT).as_posix() for name in sorted(names)]
        out += [name for name in shown if not patterns or any(fnmatch.fnmatchcase(name, p) for p in patterns)]
        if len(out) > 20_000:
            break
    return out


def tracked(*patterns: str) -> list[str]:
    """Files of the main folder and of every submodule, as paths from the main folder."""
    out = []
    tops = {"": ROOT, **OWN_GIT}
    with ThreadPoolExecutor(8) as pool:  # each waits for its own git
        answers = list(pool.map(lambda top: shared.git(top, "-c", "core.quotePath=off", "ls-files", "-co", "--exclude-standard",
                                                       *patterns), tops.values()))
    if not any(answers) and not shared.git(ROOT, "rev-parse", "--git-dir"):
        return walked(patterns)
    for repo, listed in zip(tops, answers):
        out += [f"{repo}/{name}" if repo else name for name in listed.splitlines() if name.rstrip("/") not in OWN_GIT]
    return out


def is_cli(name: str, known: dict) -> bool:
    """Does this Python file take subcommands? Remembered in `known` until the file changes."""
    try:
        now = (ROOT / name).stat()
    except OSError:
        known.pop(name, None)
        return False
    stamp = [now.st_mtime_ns, now.st_size]
    if known.get(name, [None])[0] != stamp:
        known[name] = [stamp, "add_subparsers(" in read(ROOT / name)]
    return known[name][1]


def repo_map(clis: dict) -> list[dict]:
    """What any repo looks like, derived each build: top folders with their languages, manifests, CLIs, README."""
    manifests = {"package.json", "pyproject.toml", "Cargo.toml", "go.mod", "Makefile", "docker-compose.yaml",
                 "docker-compose.yml", "build.gradle.kts", "pom.xml", "Gemfile"}
    folders: dict[str, dict] = {}
    for name in tracked():
        path = Path(name)
        if path.parts[0].startswith("."):
            continue
        entry = folders.setdefault(path.parts[0] if len(path.parts) > 1 else ".",
                                   {"files": 0, "kinds": Counter(), "has": set(), "about": ""})
        entry["files"] += 1
        if path.suffix in {".py", ".rs", ".kt", ".ts", ".tsx", ".js", ".go", ".java", ".rb", ".sh", ".ps1", ".sql"}:
            entry["kinds"][path.suffix[1:]] += 1
        if path.name in manifests:
            entry["has"].add(path.name)
        if path.suffix == ".py" and is_cli(name, clis):
            entry["has"].add(f"CLI {name}")
        if path.name.lower() == "readme.md" and len(path.parts) <= 2 and (ROOT / path).is_file():
            text = read(ROOT / path)
            title = re.search(r"^# +(.+)$", text, re.M)
            entry["about"] = " / ".join([*([title.group(1).strip()] if title else []), *(h["heading"] for h in headings(text)[:5])])
    out = []
    for folder, entry in sorted(folders.items(), key=lambda pair: -pair[1]["files"]):
        facts = [f"{entry['files']} files", ", ".join(k for k, _ in entry["kinds"].most_common(3)),
                 ", ".join(sorted(entry["has"])[:5]), entry["about"]]
        out.append({"folder": folder, "facts": "; ".join(f for f in facts if f)})
    return out[:30]


def doctor_notes(graph: dict) -> str:
    """The repo's own doctor file: written on the first run, rewritten as sessions teach it more."""
    fixes = json.loads(read(FIXES)) if FIXES.is_file() else {}
    noted = [x for x in graph["lessons"] if x["state"] == "mistake"]
    out = ["# This repo, as skillgraph sees it", "",
           f"Written by `sg.py` on {date.today().isoformat()}; rewritten after each session. Do not edit: put a rule in",
           "the owning skill, or record it with `sg.py learn`.", "", "## Layout"]
    out += [f"- `{area['folder']}`: {area['facts']}" for area in graph["map"]]
    out += ["", "## Mistakes not to repeat"]
    out += [f"- {x['text']}" for x in noted[-20:]] or ["- none recorded yet"]
    out += ["", "## Commands that needed a second try"]
    out += [f"- `{key.split(' => ')[0]}` -> `{key.split(' => ')[1]}` ({len(sessions)} sessions)"
            for key, sessions in sorted(fixes.items(), key=lambda kv: -len(kv[1]))[:12]] or ["- none seen yet"]
    text = "\n".join(out) + "\n"
    DOCTOR.write_text(text, encoding="utf-8")
    return text


def is_script(file: Path, folder: Path) -> bool:
    """Something to run. Other languages only where scripts are kept: elsewhere in a skill they are templates and samples."""
    return file.suffix in {".py", ".ps1", ".sh"} or (file.suffix in SCRIPTS and bool({"scripts", "bin"} & set(file.relative_to(folder).parts[:-1])))


def scripts_of(folder: Path, files: list[Path]) -> list[Path]:
    return [f for f in files if is_script(f, folder) and not SKIPPED_DIRS.intersection(f.relative_to(folder).parts)]


def purpose(script: Path) -> str:
    """A script's first line of docstring or comment."""
    found = re.search(r'^\s*(?:"""|\'\'\'|#(?!!)|<#|//|/\*+|--\s|::|REM\s)\s*(.*\w.*)$', read(script)[:600], re.M)
    return found.group(1).strip().strip('"\'*/ ')[:90] if found else ""


def index(skills: dict, before: dict) -> None:
    """Weigh the words of new and changed skills only; the others keep what the last graph worked out."""
    rules = fingerprint(read(HERE / "router.py"))  # other weights or filler words: weigh all again
    for name, skill in skills.items():
        skill["of"] = fingerprint(f"{rules} {name} {json.dumps(fields(name, skill))}")
        old = before.get(name, {})
        skill["bag"] = old["bag"] if old.get("of") == skill["of"] and "bag" in old else weigh(name, skill)


def keep(graph: dict) -> None:
    temp = GRAPH.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, GRAPH)


def build() -> dict:
    try:
        before = json.loads(read(GRAPH)) if GRAPH.is_file() else {}
    except ValueError:
        before = {}
    folders = skill_dirs()
    made_from = manifest.take(inputs(folders), before.get("made_from"))
    curated = curation()
    skills, tasks = {}, []
    for name, folder in folders.items():
        text = read(folder / "SKILL.md")
        rows = curated["tasks"].get(name, [])
        inside = manifest.walk(folder, "SKILL.md")
        scripts = [{"path": rel(p), "purpose": purpose(p)} for p in scripts_of(folder, inside)]
        skills[name] = {"file": rel(folder / "SKILL.md"), "repo": home_of(rel(folder / "SKILL.md")), "description": description(text),
                        "sections": headings(text), "body": text, "scripts": scripts, "tasks": rows,
                        "pages": [{"file": rel(p), "text": f"{p.stem.replace('-', ' ')} {read(p)}"}
                                  for p in sorted((folder / "reference").glob("*.md"))],
                        "notes": [{"file": rel(p), "text": f"{p.stem.replace('-', ' ')} {read(p)[:400]}"}
                                  for p in kinds.memory_files(folder, ROOT, inside)]}
        tasks += [{"task": row, "skill": name} for row in rows]
    docs = []
    for folder in DOC_DIRS:
        for file in sorted(folder.rglob("*.md")):
            if file.stem not in {"INDEX", "README"} and file.parent.name != "skillgraph":
                text = read(file)
                head = " ".join(h["heading"] for h in headings(text))
                docs.append({"file": rel(file), "text": f"{file.stem.replace('-', ' ')} {text[:600]} {head}"})
    index(skills, before.get("skills", {}))
    clis = before.get("clis", {})
    areas = repo_map(clis)
    # A folder is a place to point at too, so a repo with no docs or skills still gets an answer.
    docs += [{"file": f"{a['folder']}/", "text": f"{a['folder']} {a['facts']}"} for a in areas if a["folder"] != "."]
    graph = {"map": areas, "skills": skills, "tasks": tasks, "docs": docs, "lessons": lessons(), "outcomes": outcomes(),
             "edges": edges(skills), "clis": clis, "made_from": made_from}
    keep(graph)
    if not DOCTOR.is_file():
        doctor_notes(graph)
    return graph


def load() -> dict:
    """The graph, made again only when a file it is made from is new, gone or different."""
    try:
        graph = json.loads(read(GRAPH))
    except (OSError, ValueError):
        return build()
    old = graph.get("made_from", {})
    now = manifest.take(inputs(skill_dirs()), old)
    if not manifest.same(old, now):
        return build()
    if any(old["files"][name] != row for name, row in now["files"].items()):  # touched only: do not read them next time
        graph["made_from"] = now
        keep(graph)
    return graph


def idf_rank(query: str, items: list[dict], key: str, need: int = 2) -> list[tuple[float, dict]]:
    """Share of the query's information (idf mass) that each item covers; an item sharing fewer than `need` words scores 0."""
    bags = [set(words(item[key])) for item in items]
    seen = Counter(t for bag in bags for t in bag)
    weight = {t: math.log(1 + len(bags) / (1 + seen[t])) for t in words(query)}
    total = sum(weight.values()) or 1.0
    need = min(need, len(weight))
    scored = [(sum(weight[t] for t in weight if t in bag) / total if len(weight.keys() & bag) >= need else 0.0, item)
              for bag, item in zip(bags, items)]
    return sorted(scored, key=lambda pair: -pair[0])


def compounds(graph: dict, query: str) -> str:
    """Skill names typed apart: "skill graph" means skillgraph."""
    typed = tokens(query)
    joined = {a + b for a, b in zip(typed, typed[1:])}
    return " ".join(name for name in graph["skills"] if name.replace("-", "") in joined)


def told(graph: dict, text: str) -> set[str]:
    """The words that can tell skills apart. The repo's own name is in half its skills, so it says nothing."""
    own = set(words(ROOT.name))
    if any(set(words(name.replace("-", " "))) == own for name in graph["skills"]):
        return set(words(text))
    return set(words(text)) - own


def typed_whole(name: str, asked: set[str], query: str) -> bool:
    """Was the skill's whole name said? One made of little words only ("big") must really be there, or it would fit everything."""
    called = name.rpartition(":")[2].replace("-", " ")
    parts = set(words(called))
    return parts <= asked if parts else bool(tokens(called)) and set(tokens(called)) <= set(tokens(query))


def route(graph: dict, query: str, top: int = 3, router: Router | None = None, near: str = "") -> list[str]:
    """Best first; empty when no skill shares enough words to be worth reading."""
    if not words(query) or not graph["skills"]:
        return []
    query = f"{query} {compounds(graph, query)}"
    router = router or Router(graph)
    lexical = router.lexical(query)
    scores = router.rank(query, near)
    ranked = list(scores)
    asked = told(graph, query)

    owners: dict[str, set[str]] = {}
    for task in graph["tasks"]:
        for term in words(task["task"]):
            owners.setdefault(term, set()).add(task["skill"])

    # A real match shares two words with a curated row, one word only that skill's rows use, or its name.
    def titled(name: str) -> bool:
        # Example requests vouch for a skill; without any, only its whole name does.
        parts = set(words(name.rpartition(":")[2].replace("-", " ")))
        return bool(parts & asked) if graph["skills"][name]["tasks"] else typed_whole(name, asked, query)

    def earned(name: str) -> bool:
        return router.outcome(name, set(words(query))) >= EARNED

    def meant(name: str) -> bool:
        rows = graph["skills"][name]["tasks"]
        best = max((len(asked & set(words(row))) for row in rows), default=0)
        rare = asked & {t for t in owners if len(owners[t]) == 1} & {t for row in rows for t in words(row)}
        described = 0 if rows else len(asked & set(words(graph["skills"][name]["description"])))
        # A near-certain ranking needs less: two words of the description are enough.
        sure = scores[name] >= 0.9 and len(asked & set(words(graph["skills"][name]["description"]))) >= 2
        return best >= 2 or described >= 2 or sure or bool(rare and len(asked) <= 8) or titled(name) or earned(name)

    if not any(meant(s) for s in ranked[:top]):
        return []
    return [s for s in ranked[:top] if scores[s] >= scores[ranked[0]] * 0.15 and lexical[s] > 0
            and (graph["skills"][s]["tasks"] or meant(s))]


def certain(graph: dict, query: str, name: str, router: Router) -> bool:
    """Worth naming unasked: the agent already has the list of skills, so a guess only costs tokens.

    Its whole name was typed, most of a curated row was said, or it worked before for requests like this one: the last
    is how the brief earns the right to say more over time.
    """
    query = f"{query} {compounds(graph, query)}"
    asked, skill = told(graph, query), graph["skills"][name]
    rows = [set(words(row)) for row in skill["tasks"]]
    return (typed_whole(name, asked, query)
            or any(len(asked & row) >= 2 and len(asked & row) >= ROW_SHARE * len(row) for row in rows)
            or (not rows and len(asked & set(words(skill["description"]))) >= 3)
            or router.outcome(name, set(words(query))) >= EARNED)


def named(graph: dict, query: str, near: str = "", router: Router | None = None) -> list[str]:
    """The skills the brief names: the ranked ones that are certain and stand out from the rest.

    A request that several skills fit a little is mostly about none of them. A name of two words or more, typed whole, is meant.
    """
    router = router or Router(graph)
    sure = [name for name in route(graph, query, router=router, near=near) if certain(graph, query, name, router)]
    if not sure:
        return []
    full = f"{query} {compounds(graph, query)}"
    share, asked = router.rank(full, near), told(graph, full)
    return [name for name in sure if share[name] >= SHARE
            or (len(words(name.rpartition(":")[2].replace("-", " "))) > 1 and typed_whole(name, asked, full))]


def past(lesson: dict, repeats: dict) -> str:
    """One line; of a mistake the rule matters most, so it is never what gets cut off."""
    what, _, rule = lesson["text"].partition(" Rule: ")
    count = len(repeats.get(fingerprint(lesson["text"])[:6], [])) + 1
    said = f"{what[:80]} -> {rule[:200]}" if rule else what[:110]
    return f"past  [{lesson['state']}{f' x{count}' if count > 1 else ''}] {said}  {lesson['where']}"


def brief(graph: dict, query: str, near: str = "") -> str:
    out = []
    cache = summaries()
    shown = named(graph, query, near)
    for name in shown:
        skill = graph["skills"][name]
        hits = [s for score, s in idf_rank(query, skill["sections"], "heading")[:2] if score > 0.15]
        where = "; ".join(f"L{s['line']} {s['heading'][:50]}" for s in hits)
        out.append(f"skill {name}  {skill['file']}" + (f"  ({where})" if where else ""))
        # A summary of an older version of the skill would mislead: inject only a current one.
        if cache.get(name, {}).get("of") == fingerprint(skill["body"]):
            out.append(f"      {cache[name]['gist']}")
    routed = bool(out)
    if routed:
        top = graph["skills"][shown[0]]
        asked = set(words(query))
        fits = [s for s in top["scripts"] if asked & set(words(f"{Path(s['path']).stem} {s['purpose']}"))][:3]
        risky = [s for s in fits if MUTATES.search(f"{Path(s['path']).stem} {s['purpose']}")]
        out += [f"script {s['path']}" for s in fits if s not in risky]
        out += [f"ask first, it changes things: {s['path']}" for s in risky]
        out += [f"page  {p['file']}" for score, p in idf_rank(query, top.get("pages", []), "text")[:1] if score >= 0.4]
        out += [f"memory of what was so then, check that it still is: {n['file']}" for score, n in idf_rank(query, top.get("notes", []), "text")[:2] if score >= 0.4]
        out += review_comments.waiting(set(shown)) if review_comments else []
        lit = [(name, why) for name, _, why in activate(shown, graph.get("edges", {})) if name not in shown][:3]
        out += ["also  " + ", ".join(f"{name} ({why})" for name, why in lit)] if lit else []
    out = out or ["skill: no match, search normally"]
    out += [f"doc   {d['file']}" for score, d in idf_rank(query, graph["docs"], "text")[:2] if score >= (0.4 if d["file"].endswith("/") else 0.55)]
    import approvals
    repeats = approvals.repeats()
    out += [past(x, repeats)
            for score, x in sorted(idf_rank(" ".join(told(graph, query)), graph["lessons"], "text", need=3)[:9],
                                   key=lambda hit: -hit[0] - (0.15 if near and home_of(hit[1]["where"]) == near else 0))[:3]
            if score >= (0.25 if x["state"] == "mistake" else 0.35)]
    # With no skill matched, loose word overlap with old lessons is noise; recorded mistakes still show.
    return "\n".join(out if routed else [out[0], *[line for line in out[1:] if line.startswith(("doc", "past  [mistake"))]])


def ask(question: str, attached: Path | None = None) -> str:
    """Opencode for general information and summaries only. No --auto: it can answer, not change files."""
    chosen = SETTINGS["opencode"]
    if not chosen.get("enabled"):
        raise SystemExit(f"opencode is off: set opencode.enabled in {CONFIG.name}")
    program = shutil.which("opencode")
    if not program:
        raise SystemExit("opencode is not on PATH")
    command = [program, "run", question.replace("\n", " ")]
    command += ["--model", chosen["model"]] if chosen.get("model") else []
    command += ["--file", str(attached)] if attached else []
    done = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=600, check=False)
    if done.returncode:
        raise SystemExit(f"opencode failed ({done.returncode}): {done.stderr[-600:]}")
    return re.sub(r"\x1b\[[0-9;]*m", "", done.stdout).strip()


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def summaries() -> dict:
    return json.loads(read(SUMMARIES)) if SUMMARIES.is_file() else {}


def summarize(graph: dict) -> str:
    """Once per changed skill, opencode writes what the brief injects. Only skills listed in config are ever sent."""
    allowed = SETTINGS["opencode"].get("summarize") or []
    cache = summaries()
    stale = [(name, skill) for name, skill in graph["skills"].items()
             if any(fnmatch.fnmatch(name, pattern) for pattern in allowed)
             and cache.get(name, {}).get("of") != fingerprint(skill["body"])]
    written = 0
    for start in range(0, len(stale), 6):
        batch = stale[start:start + 6]
        BATCH.write_text("\n\n".join(f"=== SKILL {name} ===\n{skill['body'][:6000]}" for name, skill in batch), encoding="utf-8")
        reply = ask("For each SKILL in the attached file write what an agent must know before using it: the command or "
                    "first step and the one rule most often broken, under 220 characters. Reply with only a JSON object "
                    "mapping skill name to that text.", BATCH)
        found = re.search(r"\{.*\}", reply, re.S)
        answers = json.loads(found.group(0)) if found else {}
        for name, skill in batch:
            if isinstance(answers.get(name), str):
                cache[name] = {"of": fingerprint(skill["body"]), "gist": " ".join(answers[name].split())[:260]}
                written += 1
        SUMMARIES.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
    BATCH.unlink(missing_ok=True)
    return f"{written} of {len(stale)} stale summaries written"


def remember(kind: str, what: str) -> None:
    """What skillgraph itself added or changed, for the dashboard's history."""
    with HISTORY.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps({"date": date.today().isoformat(), "kind": kind, "what": what}, ensure_ascii=False) + "\n")


def rewrite_mistake(key: str, new: str) -> None:
    """Replace one line of mistakes.md, found by its fingerprint: a row changed meanwhile is refused, not overwritten."""
    file, at = next(((file, i) for file in kept("mistakes.md") for i, line in enumerate(read(file).splitlines())
                     if line.startswith("- ") and fingerprint(line[2:])[:6] == key), (None, 0))
    if file is None:
        raise SystemExit(f"no recorded mistake {key}: it was changed or removed; read again")
    import approvals
    for needed in (file, approvals.REPEATS):  # all of it or nothing
        shared.writable(needed)
    rows = read(file).splitlines()
    old = rows[at][2:]
    rows[at:at + 1] = [f"- {old[:10]} {new}"] if new else []
    temp = file.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    os.replace(temp, file)
    remember("reworded" if new else "forgotten", old)
    approvals.rename(key, fingerprint(rows[at][2:])[:6] if new else "")
    if new and review_comments:
        review_comments.rename(key, fingerprint(rows[at][2:])[:6])


def one_line(text: str) -> str:
    return " ".join(text.split())


def scaffold(name: str, what: str, asked: str, repo: str = "") -> str:
    """A new project tool = a skill folder with a script and a routing row, so the next task finds it."""
    folder = (INNER[repo] / ".claude" / "skills" if repo else SKILL_ROOTS[0]) / name
    if folder.exists():
        raise SystemExit(f"{rel(folder)} exists: add to it instead")
    rows = data_file(repo, "curated.json")
    shared.writable(rows)
    script = folder / "scripts" / f"{name.replace('-', '_')}.py"
    script.parent.mkdir(parents=True)
    script.write_text(f'\"\"\"{what}\"\"\"\nimport argparse\n\nargparse.ArgumentParser(description=__doc__).parse_args()\nraise SystemExit("not written yet")\n',
                      encoding="utf-8", newline="\n")
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {json.dumps(what, ensure_ascii=False)}\n---\n\n# {name}\n\n## Run\n\n`{rel(script)}`\n",
                                     encoding="utf-8", newline="\n")
    curated = {"tasks": {}, "test": []} | shared.load(rows)
    curated["tasks"][name] = [asked]
    rows.parent.mkdir(parents=True, exist_ok=True)
    shared.save(rows, curated)
    remember("skill", name)
    return f"created {rel(script)} and {rel(folder / 'SKILL.md')}"


def record(task: str, skill: str, score: float, key: str = "", result: str = "", day: str = "") -> None:
    """One route outcome; the router reads these back with a two-month half-life."""
    row = {"date": day or date.today().isoformat(), "task": task, "skill": skill, "score": score}
    row |= ({"id": key} if key else {}) | ({"result": result} if result else {})
    with LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps(row, ensure_ascii=False) + "\n")


def command_shape(command: str) -> str:
    """What a command does, not its literals: inline code is keyed by the files and modules it touches."""
    text = command.strip()
    if not text:
        return ""
    if re.search(r"python(\.exe)?\s+(-I\s+)?(-c\b|-\s*<<)", text):
        touched = set(re.findall(r"[\w-]+\.(?:json|txt|md|yaml|db|png|mp4|wav|jsonl)\b", text))
        modules = set(re.findall(r"^\s*(?:import|from)\s+([\w.]+)", text, re.M)) - set(sys.stdlib_module_names)
        keys = sorted(touched | modules)
        return f"inline python on {', '.join(keys[:2])}" if keys else ""
    line = re.sub(r"^((cd|export)\s+[^&;\n]*(&&|;|\n)\s*|[A-Z_]+=\S+\s+)+", "", text)
    line = line.splitlines()[0] if line else ""
    line = re.sub(r"\"[^\"]*\"|'[^']*'", "S", line)
    line = re.sub(r"(?:[A-Za-z]:)?(?:[\w.\-]*[/\\])+([\w.\-]+)", r"\1", line)
    words = [w for w in re.split(r"[|;&>]", line)[0].split()
             if not w.startswith("-") and w not in {"S", "timeout"} and "=" not in w and not w.isdigit()]
    if words[:2] == ["docker", "compose"]:
        return " ".join(["docker compose", *[w for w in words[2:] if not w.endswith((".yaml", ".yml"))][:4]])
    return " ".join(words[:3]) if len(words) > 1 else ""


def shell_history() -> list[tuple[str, str, bool]]:
    """(session, command, failed) for every shell call in this project's local agent transcripts."""
    out = []
    for file in TRANSCRIPTS.glob("*.jsonl"):
        calls, failed = {}, set()
        for line in file.open(encoding="utf-8", errors="replace"):
            if '"tool_use' not in line:
                continue
            content = json.loads(line).get("message", {}).get("content")
            for part in content if isinstance(content, list) else []:
                if part.get("type") == "tool_use" and part.get("name") in {"Bash", "PowerShell"}:
                    calls[part["id"]] = part.get("input", {}).get("command", "")
                elif part.get("type") == "tool_result" and part.get("is_error"):
                    failed.add(part.get("tool_use_id"))
        out += [(file.stem, command, key in failed) for key, command in calls.items()]
    return out


def repeated_commands(history: list) -> list[tuple[int, int, str]]:
    count, sessions = Counter(), {}
    for session, command, _ in history:
        shape = command_shape(command)
        if len(shape) > 8 and not TRIVIAL.match(shape):
            count[shape] += 1
            sessions.setdefault(shape, set()).add(session)
    return [(n, len(sessions[s]), s) for s, n in count.most_common() if n >= 8 and len(sessions[s]) >= 3][:15]


def failing_commands(history: list) -> list[tuple[int, int, str]]:
    """Commands that keep failing: give the tool better defaults or a clearer error."""
    runs, fails = Counter(), Counter()
    for _, command, failed in history:
        shape = command_shape(command)
        if len(shape) > 8:
            runs[shape] += 1
            fails[shape] += failed
    worst = [(f, runs[s], s) for s, f in fails.most_common() if f >= 5 and f / runs[s] >= 0.2]
    return worst[:8]


def script_families(history: list) -> list[str]:
    """Folders of loose scripts that get run a lot: they want one CLI, or to join the CLI beside them."""
    listed = tracked(*(f"*{end}" for end in sorted(SCRIPTS)))
    ran = Counter()
    for _, command, _ in history:
        ran.update(set(re.findall(rf"([\w-]+\.(?:{'|'.join(end[1:] for end in sorted(SCRIPTS, reverse=True))}))\b", command)))
    folders: dict[str, dict] = {}
    for name in listed:
        path = ROOT / name
        if not path.is_file() or any(part in {"tests", "test"} for part in path.parts):
            continue
        source = read(path)
        entry = folders.setdefault(Path(name).parent.as_posix(), {"cli": [], "loose": []})
        if "add_subparsers(" in source:
            entry["cli"].append(path.name)
        elif path.suffix != ".py" or "__main__" in source:
            entry["loose"].append(path.name)
    out = []
    for folder, entry in folders.items():
        used = sorted((n for n in entry["loose"] if ran[n] >= 3), key=lambda n: -ran[n])
        if len(used) < 4:
            continue
        advice = f"fold into {entry['cli'][0]}" if entry["cli"] else "no CLI seen here (only Python's argparse is recognised): look, then propose one"
        names = ", ".join(f"{n} ({ran[n]}x)" for n in used[:5])
        out.append((sum(ran[n] for n in used), f"- {folder}: {len(used)} scripts run by hand, {advice}. {names}"))
    return [line for _, line in sorted(out, reverse=True)[:8]]


def progress(history: list) -> str:
    """One row a day in study.jsonl, so later runs show whether the tools are helping."""
    total = len(history) or 1
    inline = sum(command_shape(c).startswith("inline python") for _, c, _ in history)
    row = {"date": date.today().isoformat(), "commands": len(history),
           "inline_percent": round(100 * inline / total, 1), "failed_percent": round(100 * sum(f for *_, f in history) / total, 1)}
    past = [json.loads(line) for line in read(STUDY).splitlines()] if STUDY.is_file() else []
    past = [p for p in past if p["date"] != row["date"]]
    STUDY.write_text("".join(json.dumps(p) + "\n" for p in [*past, row]), encoding="utf-8")
    before = f" (was {past[0]['inline_percent']}% / {past[0]['failed_percent']}% on {past[0]['date']})" if past else ""
    return f"{row['commands']} shell calls: {row['inline_percent']}% inline one-off code, {row['failed_percent']}% failed{before}"


TRIVIAL = re.compile(r"^(ls|cd|cat|echo|head|tail|wc|grep|sed|pwd|sleep|find|cp|mv|mkdir|rm|git|for|Get-\w+|Start-\w+)\b")
# English and Hinglish, as people type while annoyed.
PUSHBACK = re.compile(r"^(?:hey,? )?(no\b|nope\b|nahi+n?\b|galat\b|mat karo\b|not (that|this)|wrong\b|stop\b|why\b|dont\b|don't\b)|\b(i (said|told)|you (didnt|didn't|forgot|missed)|we (dont|don't|do not) need|"
                      r"i meant|that'?s (wrong|not)|u (didnt|forgot|missed)|galat hai|phir se|aisa nahi|"
                      r"(?<!try )again\b|cant see|can't see|not working|that is why|thats why)", re.I)
INJECTED = re.compile(r"<(system-reminder|task-notification|agent-message|(?:local-)?command-\w+)\b.*?</\1[^>]*>", re.S)


def briefed(row: dict) -> tuple[list[str], int]:
    """The skills a brief put into the context, and its size, from one transcript row."""
    held = row.get("attachment") or {}
    if held.get("type") not in {"hook_success", "hook_additional_context"}:
        return [], 0
    text = held.get("content") or held.get("stdout") or ""
    text = "\n".join(map(str, text)) if isinstance(text, list) else str(text)
    return (re.findall(r"^skill ([\w:-]+)", text, re.M), len(text)) if text.startswith("skillgraph (") else ([], 0)


IN_SKILL = re.compile(r"skills[/\\]+([\w-]+)[/\\]")
READS = re.compile(r"\b(?:cat|head|tail|less|sed -n|Get-Content|gc|type)\b[^|;&\n]*?skills[/\\]+([\w-]+)[/\\]+SKILL\.md", re.I)


def opened_by(part: dict) -> tuple[list[str], set[str]]:
    """(skills this tool call opened to read, every skill whose folder it touched). A shell can open one as well."""
    given = part.get("input", {})
    places = " ".join(str(given.get(key, "")) for key in ("file_path", "path", "command"))
    found = [str(given.get("skill", "")).split(":")[-1]] if part.get("name") == "Skill" else []
    if part.get("name") == "Read":
        found += re.findall(r"skills[/\\]+([\w-]+)[/\\]+SKILL\.md", str(given.get("file_path", "")))
    found += READS.findall(str(given.get("command", "")))
    found = [name for name in found if name]
    return found, {*found, *IN_SKILL.findall(places)}


def turns(file: Path) -> list[dict]:
    """One entry per turn: what the user said, which skills the brief named, what the agent did about it.

    "asked" and "opened" map a skill to the very message it was named or opened after: people also type while the agent works.
    """
    out: list[dict] = []
    now = ""   # the message a brief would be about; none after a notice from the program
    last = ""  # the latest thing the user said
    calls: dict[str, dict] = {}
    for line in file.open(encoding="utf-8", errors="replace"):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # the last line of a session still being written
        if out:
            for name in briefed(row)[0]:
                if name not in out[-1]["named"]:
                    out[-1]["named"].append(name)
                if now:
                    out[-1]["asked"].setdefault(name, now)
        queued = row.get("attachment") or {}
        if out and queued.get("type") == "queued_command":
            now = ""
            if (queued.get("origin") or {}).get("kind") == "human":
                # Kept inside the running turn: a new turn would renumber the ones rewards are keyed by.
                now = last = " ".join(str(queued.get("prompt", "")).split())[:400]
                out[-1].setdefault("added", []).append(now)
            continue
        content = row.get("message", {}).get("content")
        if row.get("isMeta") or row.get("isSidechain") or content is None:
            continue
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
        said = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
        typed = row.get("type") == "user" and bool(said)
        said = " ".join(INJECTED.sub(" ", said).split())
        if typed:
            now = ""
        if typed and said and not said.startswith(("Base directory", "[", "This session is being")):
            now = last = said[:400]
            out.append({"said": now, "skills": [], "named": [], "asked": {}, "opened": {}, "touched": set(), "calls": [],
                        "at": row.get("timestamp", "")})
        for part in parts:
            if not out:
                break
            if part.get("type") == "tool_use":
                given = part.get("input", {})
                opened, touched = opened_by(part)
                out[-1]["skills"] += opened
                for name in opened:
                    out[-1]["opened"].setdefault(name, last)
                out[-1]["touched"] |= touched
                if part.get("name") in {"Bash", "PowerShell"}:
                    calls[part["id"]] = {"command": given.get("command", ""), "failed": False}
                    out[-1]["calls"].append(calls[part["id"]])
            elif part.get("type") == "tool_result" and part.get("is_error") and part.get("tool_use_id") in calls:
                calls[part["tool_use_id"]]["failed"] = True
    return out


def corrections(history: list[dict]) -> list[tuple[int, str]]:
    """(turn, what the user said) wherever they pushed back, mid-turn messages included."""
    return [(n, said) for n, turn in enumerate(history)
            for said in [*([turn["said"]] if n else []), *turn.get("added", [])] if PUSHBACK.search(said)]


def command_fixes(history: list[dict]) -> list[tuple[str, str]]:
    """A command that failed, then the same program worked within three calls: (wrong, right)."""
    calls = [c for turn in history for c in turn["calls"]]
    out = []
    for i, call in enumerate(calls):
        shape = command_shape(call["command"])
        if not call["failed"] or len(shape) <= 8 or shape.startswith("inline python"):
            continue
        for later in calls[i + 1:i + 4]:
            other = command_shape(later["command"])
            if not later["failed"] and other != shape and other.split()[:1] == shape.split()[:1]:
                out.append((shape, other))
                break
    return out


def results(history: list[dict], known: Iterable[str], ended: bool) -> list[tuple[int, str, str, str]]:
    """(turn, skill, "hit" | "miss" | "found", the message it was for), from what the briefs of this session really named.

    A named skill is a hit when it is used within WAIT more requests, else a miss; one still waiting is left out until
    then, or until the session ended. One already in use before it was named says nothing, and neither does a message that
    no skill was named or opened for: a search for something new is not a mistake. A skill the agent opened
    without being told proves more than a hit: the brief must not feed itself.
    """
    known, out = set(known), []
    used: set[str] = set()   # in this session so far
    told: set[str] = set()
    for number, turn in enumerate(history):
        told |= {name.split(":")[-1] for name in turn["named"]}
        for name, said in turn["asked"].items():
            short = name.split(":")[-1]
            if name not in known or short in used:
                continue
            if any(short in later["touched"] for later in history[number:number + WAIT + 1]):
                out.append((number, name, "hit", said))
            elif ended or len(history) > number + WAIT:
                out.append((number, name, "miss", said))
        out += [(number, name, "found", said) for name, said in turn["opened"].items()
                if name in known and name not in told | used and len(words(said)) >= 2]
        used |= turn["touched"]
    return out


def rewarding() -> bool:
    return bool(SETTINGS["rewards"].get("enabled", True))


def keep_results(graph: dict, file: Path, history: list[dict], ended: bool,
                 new: list[tuple[str, str]] | None = None) -> list[tuple[int, str, str, str]]:
    """Write down this session's results that are not in the log yet, and add those to `new`. Returns all of them."""
    if not rewarding():
        return []
    logged = {json.loads(line).get("id") for line in read(LOG).splitlines()} if LOG.is_file() else set()
    found = results(history, graph["skills"], ended)
    for number, skill, result, said in found:
        key = f"{file.stem}:{number}:{skill}"
        if key not in logged:
            record(said[:200], skill, RESULTS[result], key, result, history[number]["at"][:10])
            if new is not None:
                new.append((skill, result))
    return found


def scored(new: list[tuple[str, str]]) -> str:
    """One line for the user about the results just written down; "" when there are none."""
    means = {"hit": "named and used", "miss": "named, not used", "found": "used without being named"}
    return "skillgraph: " + "; ".join(f"{skill} {RESULTS[result]:+g} ({means[result]})" for skill, result in new) if new else ""


def forget_guesses(files: list[Path]) -> None:
    """Drop the results of sessions which are about to be read again: they are written anew from the transcript.

    Older versions took points from skills no brief had named, or credited a brief to another message of the same turn.
    """
    if not rewarding() or not LOG.is_file():
        return
    again = {file.stem for file in files}
    kept = [line for line in read(LOG).splitlines()
            if json.loads(line).get("id", "").split(":")[0] not in again]
    LOG.write_text("".join(line + "\n" for line in kept), encoding="utf-8", newline="\n")


def tally() -> str:
    """How often the brief was right, over the results still in the log."""
    rows = [json.loads(line) for line in read(LOG).splitlines()] if LOG.is_file() else []
    count = Counter(row.get("result") for row in rows)
    named_ones = count["hit"] + count["miss"]
    if not named_ones + count["found"]:
        return "no briefs settled yet"
    missed = Counter(row["skill"] for row in rows if row.get("result") == "miss").most_common(5)
    share = f" ({100 * count['hit'] // named_ones}%)" if named_ones else ""
    return (f"skills named {named_ones}: hits {count['hit']}{share}, misses {count['miss']}; opened without being named {count['found']}"
            + (". Most missed: " + ", ".join(f"{name} {n}" for name, n in missed) if missed else ""))


def review(graph: dict, files: list[Path], ended: bool = True) -> str:
    """Find the wrong turns. Results and twice-seen command fixes apply themselves; the rest is for the agent."""
    fixes = json.loads(read(FIXES)) if FIXES.is_file() else {}
    pushed, detours = [], []
    for file in files:
        history = turns(file)
        for number, skill, result, said in keep_results(graph, file, history, ended or time.time() - file.stat().st_mtime > IDLE):
            if result == "miss":
                instead = ", ".join(dict.fromkeys(history[number]["skills"])) or "none"
                detours.append(f"- named {skill}, opened {instead}: {said[:80]}")
        for number, said in corrections(history):
            before = history[number - 1]["said"] if number else history[number]["said"]
            pushed.append(f"- \"{said[:120]}\" (after: \"{before[:60]}\")")
        for wrong, right in command_fixes(history):
            entry = fixes.setdefault(f"{wrong} => {right}", [])
            if file.stem not in entry:
                entry.append(file.stem)
    FIXES.write_text(json.dumps(fixes, indent=1), encoding="utf-8")
    proven = [key for key, sessions in fixes.items() if len(sessions) >= 2]
    out = ["## User pushed back (record with `learn`, or fix the skill that misled)", *pushed[-12:],
           "", "## Hits and misses of the brief (recorded)", tally(), *detours[-8:],
           "", "## Command fixes seen in two or more sessions (now shown by the brief)"]
    out += [f"- failed `{k.split(' => ')[0]}`, worked `{k.split(' => ')[1]}`" for k in proven[-10:]]
    return "\n".join(out)


def recurring_problems(graph: dict) -> list[list[dict]]:
    """Greedy clusters of similar problem rows and lessons (idf cosine)."""
    items = [x for x in graph["lessons"] if x["state"] != "lesson"]
    bags = [set(words(f"{x['text']} {x['cause']}")) for x in items]
    seen = Counter(t for bag in bags for t in bag)
    idf = {t: math.log(len(bags) / n) for t, n in seen.items()}
    norm = [math.sqrt(sum(idf[t] ** 2 for t in bag)) or 1.0 for bag in bags]
    free, clusters = set(range(len(items))), []

    def near(i: int, j: int) -> float:
        return sum(idf[t] ** 2 for t in bags[i] & bags[j]) / (norm[i] * norm[j])

    for i in range(len(items)):
        if i in free:
            group = [j for j in sorted(free) if j == i or near(i, j) >= 0.22]
            if len(group) >= 2:
                free -= set(group)
                clusters.append([items[j] for j in group])
    return sorted(clusters, key=len, reverse=True)[:8]


def tools(graph: dict) -> str:
    history = shell_history()
    out = [progress(history), "", "## Script folders that want a CLI"]
    out += script_families(history)
    out += ["", "## Commands that keep failing (improve the tool)"]
    out += [f"- failed {f} of {n}: `{shape}`" for f, n, shape in failing_commands(history)]
    out += ["", "## Commands typed again and again (make each one a command or a script)"]
    out += [f"- {n}x in {s} sessions: `{shape}`" for n, s, shape in repeated_commands(history)]
    out += ["", "## Problems that keep coming back (candidate code check)"]
    for group in recurring_problems(graph):
        coded = sorted({m for x in group for m in re.findall(r"[\w-]+\.py\b|\bmk [a-z]+", x["fix"])})
        out.append(f"- {len(group)} rows, {'checked by ' + ', '.join(coded[:4]) if coded else 'NO CHECK NAMED'}:")
        out += [f"  - {x['text'][:100]}  ({x['where']})" for x in group[:3]]
    open_rows = [x for x in graph["lessons"] if x["state"].startswith(("open", "trying"))]
    out += ["", f"## Unfinished problem rows: {len(open_rows)}"]
    out += [f"- [{x['state']}] {x['text'][:90]}  ({x['where']})" for x in open_rows[:10]]
    return "\n".join(out)


def unloadable(text: str) -> str:
    """Why a runtime would drop this skill without saying so."""
    front = FRONT.match(text)
    if not front:
        return "no front matter"
    bare = re.search(r"^description:[ \t]*([^\"'>|\s].*)$", front.group(1), re.M)
    return "invalid YAML, strict loaders drop it: quote the description, it holds ': '" if bare and ": " in bare.group(1) else ""


def findings(graph: dict) -> list[dict]:
    out, unrouted = [], []
    curated = curation()["tasks"]
    for name, skill in graph["skills"].items():
        page = ROOT / skill["file"] if not skill["file"].startswith("~") else Path(skill["file"]).expanduser()
        if not skill["tasks"]:
            unrouted.append(name)
        if not page.is_relative_to(ROOT):
            continue
        if why := unloadable(skill["body"]):
            out.append(f"may not load ({why}): {skill['file']}")
        elif not skill["description"]:
            out.append(f"no description (cannot be picked): {skill['file']}")
        for script in skill["scripts"]:
            if script["path"].endswith(".py") and (ROOT / script["path"]).is_file():
                try:
                    compile(read(ROOT / script["path"]), script["path"], "exec")
                except (SyntaxError, ValueError) as error:
                    out.append(f"script does not parse (line {getattr(error, 'lineno', '?')}): {script['path']}")
        if target := pointer_target(page):
            out.append(f"broken pointer to {target}: {skill['file']}")
        for number, line in enumerate(skill["body"].splitlines(), 1):
            if re.search(r"\bif\b.*\bexists\b", line, re.I):
                continue  # the skill itself says the file may be absent
            for path in re.findall(r"`((?:tools|scripts|deploy|reference|\.claude|\.agents)/[\w./-]+\.(?:py|ps1|sh|md|json))\b", line):
                if not any((top / path).exists() for top in (ROOT, page.parent, *([INNER[skill["repo"]]] if skill["repo"] else []))):
                    out.append(f"dead path {path}: {skill['file']}:{number}")
    for rule in rules():
        try:
            re.compile(rule["when"])
        except (KeyError, re.error):
            out.append(f"rule never fires (bad or missing 'when'): {rule.get('id', '?')} in {RULES.name}")
    out += [f"curated row for unknown skill: {name}" for name in curated if name not in graph["skills"]]
    router = Router(graph)
    for task in graph["tasks"]:
        first = route(graph, task["task"], 1, router)
        if first[:1] != [task["skill"]]:
            out.append(f"ambiguous: '{task['task']}' is {task['skill']}, router says {first[:1] or 'none'}")
    own = {n: s for n, s in graph["skills"].items() if not s["file"].startswith(("~", "/")) and s["file"][1:2] != ":"}
    out += checks.interpreter_drift(own)
    out += checks.contradictions(own)
    out += checks.unstated_rules(graph["lessons"], own)
    out += checks.similar_pairs(own)
    pages = [p for s in own.values() for p in (ROOT / s["file"]).parent.rglob("*.md") if not {".venv", "node_modules"} & set(p.parts)]
    out += kinds.findings(misplaced(own))
    out += checks.orphan_scripts({n: s for n, s in own.items() if n not in BASE}, [read(p) for p in [*pages, *(p for folder in DOC_DIRS for p in folder.rglob("*.md"))]])
    if unrouted:
        # One line, not one per skill: on a repo with no rows yet that buried every real finding.
        more = f" and {len(unrouted) - 8} more" if len(unrouted) > 8 else ""
        out.append(f"no routing rows in curated.json ({len(unrouted)}): {', '.join(unrouted[:8])}{more}")
    import coach
    out += coach.findings(graph)
    out += [f"merge conflict in {rel(file)}: run sg.py resolve" for file in torn()]
    verdicts = shared.load(DECISIONS)
    keys = [fingerprint(finding)[:6] for finding in out]
    return [{"id": key, "text": finding, "verdict": verdicts.get(key, "")} for key, finding in zip(keys, out, strict=True)]


def misplaced(skills: dict) -> list[dict]:
    """Parts of this repo's skills and memories that nobody judged to be in the right place. The user's own notes under ~ are left alone."""
    skills = {name: s for name, s in skills.items() if name not in BASE}  # not this repo's text to sort
    files = [Path(s["file"]) for s in skills.values()]
    files += [Path(rel(p)) for s in skills.values() for p in kinds.memory_files((ROOT / s["file"]).parent, ROOT)]
    files += [Path(rel(p)) for top in (ROOT, *INNER.values()) for home in (".claude/memory", ".agents/memory")
              for p in sorted((top / home).rglob("*.md"))]
    files += [Path(name) for name in (tracked() if kinds.PLACES else []) if kinds.declared(name) and (ROOT / name).is_file()]
    shown = dict.fromkeys(f.as_posix() for f in files)
    return kinds.candidates([(f, read(ROOT / f)) for f in shown], shared.load(KINDS))


def unread_skills() -> list[str]:
    """Skill pages in places nobody told us of, by folder. Only named: many are copies made for another agent."""
    known = {(folder / "SKILL.md").resolve() for folder in skill_dirs().values()}
    roots = [base.resolve() for base in [*SKILL_ROOTS, *(top / p for top in INNER.values() for p in SETTINGS["skill_roots"])]]
    pages = [p for p in ((ROOT / name) for name in tracked("SKILL.md", "*/SKILL.md")) if p.is_file() and p.resolve() not in known
             and not any(p.resolve().is_relative_to(base) for base in roots)]
    return [f"{folder} ({count})" for folder, count in Counter(rel(p.parent.parent) for p in pages).most_common()]


def team_files() -> list[Path]:
    """What everybody on the repo shares through git and skillgraph itself writes."""
    return [CONFIG, RULES, DECISIONS, KINDS, DATA / "repeats.json", *kept("curated.json"), *kept("mistakes.md")]


def torn() -> list[Path]:
    return [file for file in team_files() if shared.conflicted(file)]


def unknown_place(where: str) -> str:
    """Why `where` is neither a repo nor a skill, or "" when it is one."""
    if where in {"main", *INNER, *skill_dirs()}:
        return ""
    close = difflib.get_close_matches(where, ["main", *INNER, *skill_dirs()], 1)
    return f'No repo or skill called "{where}".' + (f" Did you mean {close[0]}?" if close else "") \
        + f" Repos: {', '.join(['main', *INNER])}."


def concerns(graph: dict, text: str, where: str) -> bool:
    """Is this finding about that repo ("main" = the main folder) or that skill?"""
    def names(skill: str) -> bool:
        return bool(re.search(rf"(?<![\w-]){re.escape(skill)}(?![\w-])", text))
    if where not in {"main", *INNER}:
        return names(where)
    held = {repo for repo in INNER if f"{repo}/" in text} | {s["repo"] for n, s in graph["skills"].items() if s["repo"] and names(n)}
    return where in held if where != "main" else not held


def doctor(graph: dict, where: str = "") -> str:
    return "\n".join(f"{f['id']} {f['text']}" + (f"  [{f['verdict']}]" if f["verdict"] else "")
                     for f in findings(graph) if f["verdict"] != "rejected" and (not where or concerns(graph, f["text"], where))
                     ) or "no findings"


def evaluate(graph: dict) -> str:
    """Prompts in curated.json 'test' are never used as routing rows."""
    tests = curation()["test"]
    router = Router(graph)
    out = [f"in real use  {tally()}", f"{len(tests)} held-out prompts"]
    ranked = [(list(router.rank(p))[:3], want) for p, want in tests if want]
    out.append(f"{'ranking':11} hit@1 {sum(r[:1] == [w] for r, w in ranked)}/{len(ranked)}  "
               f"hit@3 {sum(w in r for r, w in ranked)}/{len(ranked)}")
    none = [p for p, want in tests if not want]
    routed = [(route(graph, p, router=router), w) for p, w in tests if w]
    out.append(f"{'route':11} hit@1 {sum(r[:1] == [w] for r, w in routed)}/{len(routed)}  "
               f"hit@3 {sum(w in r for r, w in routed)}/{len(routed)}")
    out.append(f"{'brief names':11} the right one {sum(w in named(graph, p, router=router) for p, w in tests if w)}/{len(ranked)}  (only when certain)")
    out.append(f"'no match' prompts kept silent: route {sum(not route(graph, p, router=router) for p in none)}/{len(none)}, "
               f"brief {sum(not named(graph, p, router=router) for p in none)}/{len(none)}")
    out += [f"miss: '{p}' want {w} got {got}" for (got, w), p in zip(routed, [p for p, w in tests if w], strict=True) if w not in got]
    return "\n".join(out)


def rules() -> list[dict]:
    """rules.json: {"rules": [{"id", "when": regex, "say", "tools": [...], "block": bool}]}."""
    return shared.load(RULES).get("rules", [])


def guard(event: dict) -> tuple[list[str], bool]:
    """Rules that fire for this tool call, each told once per session; True when one of them blocks."""
    given = "\n".join(str(value) for value in event.get("tool_input", {}).values())
    session = str(event.get("session_id", ""))
    seen = json.loads(read(SEEN)) if SEEN.is_file() else {}
    told = set(seen.get(session, []))
    said, blocked = [], False
    for rule in rules():
        try:
            fires = (event.get("tool_name") in rule.get("tools", [event.get("tool_name")])
                     and re.search(rule["when"], given, re.I))
        except (KeyError, re.error):
            continue  # doctor names broken rules; a tool call must not fail on one
        # A blocking rule holds every time.
        if fires and (rule.get("block") or rule["id"] not in told):
            by = f" (approved by {rule['approved_by']})" if rule.get("block") and rule.get("approved_by") else ""
            said.append(f"rule {rule['id']}: {rule['say']}{by}")
            blocked = blocked or bool(rule.get("block"))
            told.add(rule["id"])
    if said:
        SEEN.write_text(json.dumps(dict(list((seen | {session: sorted(told)}).items())[-20:])), encoding="utf-8")
    return said, blocked


def fresh(lines: list[str], session: str) -> list[str]:
    """What this session was not told yet: half of all suggestions were repeats of one already in its context."""
    if not session:
        return lines
    seen = json.loads(read(SEEN)) if SEEN.is_file() else {}
    told = set(seen.get(session, []))
    out, kept, named = [], False, False
    for line in lines:
        kind = line.split()[0] if line.strip() else ""
        if not line.startswith(" "):  # an indented line belongs to the one above
            key = f"skill:{line.split()[1]}" if kind == "skill" else fingerprint(line)[:8]
            # Scripts and linked skills are about the skill named above them.
            kept = key not in told and (named or kind not in {"script", "also"})
            named = named or (kept and kind == "skill")
            told.add(key)
        if kept:
            out.append(line)
    SEEN.write_text(json.dumps(dict(list((seen | {session: sorted(told)}).items())[-20:])), encoding="utf-8")
    return out


def forget_told(session: str) -> None:
    """After a compaction the earlier briefs and rules are gone from the context, so they may be told again."""
    seen = json.loads(read(SEEN)) if SEEN.is_file() else {}
    if seen.pop(session, None) is not None:
        SEEN.write_text(json.dumps(seen), encoding="utf-8")


def save_rules(kept: list[dict]) -> None:
    shared.save(RULES, {"rules": kept})


def add_rule(when: str, say: str, tools: list[str], waits: str = "") -> str:
    """A rule that reminds. With `waits` (what refusing would have cost) it also asks the user to let it refuse."""
    kept = rules()
    name = "-".join(tokens(say)[:5]) or "rule"
    # The same check proposed again replaces itself; an approved one is left as it is.
    if waits and (same := next((r for r in kept if r.get("when") == when), None)):
        if not same.get("block"):
            same["waits"] = waits
            save_rules(kept)
        return same["id"]
    name += f"-{len(kept) + 1}" if any(r.get("id") == name for r in kept) else ""
    # Shell tools by default: a Write that only mentions the phrase must not be refused.
    kept.append({"id": name, "when": when, "say": say, "tools": tools, "by": shared.me(ROOT)} | ({"waits": waits} if waits else {}))
    save_rules(kept)
    remember("rule", f"{name}: {say}")
    return name


def add_hooks(target: Path, events: list[tuple[str, str]], skill: str = "skillgraph", script: str = "sg.py") -> None:
    """Register `<script> <verb>` on Claude Code events, once each.

    settings.json is committed, so the command names no Python of this machine; one that an earlier version wrote is replaced.
    """
    named = f"{skill}/scripts/{script}"
    run = f'sh "$CLAUDE_PROJECT_DIR/.claude/skills/skillgraph/run.sh" {named}'
    settings_file = target / ".claude" / "settings.json"
    loaded = json.loads(read(settings_file)) if settings_file.is_file() else {}
    before = json.dumps(loaded)
    for event, verb in events:
        groups = loaded.setdefault("hooks", {}).setdefault(event, [])
        ours = [hook for group in groups for hook in group.get("hooks", []) if named in hook.get("command", "").replace("\\", "/")]
        if not ours:
            ours = [{"type": "command", "command": "", "timeout": 30}]
            groups.append({"hooks": ours})
        for hook in ours:
            hook["command"] = f"{run} {verb}"
            if event == "PreToolUse":
                hook["onFailure"] = "continue"  # on Windows without Git Bash a hook that cannot start would refuse every call
    if json.dumps(loaded) != before:
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(json.dumps(loaded, indent=2) + "\n", encoding="utf-8", newline="\n")


COMMANDS = ("help", "init", "scan", "dashboard", "dashboard-stop", "learn", "usage", "doctor", "architect", "tools",
            "approve", "reject", "me")
ENGINE = ["skills/skillgraph/SKILL.md",
          *(f"commands/skillgraph/{name}.md" for name in COMMANDS),
          "skills/skillgraph/.gitignore", "skills/skillgraph/.gitattributes", "skills/skillgraph/run.sh",
          "skills/skillgraph/scripts/sg.py", "skills/skillgraph/scripts/shared.py", "skills/skillgraph/scripts/kinds.py", "skills/skillgraph/scripts/manifest.py",
          "skills/skillgraph/scripts/router.py", "skills/skillgraph/scripts/graph.py",
          "skills/skillgraph/scripts/checks.py", "skills/skillgraph/scripts/approvals.py", "skills/skillgraph/scripts/person.py",
          "skills/skillgraph/scripts/launch.py", "skills/skillgraph/scripts/repos.py", "skills/skillgraph/scripts/scan.py", "skills/skillgraph/scripts/state.py", "skills/skillgraph/scripts/stop.py", "skills/skillgraph/scripts/coach.py", "skills/skillgraph/scripts/usage.py",
          "skills/skill-architect/SKILL.md",
          "skills/skill-architect/scripts/architect_skills.py", "skills/skill-doctor/SKILL.md",
          "skills/skill-doctor/.gitignore", "skills/review-comments/SKILL.md", "skills/review-comments/.gitignore",
          "skills/review-comments/scripts/review_comments.py", "skills/tool-smith/SKILL.md", "skills/hook-plugin/SKILL.md"]
PLUGIN = ".opencode/plugins/skillgraph/index.ts"
OPENCODE = [PLUGIN, ".opencode/commands/skillgraph.md", *(f".opencode/commands/skillgraph/{name}.md" for name in COMMANDS)]


def convert(target: Path) -> None:
    """config.yaml of an earlier version becomes config.json, so that the engine needs no package at all."""
    old = target / ".claude" / "skills" / "skillgraph" / "config.yaml"
    new = old.with_suffix(".json")
    if not old.is_file() or new.is_file():
        return
    try:
        import yaml
    except ImportError:
        print("config.yaml is no longer read: write the same settings to config.json, or run install.sh, which converts it")
        return
    new.write_text(json.dumps(yaml.safe_load(read(old)) or {}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print("settings copied from config.yaml to config.json; config.yaml is no longer read, delete it when its comments are saved")


def install(target: Path) -> str:
    """Put the engine into another repo. Project data (config, rows, rules, mistakes, log) is never copied."""
    if not target.is_dir():
        raise SystemExit(f"not a folder: {target}")
    source = DATA.parents[1]
    kept: set[str] = set()
    for name, origin, copy in [*((n, source / n, target / ".claude" / n) for n in ENGINE),
                               *((n, ROOT / n, target / n) for n in OPENCODE)]:
        skill = Path(name).parts[1] if name not in OPENCODE else ""
        page = target / ".claude" / "skills" / skill / "SKILL.md"
        # A repo's own skill of the same name (or a stub leading to one) is never overwritten.
        if skill and skill != "skillgraph" and ((target / ".agents" / "skills" / skill / "SKILL.md").is_file()
                                                or (page.is_file() and pointer_target(page))):
            kept.add(skill)
            continue
        if origin.is_file() and origin.resolve() != copy.resolve():
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(origin.read_bytes())
    convert(target)
    if kept:
        print(f"kept this repo's own: {', '.join(sorted(kept))}")
    events = [("UserPromptSubmit", "hook"), ("SessionStart", "hint"), ("Stop", "stop"), ("SessionEnd", "review --hook"),
              ("SubagentStart", "agent")]
    # The guard starts Python on every tool call, so it is added only where there are rules to check.
    if (target / ".claude" / "skills" / "skillgraph" / "rules.json").is_file():
        events.append(("PreToolUse", "guard"))
    add_hooks(target, events)
    if "review-comments" not in kept:
        add_hooks(target, [("SessionStart", "hook")], "review-comments", "review_comments.py")
    print(f"installed into {target}\n", flush=True)
    engine = str(target / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py")
    # A new repo is only read after its user has seen the settings; one in use goes on as before.
    used = (target / ".claude" / "skills" / "skillgraph" / "scan.json").is_file()
    for command in ["init", *(["scan"] if used else [])]:
        subprocess.run([sys.executable, engine, command], check=False)
    return ""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("brief").add_argument("words", nargs="+")
    reward = sub.add_parser("reward")
    reward.add_argument("task")
    reward.add_argument("skill")
    reward.add_argument("score", type=int, choices=[-1, 1])
    sub.add_parser("tools").add_argument("--write", action="store_true", help=f"save to {IDEAS.name}")
    sub.add_parser("summarize")
    settle = sub.add_parser("resolve", help="finish a git merge conflict in skillgraph's own files")
    settle.add_argument("--take", choices=["top", "bottom"], default="", help="which side holds where the two contradict")
    back = sub.add_parser("review")
    back.add_argument("--all", action="store_true", help="every session, not only the newest")
    back.add_argument("--hook", action="store_true", help="SessionEnd: take the transcript from stdin, write REVIEW.md")
    look = sub.add_parser("coach")
    look.add_argument("transcript", nargs="?", type=Path, help="default: the newest session of this repo")
    look.add_argument("--after", type=int, help="messages of it that were read before")
    job = sub.add_parser("ask")
    job.add_argument("question")
    job.add_argument("--file", type=Path)
    learn = sub.add_parser("learn")
    learn.add_argument("what", help="what went wrong")
    learn.add_argument("rule", help="what to do next time")
    learn.add_argument("--skill", help="the skill that should have been used: also rewards that route")
    learn.add_argument("--when", help="regex on a tool call's input: also makes this a rule the guard checks")
    learn.add_argument("--tools", nargs="+", default=["Bash", "PowerShell"], help="with --when: which tools it checks")
    learn.add_argument("--block", action="store_true", help="with --when: ask the user to let it refuse the call")
    twice = sub.add_parser("again", help="a recorded mistake happened again")
    twice.add_argument("mistake", help="its id")
    twice.add_argument("--when", help="regex on a tool call's input that shows it: proposes a rule that refuses the call")
    twice.add_argument("--tools", nargs="+", default=["Bash", "PowerShell"], help="with --when: which tools it checks")
    about = sub.add_parser("user", help="what the user means by their words, or mixed up; kept on this machine only")
    about.add_argument("kind", choices=["means", "mixup", "forget", "list"])
    about.add_argument("text", nargs="*", help='forget <id> | means "<their words>" "<meaning>" | mixup "<claim>" "<what was true>" "<how to check>"')
    amend = sub.add_parser("amend")
    amend.add_argument("mistake", help="its id")
    amend.add_argument("what")
    amend.add_argument("rule")
    sub.add_parser("forget").add_argument("mistake", help="its id")
    learn.add_argument("--repo", choices=["main", *INNER], help="submodule it is about (default: where you are, or the skill's)")
    new = sub.add_parser("new")
    new.add_argument("--repo", choices=["main", *INNER], help="submodule that gets the skill (default: where you are)")
    new.add_argument("name")
    new.add_argument("what", help="one line: what the tool does")
    new.add_argument("asked", help="words a user would ask it with")
    put = sub.add_parser("install")
    put.add_argument("target", type=Path, help="repo to put the skill graph into")
    verdict = sub.add_parser("decide")
    verdict.add_argument("finding", help="the id doctor prints")
    verdict.add_argument("status", choices=["approved", "rejected", "deferred"])
    sub.add_parser("usage").add_argument("--days", type=int, default=7)
    sub.add_parser("dashboard").add_argument("stop", nargs="?", choices=["stop"])
    sub.add_parser("help").add_argument("editor", nargs="?", choices=["opencode"])
    sub.add_parser("doctor").add_argument("where", nargs="?", default="", help="one repo (main: the main folder) or one skill")
    for name in ("eval", "build", "hook", "agent", "hint", "guard", "stop", "state", "repos", "scan", "init"):
        sub.add_parser(name)
    args = parser.parse_args()

    if args.command == "learn" and args.skill and args.skill not in skill_dirs():
        raise SystemExit(f"unknown skill: {args.skill}")
    if args.command == "doctor" and args.where and (why := unknown_place(args.where)):
        raise SystemExit(why)
    if args.command == "init":
        import scan
        print(scan.init())
        return
    if args.command == "scan":
        import scan
        print(scan.scan())
        return
    if args.command == "repos":
        print(project())
        return
    if args.command == "user":
        import person
        print(person.run(args.kind, args.text))
        return
    if getattr(args, "when", None):
        try:
            re.compile(args.when)
        except re.error as wrong:
            raise SystemExit(f"--when is not a regex: {wrong}") from None
    if args.command == "again":
        import approvals
        print(approvals.again(args.mistake, args.when, args.tools))
        if args.when:
            add_hooks(ROOT, [("PreToolUse", "guard")])
        return
    here = repos.near("", os.getcwd(), "", ROOT, INNER)
    if args.command == "learn":
        import approvals
        if args.when:
            shared.writable(RULES)
        alike = approvals.earlier(f"{args.what} {args.rule}")
        repo = here or (home_of(rel(skill_dirs()[args.skill] / "SKILL.md")) if args.skill else "")
        repo = {None: repo, "main": ""}.get(args.repo, args.repo)
        data_file(repo, "mistakes.md").parent.mkdir(parents=True, exist_ok=True)
        with data_file(repo, "mistakes.md").open("a", encoding="utf-8", newline="\n") as ledger:
            ledger.write(f"- {date.today().isoformat()} {one_line(args.what)} Rule: {one_line(args.rule)}\n")
        if args.skill:
            record(args.what, args.skill, 1)
        if args.when:
            print(approvals.propose(args.when, args.rule, args.tools) if args.block
                  else f"rule {add_rule(args.when, args.rule, args.tools)} added to {rel(RULES)}")
            add_hooks(ROOT, [("PreToolUse", "guard")])
        if alike:
            print(alike)
        return
    if args.command == "amend":
        rewrite_mistake(args.mistake, f"{one_line(args.what)} Rule: {one_line(args.rule)}")
        return
    if args.command == "forget":
        rewrite_mistake(args.mistake, "")
        return
    if args.command == "decide":
        shared.save(DECISIONS, shared.load(DECISIONS) | {args.finding: args.status}, sort=True)
        remember("verdict", f"{args.finding} {args.status}")
        return
    if args.command == "resolve":
        print(shared.resolve(team_files(), args.take, rel))
        return
    if args.command == "install":
        print(install(args.target.resolve()))
        return
    if args.command == "ask":
        print(ask(args.question, args.file))
        return
    if args.command == "new":
        print(scaffold(args.name, args.what, args.asked, {None: here, "main": ""}.get(args.repo, args.repo)))
        return
    if args.command == "guard":
        # Claude Code PreToolUse. Exit 2 refuses the call and shows stderr to the agent.
        sys.stdin.reconfigure(encoding="utf-8")
        said, blocked = guard(json.load(sys.stdin))
        if blocked:
            print("\n".join(said), file=sys.stderr)
            raise SystemExit(2)
        if said:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n".join(said)}},
                             ensure_ascii=False))
        return
    if args.command == "stop":
        # Claude Code Stop: at most one request to record what this session taught.
        sys.stdin.reconfigure(encoding="utf-8")
        event = json.load(sys.stdin)
        import stop
        learned, report = DATA / "learned.json", DATA / "USAGE.md"
        stop.refresh_report(report)
        graph = load()
        transcript = Path(event.get("transcript_path") or "")
        new: list[tuple[str, str]] = []
        if transcript.is_file():
            history = turns(transcript)
            keep_results(graph, transcript, history, ended=False, new=new)
            import coach
            coach.at_stop(transcript, history)
        # Shown to the user only: it costs no tokens.
        notes = [note for note in (scored(new), stop.warning(event, learned, report)) if note]
        said = {"systemMessage": "\n".join(notes)} if notes else {}
        if reason := stop.stop(event, graph, learned):
            said |= {"decision": "block", "reason": reason}
        if said:
            print(json.dumps(said, ensure_ascii=False))
        return
    if args.command == "help":
        import launch
        print(launch.help_for(args.editor))
        return
    if args.command == "dashboard":
        import launch
        print(launch.stop() if args.stop else launch.start())
        return
    if args.command == "hint":
        # Claude Code SessionStart: one tip shown to the user, never added to the context.
        sys.stdin.reconfigure(encoding="utf-8")
        event = json.load(sys.stdin)
        if event.get("source") == "compact":
            forget_told(str(event.get("session_id", "")))
        if event.get("source") in ("startup", "clear"):
            import launch
            if waiting := torn():
                print(json.dumps({"systemMessage": f"skillgraph: merge conflict in {', '.join(map(rel, waiting))}. "
                                  "Both sides are used, nothing is saved there until you ask the agent to run: sg.py resolve"}))
                return
            if not (DATA / "scan.json").is_file():
                print(json.dumps({"systemMessage": "skillgraph is not set up yet: /skillgraph init, edit the config, /skillgraph scan"}))
                return
            asks = sum(bool(rule.get("waits")) for rule in rules())
            import coach
            ideas = coach.waiting()
            tip = f"{asks} rule(s) wait for your yes or no: /skillgraph approve" if asks \
                else f"{ideas} suggestion(s) for your skills from past sessions: /skillgraph doctor" if ideas else random.choice([t for t in launch.TIPS if launch.allowed() or "dashboard" not in t])
            print(json.dumps({"systemMessage": f"skillgraph tip: {tip}"}, ensure_ascii=False))
        return
    if args.command == "agent":
        # Claude Code SubagentStart: the one place a worker can be told before it begins.
        if said := newest_rules(int(SETTINGS["agents"].get("rules", 0))):
            text = "skillgraph, mistakes made here before; do not repeat them:\n" + "\n".join(f"- {rule}" for rule in said)
            sys.stdout.reconfigure(encoding="utf-8")
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": text}},
                             ensure_ascii=False))
        return
    if args.command == "hook":
        # Claude Code UserPromptSubmit: stdout joins the context. Silent unless the graph has something.
        sys.stdin.reconfigure(encoding="utf-8")
        event = json.load(sys.stdin)
        prompt = INJECTED.sub(" ", event.get("prompt", ""))  # a notice from the program is nothing the user asked
        if prompt.lstrip().startswith("/skillgraph"):
            import launch
            if asked := re.match(launch.ASKED, prompt):
                print(launch.reply(asked[1] or "help"))
                return
            if typed := re.match(launch.TYPED, prompt):
                print(launch.decide(typed[1] or typed[3], typed[2] or typed[4] or ""))
                return
            if instead := launch.redirect(prompt):
                print(launch.answer(instead))
                return
        import person
        about = person.relevant(prompt[:600])  # before the length check: the shortest prompts are the easiest to misread
        if len(words(prompt)) < 3:
            if lines := fresh(about, str(event.get("session_id", ""))):
                print("skillgraph:\n" + "\n".join(lines))
            return
        near = repos.near(prompt, event.get("cwd", ""), event.get("transcript_path", ""), ROOT, INNER)
        found = brief(load(), prompt[:600], near)
        lines = [line for line in found.splitlines() if not line.startswith("skill: no match")]
        lines = fresh(about + lines + memories(prompt[:600]), str(event.get("session_id", "")))
        if lines:
            print("skillgraph (open only what is named here, then act):\n" + "\n".join(lines))
        return

    if args.command == "reward":
        if args.skill not in skill_dirs():
            raise SystemExit(f"unknown skill: {args.skill}")
        record(args.task, args.skill, args.score)
        return
    graph = build() if args.command == "build" else load()
    if args.command == "review":
        if args.hook:
            sys.stdin.reconfigure(encoding="utf-8")
            transcript = Path(json.load(sys.stdin).get("transcript_path") or "")
            if not transcript.is_file():
                return  # closed before the first prompt: Claude Code names a transcript it never wrote
            forget_guesses([transcript])
            REVIEW.write_text(review(graph, [transcript]) + "\n", encoding="utf-8")
            doctor_notes(build())
            return
        files = sorted(TRANSCRIPTS.glob("*.jsonl"), key=lambda f: f.stat().st_mtime)
        files = files if args.all else files[-1:]
        forget_guesses(files)
        print(review(graph, files, ended=False))
        doctor_notes(build())
        return
    if args.command == "coach":
        import coach
        newest = max(TRANSCRIPTS.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, default=None)
        if not (transcript := args.transcript or newest) or not transcript.is_file():
            raise SystemExit("no session of this repo to read")
        print(coach.read(graph, transcript, args.after))
        return
    if args.command == "usage":
        import usage
        text = usage.report(graph, args.days)
        (DATA / "USAGE.md").write_text(text + "\n", encoding="utf-8")
        print(text)
    elif args.command == "brief":
        print(brief(graph, " ".join(args.words), repos.near(" ".join(args.words), os.getcwd(), "", ROOT, INNER)))
    elif args.command == "tools":
        report = tools(graph)
        if args.write:
            IDEAS.write_text(f"# Tool ideas, {date.today()}\n\n{report}\n", encoding="utf-8")
        print(report)
    elif args.command == "summarize":
        print(summarize(graph))
    elif args.command == "state":
        import state
        print(json.dumps(state.collect(graph), ensure_ascii=False))
    elif args.command == "doctor":
        print(doctor(graph, args.where))
    elif args.command == "eval":
        print(evaluate(graph))
    else:
        print(f"{len(graph['skills'])} skills, {len(graph['docs'])} docs, {len(graph['lessons'])} lessons")


if __name__ == "__main__":
    try:
        main()
    except shared.Conflicted as problem:
        raise SystemExit(str(problem)) from None
