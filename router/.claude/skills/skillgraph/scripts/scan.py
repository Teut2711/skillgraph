"""`/skillgraph scan` typed in the chat, or `sg.py scan`: read every repo again and say what changed since the last scan."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import sg

LAST = sg.DATA / "scan.json"
MISTAKES = "# Mistakes not to repeat in this repo\n\nWritten by skillgraph, run from the main folder.\n\n"
ROWS = json.dumps({"tasks": {}, "test": []}, indent=2) + "\n"
SHOWN = 8  # names per line of the report


def git(folder, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=folder, capture_output=True, encoding="utf-8", errors="replace", check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def snapshot(graph: dict) -> dict:
    """What a scan remembers, each as name -> something that differs when it changed."""
    return {
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "repos": {part["path"]: "used" if not part["why"] else "not used" for part in sg.PARTS},
        "skills": {name: sg.fingerprint(" ".join([s["body"], *(p["text"] for p in s["pages"]), *(x["path"] for x in s["scripts"])]))
                   for name, s in graph["skills"].items()},
        "mistakes": {sg.fingerprint(x["text"])[:6]: x["text"][:100] for x in graph["lessons"] if x["state"] == "mistake"},
        "problems": {f["id"]: f["text"][:160] for f in sg.findings(graph) if f["verdict"] != "rejected"},
        "commits": {name or sg.ROOT.name: head for name, folder in {"": sg.ROOT, **sg.OWN_GIT}.items()
                    if (head := git(folder, "rev-parse", "HEAD"))},
    }


def init() -> str:
    """The config file with every setting and every repo found, for the user to edit before the first scan. Reads nothing else.

    Run again it only adds repos that are new, so what the user chose stays.
    """
    kept = json.loads(sg.read(sg.CONFIG)) if sg.CONFIG.is_file() else {}
    listed = {*kept.get("repos_add", []), *kept.get("repos_skip", [])}
    # A submodule that is only not checked out yet is still wanted.
    found = {part["path"]: not part["why"] or part["kind"] == "submodule" for part in sg.PARTS if part["path"] not in listed}
    if kept:
        new = {name: used for name, used in found.items() if name not in kept.get("repos", {})}
        if new:
            kept["repos"] = kept.get("repos", {}) | new
    else:
        new = found
        kept = {
            "// skill_roots": "where skills are looked for, from the repo's main folder; ~ is allowed",
            "skill_roots": sg.DEFAULTS["skill_roots"], "doc_dirs": sg.DEFAULTS["doc_dirs"],
            "// problem_tables": "markdown files of yours that list open problems, and lessons",
            "problem_tables": [], "lesson_files": [],
            "// repos": "found inside this one: false leaves a repo alone",
            "repos": found,
            "// dashboard": "its packages are fetched only when it is opened; false turns it off",
            "dashboard": sg.DEFAULTS["dashboard"],
            "// opencode": "sends the skills listed under summarize to that model, nothing else",
            "opencode": sg.DEFAULTS["opencode"],
        }
        for name, text in (("mistakes.md", MISTAKES), ("curated.json", ROWS)):
            if not sg.data_file("", name).is_file():
                sg.data_file("", name).write_text(text, encoding="utf-8", newline="\n")
        title = f"Written: {sg.rel(sg.CONFIG)}"
    if sg.CONFIG.is_file():
        title = f"{sg.rel(sg.CONFIG)} is there already; your settings stay." + (f" Added repos: {some(list(new))}" if new else "")
    if new or not sg.CONFIG.is_file():
        sg.CONFIG.write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    repos = "".join(f"\n  repo {name}: {'on' if used else 'off'}" for name, used in kept.get("repos", {}).items())
    return f"{title}{repos}\n1. Edit it: repos on or off, dashboard, opencode.\n2. Type /skillgraph scan to read the repo and set it up."


def study(wait: bool) -> None:
    """The first look at past sessions: which skills worked, what was corrected. Slow, so the chat does not wait for it."""
    run = [sys.executable, str(sg.HERE / "sg.py"), "review", "--all"]
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if wait:
        subprocess.run(run, check=False, **quiet)
        return
    alone = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen(run, **quiet, **alone)


def set_up() -> list[str]:
    """Give each repo inside this one its own ledger and routing rows, so what is learned there is kept there."""
    done = []
    for name in sg.OWN_GIT:
        fresh = {"mistakes.md": MISTAKES, "curated.json": ROWS}
        missing = {file: text for file, text in fresh.items() if not sg.data_file(name, file).is_file()}
        for file, text in missing.items():
            path = sg.data_file(name, file)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        if missing:
            done.append(name)
    return done


def some(names: list[str]) -> str:
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return ", ".join(names[:SHOWN]) + more


def changes(old: dict, new: dict) -> list[str]:
    out = []
    for kind in ("repos", "skills"):
        was, now = old.get(kind, {}), new[kind]
        for word, names in (("added", [n for n in now if n not in was]), ("removed", [n for n in was if n not in now]),
                            ("changed", [n for n in now if n in was and was[n] != now[n]])):
            if names:
                out.append(f"{kind} {word}: {some(names)}")
    for kind, gone in (("mistakes", "forgotten or reworded"), ("problems", "gone")):
        was, now = old.get(kind, {}), new[kind]
        out += [f"new {kind[:-1]}: {now[key]}" for key in list(now)[::-1] if key not in was][:SHOWN]
        if left := len(was.keys() - now.keys()):
            out.append(f"{kind} {gone}: {left}")
    folders = {sg.ROOT.name: sg.ROOT, **sg.OWN_GIT}
    for name, head in new["commits"].items():
        before = old.get("commits", {}).get(name)
        if before and before != head:
            count = git(folders[name], "rev-list", "--count", f"{before}..{head}")
            out.append(f"{name}: {count} new commits" if count not in {"", "0"} else f"{name}: now at another commit")
    return out


def scan(wait: bool = True) -> str:
    old = json.loads(sg.read(LAST)) if LAST.is_file() else {}
    if not old:
        study(wait)
    made = set_up()
    graph = sg.build()
    new = snapshot(graph)
    temp = LAST.with_suffix(".tmp")
    temp.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
    temp.replace(LAST)
    found = changes(old, new) if old else []
    if old:
        title = f"Changed since {old['at']}:" if found or made else f"No changes since {old['at']}."
    else:
        title = "First scan. The next one shows what changed." + ("" if wait else " Past sessions are being read in the background.")
        found = [f"problem: {text}" for text in new["problems"].values()][:SHOWN]
    if made:
        found.insert(0, f"set up skillgraph in: {some(made)} (new files under .claude/skills/skillgraph; commit them in that repo)")
    return "\n".join([sg.project(), "", title, *(f"  {line}" for line in found), "",
                      f"{len(new['skills'])} skills, {len(new['mistakes'])} mistakes, {len(new['problems'])} open problems"])
