"""Where do skill files cost the most context, and move one long section out without losing it.

    architect_skills.py report [repo]                           sizes, long descriptions, largest sections
    architect_skills.py dupes [repo]                            paragraphs repeated across skills
    architect_skills.py layout                                  which folders hold text, to learn where memories are kept
    architect_skills.py kinds [repo] [--most 10] [--all]                skill text and memories that may be mixed up, to judge
    architect_skills.py judge <file> --heading "..." --is skill|memory|both   remember the verdict until the text changes
    architect_skills.py purge [repo] [--apply]                  move big reference sections of oversize skills out
    architect_skills.py split <skill> --heading "..." [--apply] move a section to reference/ (dry run without --apply);
                                                                what was so on a day: --to memories
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skillgraph" / "scripts"))
import kinds  # noqa: E402
import shared  # noqa: E402
from sg import INNER, KINDS, ROOT, SETTINGS, home_of, load, misplaced, read, rel, skill_dirs, tokens, tracked, unread_skills  # noqa: E402  (one definition of where skills are)
from state import own  # noqa: E402

BIG_FILE = 15_000
BIG_DESCRIPTION = 400
FOLDERS = 60  # listed by layout
# Sections an agent must always have in front of it are never moved by purge.
KEEP = re.compile(r"must|first|every time|gotcha|pitfall|mistake|important|required|rule|safety|gate|approv|delete|workflow|checklist|never|before|warning|loop", re.I)
DEFINITION = re.compile(r"^ {0,3}\[([^\]\n]+)\]:\s*\S+.*$", re.M)


def skill_pages(repo: str = "") -> dict[str, Path]:
    """Every skill, or those of one repo ("main" is the main folder and the user's own)."""
    pages = {name: folder / "SKILL.md" for name, folder in sorted(skill_dirs().items())}
    return {n: p for n, p in pages.items() if not repo or (home_of(rel(p)) or "main") == repo}


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def listed_blurb(text: str) -> str:
    found = re.search(r"\A---\n.*?^description:[ \t]*(.*?)(?=^\S[^\n]*:|^---)", text, re.M | re.S)
    return " ".join(found.group(1).split()).strip(" >|\"'") if found else ""


def sections_of(text: str) -> list[tuple[str, int, int]]:
    """(heading, first line, line after the section) for level 2 and 3 headings that are not inside a code fence."""
    heads, fence = [], ""
    lines = text.split("\n")
    for number, line in enumerate(lines):
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and not fence:
            fence = mark.group(1)
        elif mark and mark.group(1).startswith(fence):
            fence = ""
        elif not fence and (head := re.match(r"(#{1,3}) +(.+?)\s*$", line)):
            heads.append((len(head.group(1)), head.group(2), number))
    out = []
    for index, (level, title, start) in enumerate(heads):
        end = next((at for other, _, at in heads[index + 1:] if other <= level), len(lines))
        if level > 1:
            out.append((title, start, end))
    return out


def report(repo: str) -> None:
    for name, folder in {"main": ROOT, **INNER}.items():
        for guide in ("CLAUDE.md", "AGENTS.md"):
            if repo in ("", name) and (folder / guide).is_file() and (size := len(text_of(folder / guide))) > BIG_FILE:
                print(f"{rel(folder / guide)} is {size:,} characters, paid on every session: move detail into skills")
    files = {(name, path): text_of(path) for name, path in skill_pages(repo).items()}
    print(f"{len(files)} skills, {sum(map(len, files.values())):,} characters of SKILL.md\n")
    for (name, _), text in sorted(files.items(), key=lambda item: -len(item[1]))[:15]:
        print(f"{len(text):>8,}  {name}")
        if len(text) > BIG_FILE:
            lines = text.split("\n")
            sized = sorted(((len("\n".join(lines[a:b])), title) for title, a, b in sections_of(text)), reverse=True)
            for size, title in sized[:3]:
                print(f"          {size:>7,}  {title}")
    wordy = [(len(listed_blurb(text)), name) for (name, _), text in files.items()]
    wordy = sorted(((n, name) for n, name in wordy if n > BIG_DESCRIPTION), reverse=True)
    print(f"\n{len(wordy)} descriptions over {BIG_DESCRIPTION} characters (every prompt pays for these)")
    for size, name in wordy:
        print(f"{size:>8,}  {name}")
    print("\nSize and place only. Wrong, stale or badly routed text: /skillgraph doctor")


def dupes(repo: str) -> None:
    seen: dict[str, set[str]] = defaultdict(set)
    for name, path in skill_pages(repo).items():
        for block in re.split(r"\n\s*\n", text_of(path)):
            flat = " ".join(block.split())
            if len(flat) >= 200 and not flat.startswith("|"):
                seen[flat.lower()].add(name)
    shared = sorted((item for item in seen.items() if len(item[1]) > 1), key=lambda item: -len(item[0]))
    for block, owners in shared:
        print(f"{', '.join(sorted(owners))}\n    {block[:110]}")
    print(f"\n{len(shared)} repeated paragraphs")


def one_level_down(body: str) -> str:
    """Relative links keep working from reference/, which is one folder deeper."""
    return re.sub(r"(\]\()(?![a-z][a-z0-9+.-]*:|#|/)([^)\s]+)", r"\1../\2", body, flags=re.I)


def split(name: str, heading: str, apply: bool, to: str = "reference") -> None:
    path = skill_pages().get(name)
    if not path:
        sys.exit(f"no skill named {name}")
    raw = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    found = [s for s in sections_of(text) if s[0] == heading]
    if len(found) != 1:
        sys.exit(f"{len(found)} sections called {heading!r}; have: {[s[0] for s in sections_of(text)]}")
    _, start, end = found[0]
    lines = text.split("\n")
    section = "\n".join(lines[start:end]).rstrip()
    # [text][label] needs its definition in the new file too.
    wanted = [m.group(0) for m in DEFINITION.finditer(text)
              if f"[{m.group(1)}]".lower() in section.lower() and m.group(0) not in section]
    body = one_level_down("\n".join([section, *([""] if wanted else []), *wanted])) + "\n"
    slug = "-".join(tokens(heading))[:60].strip("-") or "section"
    if to == "memories" and (day := re.search(kinds.DAY, heading)):  # memories sort by their day
        slug = f"{day[0]}-{slug.replace(day[0], '')}".replace("--", "-").strip("-")
    target = path.parent / to / f"{slug}.md"
    if target.exists():
        sys.exit(f"{target} already exists")
    link = f"[{to}/{slug}.md]({to}/{slug}.md)"
    said = f"Memory of what was so then: {link}. Check that it still is." if to == "memories" else f"Read {link} when this comes up."
    pointer = [lines[start], "", said, ""]
    rest = "\n".join(lines[:start] + pointer + lines[end:])
    print(f"{name}: {heading!r}, {len(body):,} characters to {to}/{slug}.md; "
          f"SKILL.md {len(text):,} -> {len(rest):,}")
    if not apply:
        print("dry run, nothing written (--apply to do it)")
        return
    target.parent.mkdir(exist_ok=True)
    target.write_text(body, encoding="utf-8", newline=newline)
    if text_of(target).replace("\r\n", "\n") != body:
        sys.exit("the moved text did not read back; SKILL.md left as it was")
    path.write_text(rest, encoding="utf-8", newline=newline)


def purge(apply: bool, repo: str) -> None:
    """Oversize skills: move their largest movable sections to reference/ until they fit."""
    for name, path in skill_pages(repo).items():
        left = len(text_of(path))
        if left <= BIG_FILE:
            continue
        lines = text_of(path).split("\n")
        titles = [title for title, _, _ in sections_of(text_of(path))]
        movable = sorted(((len("\n".join(lines[a:b])), title) for title, a, b in sections_of(text_of(path))
                          if not KEEP.search(title) and titles.count(title) == 1), reverse=True)
        moved: list[tuple[int, int]] = []
        for size, title in movable:
            if left <= BIG_FILE or size < 1000:
                break
            start, end = next((a, b) for t, a, b in sections_of("\n".join(lines)) if t == title)
            if any(start < b and end > a for a, b in moved):
                continue  # inside, or holding, one already picked
            moved.append((start, end))
            left -= size
            split(name, title, apply)
        if left > BIG_FILE:
            print(f"{name}: still {left:,} characters; the rest is rules and workflow, edit by hand with the user")


TEST = """Read each part, then judge it. The test: is it so every time this work is done? skill. Was it so on a day, for one case,
or is it what somebody did or decided? memory. A rule that names its source or date is still a rule: skill. Some are both.
  right place, or to move:  judge <file> --heading "<title>" --is skill|memory|both
  then show the user what would move, and only when they agree:
  memory in a skill:        split <skill> --heading "<title>" --to memories --apply
  rule in a memory:         write the rule in the skill, without the case's names and numbers; leave a link to it in the memory
  (whole file), (opening), and titles used twice: split cannot take them, move those by hand
  both:                     the rule stays in the skill, what happened goes to memories/<day>-<name>.md, linked from the rule"""


def layout() -> None:
    """Facts only. What this project calls a memory is for the agent to find out."""
    files = {*tracked("*.md", "*.mdx", "*.txt", "*.rst", "*.mdc")}
    for folder in skill_dirs().values():
        if folder.is_relative_to(ROOT):
            files |= {rel(p) for p in [folder / "SKILL.md", *kinds.memory_files(folder, ROOT)]}
    held: dict[str, list[str]] = defaultdict(list)
    for file in sorted(files):
        held[Path(file).parent.as_posix()].append(file)
    rows = []
    for folder, inside in held.items():
        taken = Counter("memory" if kinds.is_memory(f) else "skill" if Path(f).name == "SKILL.md" else "?" for f in inside)
        rows.append((taken["?"], folder, inside, taken))
    for _, folder, inside, taken in sorted(rows, key=lambda row: (-row[0], row[1]))[:FOLDERS]:
        unknown = [Path(f).name for f in inside if not kinds.is_memory(f) and Path(f).name != "SKILL.md"]
        names = unknown or [Path(f).name for f in inside]
        print(f"{folder}/  {', '.join(f'{n} {kind}' for kind, n in taken.items())}: {', '.join(names[:4])}")
    if len(rows) > FOLDERS:
        print(f"... and {len(rows) - FOLDERS} more folders")
    if elsewhere := unread_skills():
        print(f"\nSKILL.md files in folders that are not read, copies or not: {', '.join(elsewhere)}. Look, then propose skill_roots.")
    for pattern in SETTINGS["memory_files"]:
        if not any(kinds.place(pattern.removeprefix("./")).fullmatch(file) for file in files):
            print(f"\nmemory_files: {pattern!r} matches no text file; patterns start at the main folder")
    print("""
"?" is text that is taken for neither. Open one or two files in each folder that may hold notes on what happened, was decided or
is so for now, whatever they are called and in whatever language. Propose their patterns to the user, then add them to
memory_files in .claude/skills/skillgraph/config.json, for example "docs/journal/*.md" or ".cursor/notes/**/*.md".""")


def list_kinds(repo: str, most: int, everything: bool) -> None:
    """Skill text and memories that may have been mixed up: patterns pick, the agent judges."""
    left = [r for r in misplaced(own(load())) if not repo or (home_of(r["file"]) or "main") == repo]
    rows = left if everything else [r for r in left if r["sure"]]
    for row in rows[:most]:
        asked = "a memory in a skill" if row["kept"] == "skill" else "a rule in a memory"
        sure = f"judged {row['judged']}" if row["judged"] else {2: "likely", 1: "maybe", 0: "no sign"}[row["sure"]]
        print(f"{sure}: {asked}?  {row['file']}  \"{row['title']}\"")
        for sign in row["signs"]:
            print(f"      {sign}")
    unseen = len(left) - len(rows)
    print(f"\n{min(most, len(rows))} of {len(rows)} shown (--most N)" if rows else "No pattern matched.")
    if unseen:
        print(f"{unseen} more parts were not judged and show no sign. That proves nothing, least of all in another language: --all")
    print(TEST)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("report", "dupes", "kinds", "purge"):
        step = commands.add_parser(name)
        step.add_argument("repo", nargs="?", default="", choices=["", "main", *INNER], help="one repo (default: every one)")
        if name == "purge":
            step.add_argument("--apply", action="store_true")
        if name == "kinds":
            step.add_argument("--most", type=int, default=10)
            step.add_argument("--all", action="store_true", help="also the parts no pattern matched")
    commands.add_parser("layout")
    verdict = commands.add_parser("judge")
    verdict.add_argument("file")
    verdict.add_argument("--heading", required=True)
    verdict.add_argument("--is", dest="verdict", required=True, choices=["skill", "memory", "both"])
    move = commands.add_parser("split")
    move.add_argument("skill")
    move.add_argument("--heading", required=True)
    move.add_argument("--to", choices=["reference", "memories"], default="reference")
    move.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "report":
        report(args.repo)
    elif args.command == "dupes":
        dupes(args.repo)
    elif args.command == "kinds":
        list_kinds(args.repo, args.most, args.all)
    elif args.command == "layout":
        layout()
    elif args.command == "judge":
        file = Path(args.file).as_posix()
        if not (ROOT / file).is_file():
            sys.exit(f"no file {file} (as listed by kinds, from the main folder)")
        print(kinds.judge(KINDS, file, read(ROOT / file), args.heading, args.verdict, shared.me(ROOT)))
    elif args.command == "purge":
        purge(args.apply, args.repo)
    else:
        split(args.skill, args.heading, args.apply, args.to)


if __name__ == "__main__":
    main()
