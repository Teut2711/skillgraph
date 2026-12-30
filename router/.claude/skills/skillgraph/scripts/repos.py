"""What kind of project is this folder? One repo, a repo of repos, or one repo of packages with skills of their own.

    sg.py repos        what was found here, and what skillgraph does with each part

The main folder is "", a part is its path ("backend"). Each keeps its own skills, mistakes and routing rows in its own
`.claude/skills`, so they travel with it. A project without parts works exactly as if this file did not exist.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path

MODULE = re.compile(r"^\s*path\s*=\s*(.+?)\s*$", re.M)
SKIPPED = {"node_modules", "__pycache__", "target", "build", "dist", "vendor", "third_party"}
DEPTH = 2       # how far down to look for parts git does not list: apps/web, packages/ui
TAIL = 400_000  # bytes of transcript that hold the last few tool calls
LATEST = 12     # tool calls that say where the work is now


def submodules(root: Path, prefix: str = "") -> dict[str, Path]:
    """Every submodule git lists by path, nested ones included, checked out or not."""
    listed = root / ".gitmodules"
    out: dict[str, Path] = {}
    for name in MODULE.findall(listed.read_text(encoding="utf-8", errors="replace")) if listed.is_file() else []:
        folder = root / name
        if folder.resolve().is_relative_to(root.resolve()):
            out[prefix + name] = folder
            out |= submodules(folder, f"{prefix}{name}/")
    return out


def below(folder: Path, depth: int = DEPTH) -> list[Path]:
    """Folders a few levels down that are a git repo or hold skills; does not look inside another repo."""
    out = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return out
    for entry in entries:
        if entry.name.startswith(".") or entry.name in SKIPPED or not entry.is_dir(follow_symlinks=False):
            continue
        path = Path(entry.path)
        cloned = (path / ".git").exists()
        if cloned or (path / ".claude" / "skills").is_dir():
            out.append(path)
        if depth > 1 and not cloned:
            out += below(path, depth - 1)
    return out


def inspect(root: Path, add: list[str] = (), skip: list[str] = ()) -> list[dict]:
    """Every part of the project: what it is, whether it is used, and why not."""
    listed = submodules(root)
    parts = {name: {"path": name, "kind": "submodule", "folder": folder,
                    "why": "" if (folder / ".git").exists() else "not checked out: git submodule update --init"}
             for name, folder in listed.items()}
    for folder in below(root):
        name = folder.relative_to(root).as_posix()
        if name in parts:
            continue
        if (folder / ".git").exists():
            # Inside a repo it is often somebody else's code, whose skills must not steer the agent unless the user says
            # so. In a plain folder of repos the clones are the project.
            parts[name] = {"path": name, "kind": "separate clone", "folder": folder,
                           "why": "" if name in add or not (root / ".git").exists() else "not part of this repo: list it under repos_add in config.yaml to use it"}
        else:
            parts[name] = {"path": name, "kind": "package", "folder": folder, "why": ""}
    for name in skip:
        if name in parts:
            parts[name]["why"] = "listed under repos_skip in config.yaml"
    return list(parts.values())


def layout(parts: list[dict]) -> str:
    used = {part["kind"] for part in parts if not part["why"]}
    if not used:
        return "a single repo"
    return "a repo of repos" if used & {"submodule", "separate clone"} else "one repo with packages that have their own skills"


def holding(path: str, names: list[str]) -> str:
    """The part a path from the main folder lies in; the deepest one wins."""
    return max((n for n in names if path == n or path.startswith(f"{n}/")), key=len, default="")


def named(text: str, names: list[str], root: Path | None = None) -> list[str]:
    """Parts whose files a command or path mentions. A folder of the same name in another project does not count."""
    text = text.replace("\\", "/")
    if root:
        full = root.as_posix()
        shell = re.sub(r"^([A-Za-z]):", lambda drive: "/" + drive[1].lower(), full)  # D:/shop is /d/shop in Git Bash
        for way in {full, shell}:
            text = re.sub(re.escape(way) + "/", "", text, flags=re.I)
    return [n for n in names if re.search(rf"(?<![\w./-])(?:\./)?{re.escape(n)}/|(?<![\w-])(?:cd|-C)\s+[\"']?(?:\./)?{re.escape(n)}(?![\w-])", text)]


def busiest(texts: list[str], names: list[str], root: Path) -> str:
    """The part most of these are about, or the main folder when none has more than half."""
    count = Counter(n for text in texts for n in named(text, names, root))
    top = max(count, key=lambda n: (count[n], len(n)), default="")
    return top if top and count[top] * 2 > len(texts) else ""


def calls(transcript: Path) -> list[str]:
    """What the latest tool calls touched."""
    with transcript.open("rb") as file:
        file.seek(max(0, transcript.stat().st_size - TAIL))
        lines = file.read().decode("utf-8", errors="replace").splitlines()
    out = []
    for line in lines:
        try:
            parts = json.loads(line)["message"]["content"]
        except (ValueError, KeyError, TypeError):
            continue  # the first line is cut, and many rows are not messages
        for part in parts if isinstance(parts, list) else []:
            if isinstance(part, dict) and part.get("type") == "tool_use":
                given = part.get("input") or {}
                out.append(" ".join(str(given[k]) for k in ("file_path", "path", "command") if given.get(k)))
    return [text for text in out if text][-LATEST:]


def near(prompt: str, cwd: str, transcript: str, root: Path, found: dict[str, Path]) -> str:
    """Where the work is: a part the prompt names, else the folder it runs in, else the files being worked on."""
    names = list(found)
    said = [n for n in names if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", prompt, re.I)]
    if len(said) == 1:
        return said[0]
    here = Path(cwd).resolve() if cwd else root
    if here != root and here.is_relative_to(root) and (inside := holding(here.relative_to(root).as_posix(), names)):
        return inside
    return busiest(calls(Path(transcript)), names, root) if names and transcript and Path(transcript).is_file() else ""
