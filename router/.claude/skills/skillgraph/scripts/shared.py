"""The files a team shares through git: who wrote what, and what to do when two people changed the same one.

While a file holds conflict markers it is read as both sides together, so hooks and rules go on working, and it is not
written, so neither side is lost. `sg.py resolve` writes the two sides as one.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

START, BASE, MIDDLE, END = "<<<<<<<", "|||||||", "=======", ">>>>>>>"
ATTRIBUTES = "# Two people each adding a mistake is not a conflict: git keeps both lines.\nmistakes.md text eol=lf merge=union\n"
NOBODY = "Not Committed Yet"  # git's name for a line that is only on disk


class Conflicted(ValueError):
    """The file waits for a merge to be finished."""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def conflicted(path: Path) -> bool:
    return path.is_file() and bool(re.search(rf"^{START}( |$)", read(path), re.M))


def sides(text: str) -> tuple[str, str]:
    """The whole file as each side has it."""
    top, bottom, now = [], [], ""
    for line in text.splitlines():
        mark = line[:7]
        if mark == START and line[7:8] in {"", " "}:
            now = START
        elif now and mark in {BASE, MIDDLE}:
            now = mark
        elif now and mark == END:
            now = ""
        else:
            if now in {"", START}:
                top.append(line)
            if now in {"", MIDDLE}:
                bottom.append(line)
    return "\n".join(top), "\n".join(bottom)


def merge_rules(top: list[dict], bottom: list[dict], clashes: list[str]) -> list[dict]:
    out = {rule["id"]: rule for rule in top}
    for rule in bottom:
        name, mine = rule["id"], out.get(rule["id"])
        if mine and mine.get("when") != rule.get("when"):  # two different rules that got the same name
            number = 2
            while f"{name}-{number}" in out:
                number += 1
            out[f"{name}-{number}"] = rule | {"id": f"{name}-{number}"}
            continue
        if not mine:
            out[name] = rule
            continue
        # Neither waiting nor refusing means that somebody rejected it.
        if bool(mine.get("block")) != bool(rule.get("block")) and "waits" not in (rule if mine.get("block") else mine):
            clashes.append(f"rule {name}: approved on one side, rejected on the other")
            continue
        # What the preview counted, and who approved first, may differ: neither is worth a question.
        both = rule | mine | {"say": merge(mine.get("say"), rule.get("say"), clashes, f"rule {name} say")}
        if both.get("block"):
            both.pop("waits", None)
        out[name] = both
    return list(out.values())


def merge(top, bottom, clashes: list[str], at: str = ""):
    """Both sides as one; where they contradict each other the top one is taken and `clashes` says so."""
    if top == bottom:
        return top
    if isinstance(top, dict) and isinstance(bottom, dict):
        return {key: merge(top[key], bottom[key], clashes, f"{at} {key}".strip()) if key in top and key in bottom
                else top.get(key, bottom.get(key)) for key in [*top, *(k for k in bottom if k not in top)]}
    if isinstance(top, list) and isinstance(bottom, list):
        if all(isinstance(row, dict) and "id" in row for row in [*top, *bottom]):
            return merge_rules(top, bottom, clashes)
        return [*top, *(row for row in bottom if row not in top)]
    clashes.append(f"{at}: {json.dumps(top, ensure_ascii=False)} or {json.dumps(bottom, ensure_ascii=False)}")
    return top


def both(path: Path, clashes: list[str]):
    """A conflicted JSON file, merged. A side that is no JSON by itself counts as empty and is named in `clashes`."""
    parsed = []
    for name, text in zip(("top", "bottom"), sides(read(path)), strict=True):
        try:
            parsed.append(json.loads(text))
        except ValueError:
            clashes.append(f"the {name} side is not valid JSON by itself: edit the file by hand")
    return merge(*parsed, clashes) if len(parsed) == 2 else parsed[0] if parsed else {}


def load(path: Path) -> dict:
    if not path.is_file():
        return {}
    return both(path, []) if conflicted(path) else json.loads(read(path))


def writable(path: Path) -> None:
    if conflicted(path):
        raise Conflicted(f"{path.name} has a git merge conflict, nothing was written. Run: sg.py resolve")


def write(path: Path, text: str) -> None:
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, path)


def save(path: Path, data: dict, sort: bool = False) -> None:
    writable(path)
    write(path, json.dumps(data, indent=2, ensure_ascii=False, sort_keys=sort) + "\n")


def resolve(files: list[Path], take: str, shown) -> str:
    """Finish the merge of each conflicted file. A contradiction is a person's to settle, so it is only listed."""
    said = []
    for path in files:
        if not conflicted(path):
            continue
        text, clashes = read(path), []
        if path.suffix == ".json":
            merged = both(path, clashes)
            if clashes and take and "not valid JSON" not in " ".join(clashes):
                chosen = [json.loads(side) for side in sides(text)]
                merged, clashes = merge(*(chosen if take == "top" else chosen[::-1]), []), []
            if clashes:
                said.append(f"{shown(path)}: not written, the two sides contradict each other:\n"
                            + "\n".join(f"  {clash}" for clash in clashes)
                            + "\n  Ask the user which holds, then: sg.py resolve --take top|bottom")
                continue
            write(path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
        else:
            top, bottom = (side.splitlines() for side in sides(text))
            write(path, "\n".join([*top, *(line for line in bottom if line not in top)]) + "\n")
        said.append(f"{shown(path)}: both sides kept. Check it, then: git add {shown(path)}")
    return "\n".join(said) or "No skillgraph file has a merge conflict."


@functools.cache
def git_program() -> str:
    """Where git is, looked for as VS Code does it: an editor or a hook often starts without the shell's PATH."""
    if os.name == "nt":
        bases = [os.environ.get(name) for name in ("ProgramW6432", "ProgramFiles(x86)", "ProgramFiles")]
        if local := os.environ.get("LocalAppData"):
            bases.append(str(Path(local) / "Programs"))
        usual = (Path(base) / "Git" / "cmd" / "git.exe" for base in bases if base)
        return next((str(path) for path in usual if path.is_file()), "") or shutil.which("git") or ""
    found = shutil.which("git") or ""
    if sys.platform == "darwin" and found == "/usr/bin/git":
        # Apple's stand-in: without the developer tools, running it opens an install window.
        if subprocess.run(["xcode-select", "-p"], capture_output=True, check=False).returncode == 2:
            return ""
    return found


def git(folder: Path, *args: str) -> str:
    """What git answers; "" when it refuses, or when there is no git on this machine."""
    if not git_program():
        return ""
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run([git_program(), *args], cwd=folder, capture_output=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, check=False, **quiet)
    return done.stdout if done.returncode == 0 else ""


@functools.cache
def me(folder: Path) -> str:
    """The name this user commits with; never the address."""
    return git(folder, "config", "user.name").strip()


def authors(path: Path) -> list[str]:
    """Who last wrote each line. Asked of git, so nothing is stored and lines from before this existed have a name too."""
    names = [line[7:] for line in git(path.parent, "blame", "--line-porcelain", "--", path.name).splitlines()
             if line.startswith("author ")]
    mine = me(path.parent)
    return [mine if name == NOBODY else name for name in names] or [mine] * len(read(path).splitlines())
