"""Skill or memory? A skill says how to do something and holds every time it is done. A memory says what happened, what was
decided or how things stand: true on a day.

Every project keeps its notes its own way, so the usual names are only a start: config.json's memory_files says where this one
has them, written by an agent that looked (architect's layout). Patterns, made on English text, only set what is read first:
the agent judges, for no pattern can: "Never on a Friday (lead, 2026-01-05)" is a rule with its source. A verdict holds
until the text changes, so nothing is read twice.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePath

import shared

DAY = r"20\d\d-\d\d-\d\d"
FRONT = re.compile(r"\A\ufeff?---\n.*?\n---\n", re.S)
ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# What a line begins with when it tells the reader to do something.
DO = re.compile(r"(?:(?:then|first|always|never|only|do not|don't|if|when|before|after|to)\b[^.;]*?,? )?"
                r"(?:add|append|apply|ask|avoid|build|call|change|check|choose|clone|collect|compare|copy|create|delete|drop|edit|ensure|extract|"
                r"filter|find|fix|follow|generate|insert|install|keep|list|look|make|move|never|open|pass|pick|preview|put|read|rebuild|refresh|"
                r"remove|rename|replace|report|reset|restart|run|save|scan|send|set|show|skip|start|stop|test|treat|update|use|validate|verify|"
                r"wait|write)\b", re.I)
RULE = re.compile(r"\b(?:must|never|always|do not|don't)\b", re.I)
WAS = re.compile(r"\b(?:was|were|had|did|didn't|went|found|fixed|failed|tried|decided|rejected|approved|removed|reverted|retired|shipped|"
                 r"deployed|merged|landed|said|told|asked|wanted|chose|agreed|finished|confirmed|dropped|moved|built|measured|installed)\b", re.I)
STANDS = re.compile(r"\b(?:as of|so far|not (?:yet )?(?:built|done|deployed|started|reproduced)|in progress|still (?:open|pending)|superseded|"
                    r"no longer|for now|last session|this session|when resuming)\b", re.I)
# Titles of something that stood, or happened, once.
ENDED = re.compile(r"\b(?:superseded|supersedes|obsolete|changelog)\b|^historical(?:\s*[^\w\s]|$)", re.I)
ONCE = re.compile(r"\b(?:status|history|observations?|incidents?|in progress|so far|current state|what happened|when resuming)\b", re.I)
# Titles of what is to be done again.
AGAIN = re.compile(r"\b(?:rules? to reuse|reusable|re-?use|guard ?rails|standing rules?|fix pattern|how to|how it (?:could|should) be done|"
                   r"in (?:the )?future|next time|check ?list|run ?book|run order|workflow|procedure|steps)\b|^rules?$", re.I)
WHOLE, OPENING = "(whole file)", "(opening)"  # titles of text that has no level 2 heading
PLACES: list[re.Pattern] = []  # where this project says it keeps memories, seen from its main folder
KEPT = re.compile(r"(?:^|[-_])memor(?:y|ies)$", re.I)


def place(pattern: str) -> re.Pattern:
    """A pattern as in .gitignore: * stays in one folder, ** does not. Only text is compared: this runs in every hook."""
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(parts.get(p) or re.escape(p) for p in re.split(r"(\*\*/|\*\*|\*|\?)", pattern)))


def declare(patterns: list[str]) -> None:
    PLACES[:] = [place(pattern.removeprefix("./")) for pattern in patterns]


def declared(file: str) -> bool:
    return any(known.fullmatch(file) for known in PLACES)


def is_memory(file: str) -> bool:
    """By place: what the project declared, else memories/, memory/, crew/critic-memory/, memory.md, story_memory.md."""
    path = PurePath(file)
    return declared(file) or any(KEPT.search(part) for part in (*path.parts[:-1], path.stem))


def sections(text: str) -> list[tuple[str, str]]:
    """(title, text) of each part under a level 2 heading, and of what stands before or without one, so that nothing is left out
    unseen. A heading inside code is code."""
    out, fence = [(OPENING, [])], ""
    for line in FRONT.sub("", text.replace("\r\n", "\n")).split("\n"):
        if mark := re.match(r"\s*(`{3,}|~{3,})", line):
            fence = "" if fence and mark[1].startswith(fence) else fence or mark[1]
        elif not fence and (head := re.match(r"## +(.+?)\s*$", line)):
            out.append((head[1], []))
            continue
        out[-1][1].append(line)
    if len(out) == 1:
        out = [(WHOLE, out[0][1])]
    parts: dict[str, str] = {}
    for title, lines in out:
        body, name, again = "\n".join(lines), title, 1
        if title in {OPENING, WHOLE} and not re.search(r"^(?!#)[ \t]*\S", body, re.M):
            continue
        while name in parts:  # each part is judged by its name, so two of the same name are told apart
            again += 1
            name = f"{title} ({again})"
        parts[name] = body
    return list(parts.items())


def units(text: str) -> list[str]:
    """Each list item, table row or paragraph as one line, without marks and code blocks."""
    out: list[str] = []
    fresh = True
    for line in re.sub(r"^\s*(`{3,}|~{3,}).*?^\s*\1`*\s*$", "", text, flags=re.M | re.S).split("\n"):
        if not line.strip() or line.startswith("#"):
            fresh = True
        elif fresh or ITEM.match(line) or line.lstrip().startswith("|"):
            out.append(ITEM.sub("", line).strip("| "))
            fresh = False
        else:
            out[-1] += f" {line.strip()}"
    return [re.sub(r"\*\*|__", "", unit) for unit in out if re.search(r"\w", unit)]


def tells(unit: str) -> bool:
    return bool(DO.match(unit) or RULE.search(unit))


def records(unit: str) -> bool:
    """Says what was so on some day, and asks for nothing. Code and quotes are its subject, not its voice."""
    prose = re.sub(r"`[^`]*`|\"[^\"]*\"", " ", unit)
    signs = len(WAS.findall(prose)) + 2 * bool(STANDS.search(prose)) + bool(re.search(DAY, prose))
    return signs >= 2 and not tells(unit)


def only_links(text: str) -> bool:
    """A skill that points at a memory is how it should be: every sentence but a short one holds the link."""
    link = re.compile(r"\]\([^)]+\.md\)|`[^`]+\.md`")
    rest = [said for said in re.split(r"(?<=[.!?])\s+", text.strip()) if not link.search(said)]
    return bool(link.search(text)) and len(" ".join(rest)) < 40


def memory_in_skill(title: str, text: str) -> int:
    """2 likely, 1 worth reading, 0 no sign."""
    if only_links(text):
        return 0
    found = units(text)
    dated = sum(bool(re.match(rf"[\[(]?{DAY}", unit)) for unit in found)
    past = sum(map(records, found))
    if (ENDED.search(title) or dated >= 2 or (dated and dated * 2 >= len(found)) or (past >= 3 and past * 2 >= len(found))
            or (ONCE.search(title) and (re.search(DAY, title) or dated or past))):
        return 2
    return int(bool(past or dated))


def skill_in_memory(title: str, text: str) -> int:
    if only_links(text):
        return 0
    told = sum(map(tells, units(text)))
    if AGAIN.search(title) and not re.search(DAY, title) and told:
        return 2
    return int(told >= 3)


def memory_files(folder: Path, root: Path | None = None) -> list[Path]:
    """What a skill remembers: memories/ at any depth, memory.md and the like. A skill inside this one keeps its own."""
    out = []
    for top, inner, names in os.walk(folder):
        here = Path(top)
        if here != folder and "SKILL.md" in names:
            inner.clear()
            continue
        inner[:] = sorted(d for d in inner if d not in {".venv", "node_modules", "__pycache__", ".git"})
        out += [here / n for n in sorted(names) if n.endswith(".md") and n != "README.md"
                and (is_memory((here / n).relative_to(folder).as_posix())
                     or (root and (here / n).is_relative_to(root) and declared((here / n).relative_to(root).as_posix())))]
    return out


def stamp(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:10]


def candidates(files: list[tuple[str, str]], verdicts: dict) -> list[dict]:
    """The parts nobody judged to be in the right place, surest first; "sure" is 3 where one was judged to be moved, and 0
    where no pattern matched, which proves nothing. files: (shown path, text)."""
    out = []
    for file, text in files:
        kept = "memory" if is_memory(file) else "skill"
        for title, body in sections(text):
            sure = (skill_in_memory if kept == "memory" else memory_in_skill)(title, body)
            judged = verdicts.get(f"{file}#{title}", {})
            judged = judged.get("is", "") if judged.get("of") == stamp(body) else ""
            if judged == kept or only_links(body):
                continue
            out.append({"file": file, "title": title, "kept": kept, "judged": judged, "sure": 3 if judged else sure,
                        "signs": [u[:160] for u in units(body) if (tells if kept == "memory" else records)(u)][:3]})
    return sorted(out, key=lambda row: -row["sure"])


def judge(store: Path, file: str, text: str, title: str, verdict: str, by: str) -> str:
    body = dict(sections(text)).get(title)
    if body is None:
        raise SystemExit(f"no section {title!r} in {file}; have: {[t for t, _ in sections(text)]}")
    shared.save(store, shared.load(store) | {f"{file}#{title}": {"is": verdict, "of": stamp(body), "by": by}}, sort=True)
    kept = "memory" if is_memory(file) else "skill"
    return f"{file} {title!r}: {verdict}, " + ("in the right place" if verdict == kept else "to be moved")


def findings(rows: list[dict]) -> list[str]:
    """One line per file, by heading and not by line number: a verdict on the finding must outlive an edit above it."""
    said: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        if row["sure"] >= 2:
            said.setdefault((row["file"], row["kept"]), []).append(row["title"][:60])
    texts = {"skill": "a memory inside a skill", "memory": "instructions that only a memory holds"}
    return [f"{texts[kept]}: {file}: {'; '.join(titles)}" for (file, kept), titles in said.items()]
