"""What the user means by their words, and what they have mixed up before. Local to this machine, never in git.

Kept apart from the mistakes on purpose: this is about a person. Only the Claude Code prompt hook shows it; the brief,
the graph, `sg.py state` and opencode never carry it. The user sees and changes it with /skillgraph me or the dashboard.
"""
from __future__ import annotations

import json
import re
from datetime import date

import sg

FILE = sg.DATA / "about-user.jsonl"
FIELDS = {"means": ("said", "meaning"), "mixup": ("claim", "truth", "check")}
SHARE, NEED = 0.5, 2  # a mix-up is told when a request holds half of the claim's words, two at least

# Moments where agents go wrong with people, each told once a session. Kept narrow: tried on 3,300 real prompts, the wider
# pattern the Stop hook uses fired mostly on plain questions.
ANNOYED = (r"\b(i|we) (already )?(said|told)\b|\bhow many times\b|\bagain and again\b|\bstill (not|the same|broken|wrong)\b"
           r"|\b(you|u) (didnt|didn't|did not|forgot|missed|broke|are wrong|keep)\b|\b(that|this|it)('?s| is) (wrong|not (true|right|what))\b"
           r"|\bnot working\b|\bgalat (hai|kiya)\b|\bphir se\b|\bkitni baar\b")
STATED = (r"\balready (\w+ed|done|there|exists?|live|sent)\b|\b(isn'?t|is|aren'?t|are) (not )?(this|that|it|these|they|both) (the )?same\b"
          r"|\b(it|that|this)('?s| is) the same\b|\bno changes? needed\b|\bnothing changed\b|\bho (gaya|chuka)\b")
NARROWED = r"\b(you|u|then) just (need|test|do|see|check|fix|give|use)\b|^just (test|do|check|fix|give)\b|\bnothing else\b|\bleave the rest\b"
CUES = tuple((re.compile(cue, re.I), say) for cue, say in (
    (ANNOYED, "They push back. Whose mistake is it? Check the facts they state now, before you agree or argue. Yours: fix it, "
     "and learn it. Theirs: say so kindly in two lines, what they said beside what the check shows, then go on with what "
     "they need, and keep it with sg.py user mixup. No check possible: say that, blame nobody."),
    (STATED, "They state how things are now. Look before you build on it; if it differs, show both side by side."),
    (NARROWED, "They narrowed the task. Do that part alone; offer anything wider in one line, do not start it."),
))


def rows() -> list[dict]:
    return [json.loads(line) for line in sg.read(FILE).splitlines() if line.strip()] if FILE.is_file() else []


def save(kept: list[dict]) -> None:
    FILE.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in kept), encoding="utf-8", newline="\n")


def add(kind: str, given: list[str]) -> str:
    fields = FIELDS[kind]
    if len(given) != len(fields):
        raise SystemExit(f"user {kind} takes {len(fields)} texts: " + " ".join(f'"<{name}>"' for name in fields))
    said = dict(zip(fields, map(sg.one_line, given), strict=True))
    row = {"id": sg.fingerprint(kind + said[fields[0]].lower())[:6], "kind": kind, "date": date.today().isoformat()} | said
    # The same words again replace what was kept: the newest meaning is the right one.
    save([*(old for old in rows() if old["id"] != row["id"]), row])
    return f"kept {row['id']}; the user sees and removes these with /skillgraph me"


def forget(key: str) -> str:
    kept = rows()
    left = [row for row in kept if row["id"] != key]
    if len(left) == len(kept):
        return f"Nothing kept under {key}. /skillgraph me lists the ids."
    save(left)
    return f"Forgotten: {key}"


def run(kind: str, given: list[str]) -> str:
    """The commands. `list` is for the dashboard, which runs on this machine too."""
    if kind == "list":
        return json.dumps(rows(), ensure_ascii=False)
    return forget(" ".join(given)) if kind == "forget" else add(kind, given)


def line(row: dict) -> str:
    if row["kind"] == "means":
        return f'"{row["said"]}" means: {row["meaning"]}'
    return f'mixed up before: "{row["claim"]}"; it was: {row["truth"]}. Check: {row["check"]}'


def relevant(prompt: str) -> list[str]:
    typed, asked = sg.one_line(prompt), set(sg.words(prompt))
    out = [f"user  {say}" for cue, say in CUES if cue.search(typed)]
    for row in rows():
        if row["kind"] == "means":
            fits = re.search(rf"(?<!\w){re.escape(row['said'])}(?!\w)", typed, re.I)
        else:
            claim = set(sg.words(row["claim"]))
            fits = len(asked & claim) >= max(NEED, SHARE * len(claim))
        if fits:
            out.append(f"user  {line(row)}" + (". They may be right this time: look first, then say" if row["kind"] == "mixup" else ""))
    return out


def listing() -> str:
    kept = rows()
    if not kept:
        return "Nothing is kept about you."
    return "\n".join(["Kept about you, on this machine only:", *(f"  {row['id']}  {line(row)}" for row in kept),
                      "Remove one: /skillgraph me forget <id>"])
