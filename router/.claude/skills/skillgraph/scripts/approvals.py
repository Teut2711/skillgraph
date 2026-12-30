"""From a repeated mistake to a check that refuses it: the agent proposes, only the user approves.

A note that was already there did not stop the second time, so a repeat asks for a check in place of another note.
Until the user types /skillgraph approve, a proposed rule only reminds.
"""
from __future__ import annotations

import re
from datetime import date

import sg
import shared

REPEATS = sg.DATA / "repeats.json"  # mistake id -> the other days it happened; in git, like the mistakes
ALIKE, SHARED = 0.4, 4              # share of the shorter one's words, and how many at least
SHELLS = {"Bash", "PowerShell"}
BROAD = 0.02                        # of all past commands


def repeats() -> dict[str, list[str]]:
    return shared.load(REPEATS)


def save(kept: dict[str, list[str]]) -> None:
    shared.save(REPEATS, kept, sort=True)


def rename(old: str, new: str) -> None:
    kept = repeats()
    if days := kept.pop(old, None):
        save(kept | ({new: days} if new else {}))


def mistakes() -> dict[str, str]:
    lines = (row[2:] for file in sg.kept("mistakes.md") for row in sg.read(file).splitlines() if row.startswith("- "))
    return {sg.fingerprint(text)[:6]: text for text in lines}


def earlier(text: str) -> str:
    """The most alike earlier mistake, as a question for the agent: shared words show the subject, not the same mistake."""
    asked, best = set(sg.words(text)), (0.0, "", "")
    for key, old in mistakes().items():
        seen = set(sg.words(old[10:]))
        shared = len(asked & seen)
        if shared >= SHARED and shared / min(len(asked), len(seen)) >= ALIKE:
            best = max(best, (shared / min(len(asked), len(seen)), key, old))
    return (f"looks like {best[1]}: {best[2][:200]}\nThe same mistake again? Then run: sg.py again {best[1]}") if best[1] else ""


def preview(when: str, tools: list[str]) -> str:
    """What the rule would have refused, so the user approves with their eyes open."""
    if not SHELLS & set(tools):
        return f"no preview: past {', '.join(tools)} calls are not looked at"
    history = sg.shell_history()
    hits = [(session, command) for session, command, _ in history if re.search(when, command, re.I)]
    said = f"would have refused {len(hits)} of {len(history)} past commands, in {len({s for s, _ in hits})} sessions"
    if len(hits) > max(20, BROAD * len(history)):
        said += " (BROAD: it will get in the way)"
    examples = list(dict.fromkeys(sg.one_line(command)[:90] for _, command in reversed(hits)))[:3]
    return said + "".join(f"\n      {example}" for example in examples)


def propose(when: str, say: str, tools: list[str]) -> str:
    name = sg.add_rule(when, say, tools, preview(when, tools))
    return f"rule {name} reminds for now, and waits for the user.\n{waiting(name)}\nTell the user what it refuses and to type: /skillgraph approve {name}"


def again(key: str, when: str, tools: list[str]) -> str:
    known = mistakes()
    if key not in known:
        raise SystemExit(f"no recorded mistake {key}")
    for needed in (REPEATS, *([sg.RULES] if when else [])):  # all of it or nothing
        shared.writable(needed)
    kept = repeats()
    kept[key] = sorted({*kept.get(key, []), date.today().isoformat()})
    save(kept)
    said = f"{key} happened {len(kept[key]) + 1} times. The note did not stop it."
    if when:
        return f"{said}\n{propose(when, known[key].partition(' Rule: ')[2] or known[key][11:], tools)}"
    return (f'{said} Make it a check. If a pattern in a tool call shows it: sg.py again {key} --when "<regex>" [--tools Bash Write]. '
            "If not, put a test in the script or skill that owns the work. If neither can see it, tell the user so.")


def waiting(only: str = "") -> str:
    rows = [r for r in sg.rules() if r.get("waits") and only in ("", r["id"])]
    return "\n".join(f"  {r['id']}  refuses: {r['when']}  ({', '.join(r.get('tools', ['every tool']))})\n      says: {r['say']}\n      {r['waits']}"
                     + (f"\n      proposed by {r['by']}" if r.get("by") else "")
                     for r in rows)


def judge(verb: str, name: str) -> str:
    """The user's typed word. There is no command for this: an agent must not approve its own rule."""
    if not name:
        listed = waiting()
        return f"Rules waiting for you:\n{listed}\nType: /skillgraph approve <name>, or reject <name>" if listed else "No rule is waiting."
    kept = sg.rules()
    rule = next((r for r in kept if r["id"] == name), None)
    if rule is None:
        return f"No rule {name}. /skillgraph approve lists those waiting."
    rule.pop("waits", None)
    if verb == "approve":
        rule |= {"block": True, "approved": date.today().isoformat(), "approved_by": shared.me(sg.ROOT)}
    else:
        rule.pop("block", None)
        rule.pop("approved", None)
        rule.pop("approved_by", None)
    sg.save_rules(kept)
    sg.remember("verdict", f"rule {name} {verb}")
    if verb == "approve":
        return f"{name} now refuses: {rule['when']}\nUndo: /skillgraph reject {name}"
    return f"{name} refuses nothing. It still reminds, once a session."
