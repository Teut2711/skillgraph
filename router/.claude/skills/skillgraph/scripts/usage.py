"""Where the tokens go: totals from the local Claude Code transcripts, and what costs context on every call."""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import person
import sg

DAYS = sg.DATA / "days.jsonl"  # one row a day, for the dashboard's trends
KINDS = {"input_tokens": "new input", "cache_creation_input_tokens": "written to cache",
         "cache_read_input_tokens": "re-read from cache", "output_tokens": "output"}


def tokens(characters: int) -> int:
    """Rough size of text in tokens; transcripts give exact numbers only per call."""
    return characters // 4


def text_size(content: str | list | None) -> int:
    """Characters of text; a picture's encoded bytes are not what it costs in tokens, so pictures are left out."""
    if isinstance(content, list):
        return sum(len(part.get("text", "")) for part in content if isinstance(part, dict))
    return len(content or "")


def briefed(row: dict) -> tuple[list[str], int]:
    """The skills a brief put into the context, and its size."""
    held = row.get("attachment") or {}
    if held.get("type") not in {"hook_success", "hook_additional_context"}:
        return [], 0
    text = held.get("content") or held.get("stdout") or ""
    text = "\n".join(map(str, text)) if isinstance(text, list) else str(text)
    return (re.findall(r"^skill ([\w:-]+)", text, re.M), len(text)) if text.startswith("skillgraph (") else ([], 0)


def study(file: Path, since: float) -> dict:
    """One transcript. A reply is stored as several rows repeating one usage block, so count each message id once."""
    calls: dict[str, tuple[str, dict]] = {}
    title, names, outputs, skills = "", {}, Counter(), Counter()
    offers, waiting, last = [], {}, None  # briefs; offered skills not opened yet; the brief before (some are stored twice)
    for line in file.open(encoding="utf-8", errors="replace"):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # the last line of a session still being written
        stamp = row.get("timestamp")
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone() if stamp else None
        offered, size = briefed(row)
        if size and when and when.timestamp() >= since and (offered, size) != last:
            last = (offered, size)
            offers.append({"day": when.date().isoformat(), "size": size, "skills": len(offered), "opened": 0})
            waiting |= {name.split(":")[-1]: offers[-1] for name in offered}
        message = row.get("message")
        if not isinstance(message, dict) or not when or when.timestamp() < since:
            continue
        if message.get("usage"):
            calls[message.get("id", "")] = (when.date().isoformat(), message["usage"])
        content = message.get("content")
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for part in parts:
            if part.get("type") == "tool_use":
                names[part["id"]] = part["name"]
                given = part.get("input", {})
                opened = {str(given.get("skill", "")).split(":")[-1], *re.findall(r"skills[/\\]+([\w-]+)[/\\]", json.dumps(given))}
                for name in opened & waiting.keys():
                    waiting.pop(name)["opened"] += 1
                if part["name"] == "Skill":
                    skills[str(part.get("input", {}).get("skill", "")).split(":")[-1]] += 1
            elif part.get("type") == "tool_result":
                outputs[names.get(part.get("tool_use_id"), "other")] += text_size(part.get("content"))
            elif part.get("type") == "text" and row.get("type") == "user" and not title and not row.get("isMeta"):
                title = " ".join(sg.INJECTED.sub(" ", part["text"]).split())[:70]
    return {"calls": list(calls.values()), "title": title, "outputs": outputs, "skills": skills, "offers": offers}


def asked(file: Path, since: float) -> dict[str, Counter]:
    """Day -> how many things the user asked, and in how many of them they pushed back."""
    out: dict[str, Counter] = {}
    for turn in sg.turns(file):
        when = datetime.fromisoformat(turn["at"].replace("Z", "+00:00")).astimezone() if turn["at"] else None
        if when and when.timestamp() >= since:
            said = [turn["said"], *turn.get("added", [])]
            out.setdefault(when.date().isoformat(), Counter()).update(
                requests=len(said), pushback=sum(bool(re.search(person.ANNOYED, text, re.I)) for text in said))
    return out


def keep(days: dict[str, Counter], since: float) -> None:
    """Add these days to DAYS. Transcripts are deleted after some weeks; the numbers per day are what shows a trend."""
    kept = {row["day"]: row for row in map(json.loads, sg.read(DAYS).splitlines())} if DAYS.is_file() else {}
    first = datetime.fromtimestamp(since).date().isoformat()
    # The first day is only partly inside the period: never let it replace a whole one.
    kept |= {day: {"day": day} | dict(found) for day, found in days.items() if day > first or day not in kept}
    DAYS.write_text("".join(json.dumps(kept[day]) + "\n" for day in sorted(kept)), encoding="utf-8", newline="\n")


def standing(graph: dict) -> list[tuple[int, str]]:
    """Text every session starts with."""
    files = [(sg.ROOT / "CLAUDE.md", "CLAUDE.md"), (Path.home() / ".claude" / "CLAUDE.md", "~/.claude/CLAUDE.md"),
             (sg.TRANSCRIPTS / "memory" / "MEMORY.md", "MEMORY.md")]
    out = [(tokens(len(sg.read(path))), name) for path, name in files if path.is_file()]
    listed = sum(len(name) + len(skill["description"]) for name, skill in graph["skills"].items())
    out.append((tokens(listed), f"names and descriptions of {len(graph['skills'])} skills (the client may shorten them)"))
    return sorted(out, reverse=True)


