"""Learning at each stop: what this session taught that no skill holds yet.

Detection is plain counting; the writing is the agent's, who knows the project. Each thing is asked for once, at most one
per stop, so skills grow a little at a time and only from evidence.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import repos
import sg

BIG = 15_000
REPEATS, SESSIONS = 8, 3
HEAVY = 150_000  # tokens sent with one call
DAY = 86_400


def state(path: Path) -> dict:
    return {"counts": {}, "asked": []} | (json.loads(sg.read(path)) if path.is_file() else {})


def where(texts: list[str]) -> str:
    """The option that files a lesson or skill with the submodule it came from."""
    repo = repos.busiest(texts, list(sg.INNER), sg.ROOT)
    return f" --repo {repo}" if repo else ""


def candidates(graph: dict, transcript: Path, memory: dict) -> list[tuple[str, str]]:
    """(key, what to ask the agent), most valuable first."""
    session, history = transcript.stem, sg.turns(transcript)
    out = []
    # A correction is worth most: it is the mistake that will otherwise happen again.
    pushed = [said[:120] for _, said in sg.corrections(history)]
    if pushed:
        # Keyed by the latest one: a later correction is asked about again, the same one never twice.
        out.append((f"pushback:{session}:{sg.fingerprint(pushed[-1])[:6]}", "The user corrected you this session: " + " | ".join(f'"{p}"' for p in pushed[-3:])
                    + f'. For each real mistake run: sg.py learn "<what went wrong>" "<rule>" [--skill <name>]{where(repos.calls(transcript))} '
                    "[--when <regex on the command> [--block]] (--block only asks the user). If you had misread their words: "
                    'sg.py user means "<their words>" "<what they meant>". Only if a check just now showed that they were the '
                    'one mistaken: sg.py user mixup "<claim>" "<what was true>" "<how to check>".'))
    # Counts are cumulative per session, so a later stop replaces this session's number, never adds to it.
    here: dict[str, int] = {}
    typed: dict[str, list[str]] = {}
    for turn in history:
        for call in turn["calls"]:
            shape = sg.command_shape(call["command"])
            if len(shape) > 8 and not sg.TRIVIAL.match(shape):
                here[shape] = here.get(shape, 0) + 1
                typed.setdefault(shape, []).append(call["command"])
    for shape, count in here.items():
        memory["counts"].setdefault(shape, {})[session] = count
    known = "\n".join(skill["body"] for skill in graph["skills"].values())
    ripe = sorted(((sum(by.values()), shape) for shape, by in memory["counts"].items()
                   if len(by) >= SESSIONS and sum(by.values()) >= REPEATS and shape not in known), reverse=True)
    for total, shape in ripe:
        out.append((f"skill:{shape}", f"`{shape}` has been run {total} times over {len(memory['counts'][shape])} sessions and "
                    "no skill explains it. Add it to the skill that owns that work, or create one with: sg.py new <name> "
                    f'"<what>" "<asked as>"{where(typed.get(shape, []))}. Keep it short: the command, when to use it, the trap. '
                    "What holds every time goes in the skill; what happened once goes in its memories/, with a link."))
    opened = {s for turn in history for s in turn["skills"]}
    for name in sorted(opened & set(graph["skills"])):
        size = len(graph["skills"][name]["body"])
        if size > BIG:
            out.append((f"bloat:{name}", f"Skill {name} is {size:,} characters and was loaded this session. Preview what "
                        "could move out with: architect_skills.py purge. Show the user; --apply only if they agree."))
    return [(key, ask) for key, ask in out if key not in memory["asked"]]


def context_size(transcript: Path) -> int:
    """Tokens sent with the session's latest model call."""
    size = 0
    for line in transcript.open(encoding="utf-8", errors="replace"):
        if '"usage"' in line and '"isSidechain":true' not in line:
            used = (json.loads(line).get("message") or {}).get("usage") or {}
            size = sum(used.get(k) or 0 for k in
                       ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")) or size
    return size


def refresh_report(report: Path) -> None:
    """Rebuild the token report once a day, in the background: it reads a week of transcripts."""
    if report.is_file() and time.time() - report.stat().st_mtime < DAY:
        return
    report.touch()  # claims today's run, so the next stop does not start another
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([sys.executable, str(Path(sg.__file__)), "usage"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **quiet)


def warning(event: dict, path: Path, report: Path) -> str:
    """Shown to the user, not the agent, once per session."""
    transcript = Path(event.get("transcript_path", ""))
    if not transcript.is_file():
        return ""
    memory, key = state(path), f"heavy:{transcript.stem}"
    size = 0 if key in memory["asked"] else context_size(transcript)
    if size < HEAVY:
        return ""
    memory["asked"].append(key)
    path.write_text(json.dumps(memory), encoding="utf-8")
    return (f"This session now sends about {size:,} tokens with every call. For a new task start a new session, "
            f"or /compact. Token report: {sg.rel(report)}")


def stop(event: dict, graph: dict, path: Path) -> str:
    """The one thing to ask for now, or nothing."""
    transcript = Path(event.get("transcript_path", ""))
    # stop_hook_active: this stop follows our own request, asking again would loop.
    if event.get("stop_hook_active") or not transcript.is_file():
        return ""
    memory = state(path)
    found = candidates(graph, transcript, memory)
    if found:
        memory["asked"].append(found[0][0])
    path.write_text(json.dumps(memory), encoding="utf-8")
    return f"skillgraph, before you finish: {found[0][1]}" if found else ""
