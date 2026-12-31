"""Which skill does a request mean?

One ranking: Okapi BM25 over each skill's weighted words, plus a small prior for skills with example requests,
plus a bounded nudge from recorded outcomes. Standard library only.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

FILLER = frozenset("""a an and are as at be been but by can could did do does for from get give has have how i if in
into is it its just let me my need not now of on one or our please should so some that the their them then there
these they thing this to too us use used using want was we what when where which who why will with would you your
skill agent
about above after already also always am any anything because before being below best better between both came come
dont doesnt didnt cant isnt arent wasnt each else even ever every few fine first gonna good great hello her here hey hi
him his hmm ill im into ive last later lets like little lot lots many maybe more most much never nice no nope nothing oh
ok okay old once only other others over own please quite rather really rest right said same saw seem seems she since
something soon still such sure than thanks thats through too under until up upon very wanna wants way well went were
while without wrong yeah yes yet actually basically believe big bit guess pretty simple simply
de del la las los el en que por para una uno con como esta este du le les une dans pour avec est sont da do dos das em um uma
der das und ist ein eine fur mit nicht di che il
के का की को में से है हैं और यह पर कृपया и в на не что это как для с по
""".split())  # little words, accents off; in a language not listed here they count as if they said something
# How much one occurrence counts, by where it appears. Example requests are the closest thing to what a user types.
WEIGHTS = {"examples": 5.0, "name": 3.0, "description": 2.0, "headings": 1.0, "scripts": 0.5, "body": 0.08}
SATURATION = 1.4    # BM25 k1: how quickly repeats of a word stop counting
LENGTH_NORM = 0.55  # BM25 b: how much long skills are discounted
EXAMPLE_PRIOR = 0.3
OUTCOME_LIMIT = 3.0
NEARBY = 1.5
ALIKE = 2             # words two requests must share; on one shared word, rewards sent held-out prompts astray
DOUBT = 0.2
DETOUR = 0.5         # a skill passed over is weaker evidence than a skill used
SHARPNESS = 1.0


def root(word: str) -> str:
    """Trim plural and verb endings, so "crashes" meets "crash" and "rendering" meets "render"."""
    for ending, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not word.endswith("ss"):
            return word[: -len(ending)] + keep
    return word


def plain(found: re.Match) -> str:
    """A vowel sign is part of its word, a joiner is nothing, any other sign parts two words."""
    kind = unicodedata.category(found[0])
    return found[0] if kind[0] == "M" else "" if kind == "Cf" else " "


def tokens(text: str) -> list[str]:
    """The words of a text in any script, accents off: people leave them out when they type."""
    if not text.isascii():
        text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))
        text = re.sub(r"[^\x00-\x7f\w\s]", plain, unicodedata.normalize("NFC", text).casefold())
    return [w for w in re.split(r"[\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f\s]+", text.lower()) if w]


# Thai to Khmer, kana, Chinese characters: written with no space between words, so every two neighbours count as one.
UNSPACED = re.compile("([\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+)")


def words(text: str) -> Counter:
    out: Counter = Counter()
    for token in tokens(text):
        for part in [token] if token.isascii() else UNSPACED.split(token):
            if UNSPACED.match(part):
                out.update(a + b for a, b in zip(part, part[1:]))
            elif len(part) > 1 and part not in FILLER:
                out[root(part)] += 1
    return out


def fields(name: str, skill: dict) -> dict[str, str]:
    return {"examples": " ".join(skill["tasks"]), "name": re.sub(r"[-:/]", " ", name), "description": skill["description"],
            "headings": " ".join(s["heading"] for s in skill["sections"]),
            "scripts": " ".join(s["path"] for s in skill["scripts"]),
            # Text moved to reference/ is still what the skill is about.
            "body": " ".join([skill["body"], *(p["text"] for p in skill.get("pages", []))])}


def weigh(name: str, skill: dict) -> Counter:
    """A skill's words, each with its weight. Slow over many skills, so the graph keeps the result."""
    bag: Counter = Counter()
    for field, text in fields(name, skill).items():
        for word, count in words(text).items():
            bag[word] += WEIGHTS[field] * count
    return bag


class Router:
    def __init__(self, graph: dict):
        self.outcomes = graph.get("outcomes", [])
        self.home = {name: skill.get("repo", "") for name, skill in graph["skills"].items()}
        self.examples = {name: len(skill["tasks"]) for name, skill in graph["skills"].items()}
        self.bags = {name: Counter(skill["bag"]) if "bag" in skill else weigh(name, skill)
                     for name, skill in graph["skills"].items()}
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
        """What rewards say about this skill for requests like this one: the mean of a Beta posterior, centred on 0.

        Each past result counts by how alike the requests are. DOUBT is the weight of the prior: with little evidence
        the answer stays near 0, and repeats approach the limit instead of adding up without end.
        """
        won = lost = 0.0
        for row in self.outcomes:
            seen = set(row["words"])
            if row["skill"] == name and len(asked & seen) >= ALIKE:
                weight = abs(row["value"]) * len(asked & seen) / len(asked | seen)
                if row["value"] > 0:
                    won += weight
                else:
                    lost += DETOUR * weight
        return OUTCOME_LIMIT * (won - lost) / (won + lost + DOUBT)

    def rank(self, query: str, near: str = "") -> dict[str, float]:
        """Every skill with its share of belief, best first. Skills of the submodule being worked in (`near`) lead."""
        asked = set(words(query))
        scores = {name: value + EXAMPLE_PRIOR * math.log1p(self.examples[name]) + self.outcome(name, asked)
                  + (NEARBY if near and value and self.home[name] == near else 0.0)
                  for name, value in self.lexical(query).items()}
        if not scores:
            return {}
        best = max(scores.values())
        odds = {name: math.exp(SHARPNESS * (value - best)) for name, value in scores.items()}
        total = sum(odds.values())
        return {name: odds[name] / total for name in sorted(odds, key=lambda n: -odds[n])}