def table(head: str, rows: list[str]) -> list[str]:
    columns = head.count("|") + 1
    return [f"| {head} |", "|" + "---|" * columns, *(f"| {row} |" for row in rows), ""] if rows else ["none", ""]


def report(graph: dict, days: int) -> str:
    since = time.time() - days * 86400
    sessions: list[dict] = []
    days_kept: dict[str, Counter] = {}
    # A subagent's transcript lives in a folder named after the session that started it.
    for file in [*sg.TRANSCRIPTS.glob("*.jsonl"), *sg.TRANSCRIPTS.glob("*/subagents/**/*.jsonl")]:
        if file.stat().st_mtime >= since and (found := study(file, since))["calls"]:
            sessions.append(found | {"agent": file.parent != sg.TRANSCRIPTS})
            if file.parent == sg.TRANSCRIPTS:
                for day, count in asked(file, since).items():
                    days_kept.setdefault(day, Counter()).update(count)
    total, by_day, day_calls, outputs, skills = Counter(), Counter(), Counter(), Counter(), Counter()
    for session in sessions:
        session["sum"] = Counter()
        for day, used in session["calls"]:
            for kind in KINDS:
                session["sum"][kind] += used.get(kind) or 0
            by_day[day] += sum(used.get(kind) or 0 for kind in KINDS)
            day_calls[day] += 1
        total += session["sum"]
        outputs += session["outputs"]
        skills += session["skills"]
    calls, everything = sum(day_calls.values()), sum(total.values())
    out = [f"# Token usage, last {days} days", "", f"Made {datetime.now():%Y-%m-%d %H:%M} from transcripts on this machine."]
    if not calls:
        return "\n".join([*out, "", "No sessions in this period."])
    sent = everything - total["output_tokens"]
    agents = sum(sum(s["sum"].values()) for s in sessions if s["agent"])
    out += ["", f"- **{everything:,} tokens** in {calls:,} model calls, {sum(not s['agent'] for s in sessions)} sessions",
            f"- Average context sent per call: **{sent // calls:,} tokens**",
            f"- Subagents: {100 * agents / everything:.0f}% of the total", "", "## By kind", ""]
    out += table("kind | tokens | share", [f"{label} | {total[kind]:,} | {100 * total[kind] / everything:.1f}%"
                                           for kind, label in KINDS.items()])
    out += ["Kinds are not billed alike: re-reading from cache costs far less than new input or output.", "", "## By day", ""]
    out += table("day | tokens | calls", [f"{day} | {count:,} | {day_calls[day]:,}" for day, count in sorted(by_day.items())])
    out += ["## Heaviest sessions", ""]
    heavy = sorted(sessions, key=lambda s: -sum(s["sum"].values()))[:8]
    out += table("tokens | calls | started with", [
        f"{sum(s['sum'].values()):,} | {len(s['calls']):,} | {'(subagent) ' if s['agent'] else ''}{s['title'].replace('|', '/')}"
        for s in heavy])
    out += ["## Loaded at the start of every session (estimated)", ""]
    base = standing(graph)
    out += table("tokens | what", [f"{size:,} | {what}" for size, what in base])
    out += ["## Tool output that entered the context (text only, estimated)", ""]
    out += table("tokens | tool", [f"{tokens(size):,} | {name}" for name, size in outputs.most_common(8)])
    loaded = sorted(((n * tokens(len(graph["skills"][name]["body"])), n, name) for name, n in skills.items()
                     if name in graph["skills"]), reverse=True)[:8]
    out += ["## Skills loaded (estimated)", ""]
    out += table("tokens | loads | skill", [f"{size:,} | {n} | {name}" for size, n, name in loaded])
    days_offered: dict[str, Counter] = {}
    for offer in (offer for session in sessions for offer in session["offers"]):
        days_offered.setdefault(offer["day"], Counter()).update({k: v for k, v in offer.items() if k != "day"} | {"briefs": 1})
    for day, count in by_day.items():
        offered = days_offered.get(day, {})
        days_kept.setdefault(day, Counter()).update(tokens=count, calls=day_calls[day], suggested=offered.get("skills", 0),
                                                    opened=offered.get("opened", 0))
    keep(days_kept, since)
    out += ["## Briefs: are the suggested skills opened?", ""]
    out += table("day | briefs | tokens | skills suggested | opened", [
        f"{day} | {c['briefs']} | {tokens(c['size']):,} | {c['skills']} | {c['opened']}" for day, c in sorted(days_offered.items())])
    advice = []
    if base[0][0] > 4000:
        advice.append(f"- `{base[0][1]}` is about {base[0][0]:,} tokens in every call: move detail into skills.")
    if loaded and tokens(sg_big := len(graph["skills"][loaded[0][2]]["body"])) > 3750:
        advice.append(f"- Skill `{loaded[0][2]}` is {sg_big:,} characters: `architect_skills.py purge` previews what can move out.")
    if sent // calls > 100_000:
        advice.append("- Calls carry over 100,000 tokens on average: start a new session per task, or `/compact` earlier.")
    return "\n".join([*out, "## What to change", "", *(advice or ["Nothing stands out."])])
