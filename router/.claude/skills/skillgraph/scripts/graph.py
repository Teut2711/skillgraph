"""How skills are wired to each other: similarity edges, built once, and activation that spreads along them."""
from __future__ import annotations

import re
from pathlib import Path

from router import words

WEIGHTS = {"notes": 0.40, "scripts": 0.25, "keywords": 0.20, "link": 0.15}
FLOOR = 0.08          # an edge exists above this similarity
LINKED = 0.6          # an explicit link is at least this strong
NEIGHBOURS = 8
DEPTH, DECAY, LIT = 2, 0.5, 0.06


def overlap(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def features(name: str, skill: dict) -> dict[str, set]:
    text = " ".join([name.replace("-", " "), skill["description"], *(s["heading"] for s in skill["sections"])])
    body = skill["body"]
    return {"notes": set(re.findall(r"[\w-]+\.md\b", body)) - {"SKILL.md", "README.md"},
            "scripts": {Path(s["path"]).name for s in skill["scripts"]}, "keywords": set(words(text))}


def edges(skills: dict[str, dict]) -> dict[str, list[tuple[str, float, str]]]:
    """node -> its strongest neighbours, each with the reason, so a suggestion can say why."""
    known = {name: features(name, skill) for name, skill in skills.items()}
    links = {name: {other for other in skills if other != name and len(other) > 4
                    and re.search(rf"(`|/){re.escape(other)}(`|/SKILL\.md)", skill["body"])}
             for name, skill in skills.items()}
    out: dict[str, list[tuple[str, float, str]]] = {}
    for a in skills:
        scored = []
        for b in skills:
            if a == b:
                continue
            shared = {key: overlap(known[a][key], known[b][key]) for key in ("notes", "scripts", "keywords")}
            linked = b in links[a] or a in links[b]
            score = sum(WEIGHTS[key] * value for key, value in shared.items()) + WEIGHTS["link"] * linked
            if score < FLOOR:
                continue
            why = [f"shared {key}" for key in ("notes", "scripts") if shared[key]] + (["linked"] if linked else [])
            scored.append((b, max(score, LINKED) if linked else score, ", ".join(why) or "shared words"))
        out[a] = sorted(scored, key=lambda e: (-e[1], e[0]))[:NEIGHBOURS]
    return out


def activate(seeds: list[str], wired: dict) -> list[tuple[str, float, str]]:
    """Spreading activation: what lights up from the seed skills, strongest first, seeds left out."""
    strength = {seed: 1.0 for seed in seeds}
    reason: dict[str, str] = {}
    frontier = list(seeds)
    for _ in range(DEPTH):
        reached = []
        for node in frontier:
            for other, weight, why in wired.get(node, []):
                value = strength[node] * weight * DECAY
                if value >= LIT and value > strength.get(other, 0.0):
                    strength[other], reason[other] = value, why
                    reached.append(other)
        frontier = reached
    return sorted(((n, strength[n], why) for n, why in reason.items()), key=lambda x: (-x[1], x[0]))
