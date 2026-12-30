"""Everything skillgraph knows about this repo, as data: the dashboard only draws it."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import checks
import repos
import sg
import shared

ENTRY = re.compile(r"(?P<date>\d{4}-\d\d-\d\d) (?P<what>.*?)(?: Rule: (?P<rule>.*))?$", re.S)


def lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in sg.read(path).splitlines()] if path.is_file() else []


def label(path: str) -> str:
    return sg.home_of(path) or sg.ROOT.name


def own(graph: dict) -> dict:
    """Skills of this repo, without the ones of the user's home folder."""
    return {name: s for name, s in graph["skills"].items() if not s["file"].startswith(("~", "/")) and s["file"][1:2] != ":"}


def mistakes(graph: dict) -> list[dict]:
    missing = {id(lesson) for lesson in checks.unstated(graph["lessons"], own(graph))}
    # The lines of each ledger, in order, are what `where` ends with.
    wrote = {f"{sg.rel(file)}:{n}": name for file in sg.kept("mistakes.md") for n, name in enumerate(shared.authors(file), 1)}
    out = []
    for lesson in graph["lessons"]:
        found = ENTRY.match(lesson["text"])
        kind = lesson["state"] if lesson["state"] in {"mistake", "lesson"} else "problem"
        if "=>" not in lesson["text"] and lesson["where"].endswith(" sessions"):
            kind = "command"
        out.append({"id": sg.fingerprint(lesson["text"])[:6] if kind == "mistake" else "", "date": found["date"] if found else "", "what": found["what"] if found else lesson["text"],
                    "rule": (found["rule"] if found else "") or lesson["fix"], "kind": kind, "where": lesson["where"], "repo": label(lesson["where"]),
                    "by": wrote.get(lesson["where"], ""),
                    "in_skill": id(lesson) not in missing})
    return sorted(sorted(out, key=lambda m: m["date"], reverse=True), key=lambda m: m["kind"] != "mistake")


def first_seen() -> dict[str, tuple[str, str]]:
    """SKILL.md -> the day it was first committed and by whom; one git call per repo."""
    out: dict[str, tuple[str, str]] = {}
    for repo, folder in {"": sg.ROOT, **sg.OWN_GIT}.items():
        log = shared.git(folder, "log", "--diff-filter=A", "--format=@%as %an", "--name-only", "--", "*SKILL.md")
        first = ("", "")
        for line in log.splitlines():
            if line.startswith("@"):
                day, _, name = line[1:].partition(" ")
                first = (day, name)
            elif line:
                out[f"{repo}/{line}" if repo else line] = first  # newest first, so the last one written is the oldest
    return out


def skills(graph: dict, rewards: list[dict], history: list[dict]) -> list[dict]:
    made = {row["what"] for row in history if row["kind"] == "skill"}
    score = Counter((row["skill"], row["score"] > 0) for row in rewards)
    mine, seen = own(graph), first_seen()
    out = []
    for name, skill in graph["skills"].items():
        origin = "base" if name in sg.BASE else "made" if name in made else "repo" if name in mine else "home"
        out.append({"name": name, "file": skill["file"], "description": skill["description"], "origin": origin,
                    "repo": "" if origin == "home" else label(skill["file"]),
                    "added": seen.get(skill["file"], ("", ""))[0], "by": seen.get(skill["file"], ("", ""))[1],
                    "size": len(skill["body"]), "worked": score[name, True], "passed_over": score[name, False],
                    "asked_as": skill["tasks"], "scripts": skill["scripts"], "pages": [p["file"] for p in skill.get("pages", [])],
                    "links": [{"name": other, "why": why} for other, _, why in graph["edges"].get(name, [])]})
    return sorted(out, key=lambda s: s["name"])


def texts(graph: dict) -> dict[str, str]:
    """Each skill file as it is on disk, so line numbers are the real ones."""
    files = [f for s in graph["skills"].values() for f in (s["file"], *(p["file"] for p in s.get("pages", [])))]
    return {f: sg.read(sg.located(f)) for f in files if sg.located(f).is_file()}


def collect(graph: dict) -> dict:
    rewards = lines(sg.LOG)
    mine = shared.me(sg.ROOT)  # history.jsonl and the comments stay on this machine: all of it is this user's
    history = [row | {"by": mine} for row in lines(sg.HISTORY)]
    noted, found = mistakes(graph), skills(graph, rewards, history)
    past = history + [{"date": m["date"], "kind": "mistake", "what": m["what"], "repo": m["repo"], "by": m["by"]} for m in noted if m["kind"] == "mistake"]
    named = {row["what"] for row in history if row["kind"] == "skill"}
    past += [{"date": s["added"], "kind": "skill", "what": s["name"], "repo": s["repo"], "by": s["by"]} for s in found if s["added"] and s["name"] not in named]
    notes = sg.review_comments
    comments = [row | {"now": notes.place(row)} for row in notes.read(notes.OPEN)] if notes else []
    past += [{"date": row["resolved"], "kind": "comment", "by": mine, "what": f"{row['on']}: {row['text']} Answer: {row['reply'] or 'none'}"}
             for row in (notes.read(notes.RESOLVED) if notes else [])]
    usage = sg.DATA / "USAGE.md"
    return {"repo": sg.ROOT.name, "path": str(sg.ROOT), "made": f"{datetime.now():%Y-%m-%d %H:%M}",
            "mistakes": noted, "skills": found, "texts": texts(graph), "rewards": rewards[::-1],
            "comments": comments, "repos": [sg.ROOT.name, *sg.INNER],
            "findings": [f | {"repo": next(iter(repos.named(f["text"], list(sg.INNER))), sg.ROOT.name)} for f in sg.findings(graph)], "rules": sg.rules(), "accuracy": sg.evaluate(graph) if sg.curation()["test"] else "",
            "days": lines(sg.DATA / "days.jsonl"), "usage": sg.read(usage) if usage.is_file() else "",
            "history": sorted(past, key=lambda row: row["date"], reverse=True)}
