"""Where do skill files cost the most context, and move one long section out without losing it.

    architect_skills.py report                                  sizes, long descriptions, largest sections
    architect_skills.py dupes                                   paragraphs repeated across skills
    architect_skills.py split <skill> --heading "..." [--apply] move a section to reference/ (dry run without --apply)
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parents[4]
ROOTS = [BASE / ".claude" / "skills", BASE / ".agents" / "skills"]
BIG_FILE = 15_000
BIG_DESCRIPTION = 400


def skill_pages() -> list[Path]:
    return sorted(path for folder in ROOTS for path in folder.glob("*/SKILL.md"))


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


def report() -> None:
    files = {path: text_of(path) for path in skill_pages()}
    print(f"{len(files)} skills, {sum(map(len, files.values())):,} characters of SKILL.md\n")
    for path, text in sorted(files.items(), key=lambda item: -len(item[1]))[:15]:
        print(f"{len(text):>8,}  {path.parent.name}")
        if len(text) > BIG_FILE:
            lines = text.split("\n")
            sized = sorted(((len("\n".join(lines[a:b])), title) for title, a, b in sections_of(text)), reverse=True)
            for size, title in sized[:3]:
                print(f"          {size:>7,}  {title}")
    wordy = [(len(listed_blurb(text)), path.parent.name) for path, text in files.items()]
    wordy = sorted(((n, name) for n, name in wordy if n > BIG_DESCRIPTION), reverse=True)
    print(f"\n{len(wordy)} descriptions over {BIG_DESCRIPTION} characters (every prompt pays for these)")
    for size, name in wordy:
        print(f"{size:>8,}  {name}")


def dupes() -> None:
    seen: dict[str, set[str]] = defaultdict(set)
    for path in skill_pages():
        for block in re.split(r"\n\s*\n", text_of(path)):
            flat = " ".join(block.split())
            if len(flat) >= 200 and not flat.startswith("|"):
                seen[flat.lower()].add(path.parent.name)
    shared = sorted((item for item in seen.items() if len(item[1]) > 1), key=lambda item: -len(item[0]))
    for block, owners in shared:
        print(f"{', '.join(sorted(owners))}\n    {block[:110]}")
    print(f"\n{len(shared)} repeated paragraphs")


def one_level_down(body: str) -> str:
    """Relative links keep working from reference/, which is one folder deeper."""
    return re.sub(r"(\]\()(?![a-z][a-z0-9+.-]*:|#|/)([^)\s]+)", r"\1../\2", body, flags=re.I)


def split(name: str, heading: str, apply: bool) -> None:
    matches = [path for path in skill_pages() if path.parent.name == name]
    if len(matches) != 1:
        sys.exit(f"{len(matches)} skills named {name}")
    path = matches[0]
    raw = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    found = [s for s in sections_of(text) if s[0] == heading]
    if len(found) != 1:
        sys.exit(f"{len(found)} sections called {heading!r}; have: {[s[0] for s in sections_of(text)]}")
    _, start, end = found[0]
    lines = text.split("\n")
    body = one_level_down("\n".join(lines[start:end]).rstrip()) + "\n"
    slug = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")[:60] or "section"
    target = path.parent / "reference" / f"{slug}.md"
    if target.exists():
        sys.exit(f"{target} already exists")
    pointer = [lines[start], "", f"Read [reference/{slug}.md](reference/{slug}.md) when this comes up.", ""]
    rest = "\n".join(lines[:start] + pointer + lines[end:])
    print(f"{name}: {heading!r}, {len(body):,} characters to reference/{slug}.md; "
          f"SKILL.md {len(text):,} -> {len(rest):,}")
    if not apply:
        print("dry run, nothing written (--apply to do it)")
        return
    target.parent.mkdir(exist_ok=True)
    target.write_text(body, encoding="utf-8", newline=newline)
    if text_of(target).replace("\r\n", "\n") != body:
        sys.exit("the moved text did not read back; SKILL.md left as it was")
    path.write_text(rest, encoding="utf-8", newline=newline)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report")
    commands.add_parser("dupes")
    move = commands.add_parser("split")
    move.add_argument("skill")
    move.add_argument("--heading", required=True)
    move.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "report":
        report()
    elif args.command == "dupes":
        dupes()
    else:
        split(args.skill, args.heading, args.apply)


if __name__ == "__main__":
    main()
