"""Which skill does a request mean?

One ranking: Okapi BM25 over each skill's weighted words, plus a small prior for skills with example requests,
plus a bounded nudge from recorded outcomes. Standard library only.
"""
from __future__ import annotations

import math
import re
from collections import Counter

FILLER = frozenset("""a an and are as at be been but by can could did do does for from get give has have how i if in
into is it its just let me my need not now of on one or our please should so some that the their them then there
these they thing this to too us use used using want was we what when where which who why will with would you your
skill agent""".split())
# How much one occurrence counts, by where it appears. Example requests are the closest thing to what a user types.
WEIGHTS = {"examples": 5.0, "name": 3.0, "description": 2.0, "headings": 1.0, "scripts": 0.5, "body": 0.08}
SATURATION = 1.4    # BM25 k1: how quickly repeats of a word stop counting
LENGTH_NORM = 0.55  # BM25 b: how much long skills are discounted
EXAMPLE_PRIOR = 0.3
OUTCOME_LIMIT = 1.5
SHARPNESS = 1.0


def root(word: str) -> str:
    """Trim plural and verb endings, so "crashes" meets "crash" and "rendering" meets "render"."""
    for ending, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not word.endswith("ss"):
            return word[: -len(ending)] + keep
    return word


def words(text: str) -> Counter:
    return Counter(root(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1 and w not in FILLER)


def fields(name: str, skill: dict) -> dict[str, str]:
    return {"examples": " ".join(skill["tasks"]), "name": name.replace("-", " "), "description": skill["description"],
            "headings": " ".join(s["heading"] for s in skill["sections"]),
            "scripts": " ".join(s["path"] for s in skill["scripts"]), "body": skill["body"]}


class Router:
    def __init__(self, graph: dict):
        self.outcomes = graph.get("outcomes", [])
        self.examples = {name: len(skill["tasks"]) for name, skill in graph["skills"].items()}
        self.bags: dict[str, Counter] = {}
        for name, skill in graph["skills"].items():
            bag: Counter = Counter()
            for field, text in fields(name, skill).items():
                for word, count in words(text).items():
                    bag[word] += WEIGHTS[field] * count
            self.bags[name] = bag
        self.length = {name: sum(bag.values()) for name, bag in self.bags.items()}
        self.average = sum(self.length.values()) / max(len(self.length), 1) or 1.0
        self.spread = Counter(word for bag in self.bags.values() for word in bag)

    def lexical(self, query: str) -> dict[str, float]:
        """BM25 score of every skill for the query's words; 0 means nothing in common."""
        asked, total = words(query), len(self.bags)
        scores = {}
        for name, bag in self.bags.items():
            norm = SATURATION * (1 - LENGTH_NORM + LENGTH_NORM * self.length[name] / self.average)
            scores[name] = sum(
                math.log(1 + (total - self.spread[w] + 0.5) / (self.spread[w] + 0.5))
                * bag[w] * (SATURATION + 1) / (bag[w] + norm)
                for w in asked if w in bag)
        return scores

    def outcome(self, name: str, asked: set[str]) -> float:
        """Past results for this skill, counted only as far as the old request resembles the new one."""
        total = 0.0
        for row in self.outcomes:
            if row["skill"] == name and (seen := set(row["words"])):
                total += row["value"] * len(asked & seen) / len(asked | seen)
        return max(-OUTCOME_LIMIT, min(OUTCOME_LIMIT, total))

    def rank(self, query: str) -> dict[str, float]:
        """Every skill with its share of belief, best first."""
        asked = set(words(query))
        scores = {name: value + EXAMPLE_PRIOR * math.log1p(self.examples[name]) + self.outcome(name, asked)
                  for name, value in self.lexical(query).items()}
        if not scores:
            return {}
        best = max(scores.values())
        odds = {name: math.exp(SHARPNESS * (value - best)) for name, value in scores.items()}
        total = sum(odds.values())
        return {name: odds[name] / total for name in sorted(odds, key=lambda n: -odds[n])}
