"""Doctor checks that read across skills. Each finding is a candidate to verify, never a verdict."""
from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path

from router import words

RUNNER = re.compile(r"(conda run(?: -n \S+)?(?: python)?|uv run(?: python)?|poetry run(?: python)?|[^\s`\"']*python[\d.]*(?:\.exe)?)"
                    r"[\"']?\s+(?:-\S+\s+)*[\"']?([\w./\\-]+[/\\][\w-]+\.py)\b")
NEVER = re.compile(r"\b(?:never|do not|don't|must not)\b\s+([^.;:()\n]+)", re.I)
ALWAYS = re.compile(r"\b(?:always|must(?! not))\b\s+([^.;:()\n]+)", re.I)
STATED = 0.5          # share of a rule's words one paragraph must hold to count as stating it


def runner_kind(command: str) -> str:
    for kind in ("conda", "uv run", "poetry", "venv"):
        if kind in command.lower():
            return kind
    return "bare python"


def interpreter_drift(skills: dict) -> list[str]:
    """One script, run different ways in different skills: only one can be right."""
    seen: dict[str, dict[str, str]] = {}
    for skill in skills.values():
        for number, line in enumerate(skill["body"].splitlines(), 1):
            for command, script in RUNNER.findall(line):
                seen.setdefault(Path(script).name, {}).setdefault(runner_kind(command), f"{skill['file']}:{number}")
    return [f"{script} is run {len(kinds)} ways: " + ", ".join(f"{k} ({w})" for k, w in sorted(kinds.items()))
            for script, kinds in sorted(seen.items()) if len(kinds) > 1]


def contradictions(skills: dict) -> list[str]:
    """"never X" in one place and "always X" in another."""
    sides: list[list[tuple[set, str, str]]] = [[], []]
    for skill in skills.values():
        for number, line in enumerate(skill["body"].splitlines(), 1):
            for side, pattern in enumerate((NEVER, ALWAYS)):
                for told in pattern.findall(line):
                    about = set(words(told))
                    if len(about) >= 2:
                        sides[side].append((about, f"{skill['file']}:{number}", " ".join(told.split())[:60]))
    return [f"never '{t}' ({w}) but always '{u}' ({v})"
            for a, w, t in sides[0] for b, v, u in sides[1] if w != v and len(a & b) / len(a | b) >= 0.75]


def unstated(lessons: list[dict], skills: dict) -> list[dict]:
    """A recorded rule that no skill says is a mistake waiting to happen again."""
    texts = [text for s in skills.values() for text in (s["body"], *(page["text"] for page in s.get("pages", [])))]
    paragraphs = [set(words(p)) for text in texts for p in re.split(r"\n\s*\n", text)]
    # A lesson kept in a skill's own pages is already where that skill's readers look; skillgraph's list is not.
    homes = tuple(f"{Path(s['file']).parent.as_posix()}/" for name, s in skills.items() if name != "skillgraph")
    out = []
    for lesson in lessons:
        if lesson["where"].startswith(homes):
            continue
        rule = set(words(lesson["text"].partition("Rule:")[2]))
        if len(rule) >= 3 and max((len(rule & p) / len(rule) for p in paragraphs), default=0) < STATED:
            out.append(lesson)
    return out


def unstated_rules(lessons: list[dict], skills: dict) -> list[str]:
    return [f"rule in no skill: {lesson['text'].partition('Rule:')[2].strip()[:90]} ({lesson['where']})"
            for lesson in unstated(lessons, skills)]


def orphan_scripts(skills: dict, texts: list[str]) -> list[str]:
    """A script nothing mentions is never run."""
    everything = "\n".join([*(s["body"] for s in skills.values()), *texts])
    return [f"script no skill mentions: {s['path']}" for skill in skills.values() for s in skill["scripts"]
            if not Path(s["path"]).name.startswith(("test_", "_")) and Path(s["path"]).stem not in everything]


def similar_pairs(skills: dict) -> list[str]:
    """Two skills described in nearly the same words compete for every request."""
    bags = {name: set(words(s["description"])) for name, s in skills.items()}
    return [f"descriptions nearly the same: {a}, {b}" for a, b in combinations(sorted(bags), 2)
            if len(bags[a]) >= 4 and len(bags[a] & bags[b]) / len(bags[a] | bags[b]) >= 0.7]
