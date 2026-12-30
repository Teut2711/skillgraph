"""The user's review comments on skills, mistakes and problems, kept for the next session.

    review_comments.py list                                  waiting and answered comments
    review_comments.py add <on> "<text>" [--file F --lines 8-12]   on: a skill, a mistake or problem id, or 'repo'
    review_comments.py answer <id> "<what was done>"         reply; the user decides whether it is resolved
    review_comments.py resolve <id>...                       clear comments the user agreed are done
    review_comments.py hook                                  SessionStart: the open ones join the context

comments.jsonl holds the open ones, resolved.jsonl the cleared ones.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[2]
OPEN = HERE / "comments.jsonl"
RESOLVED = HERE / "resolved.jsonl"
MOST = 20


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def save(rows: list[dict]) -> None:
    temp = OPEN.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8", newline="\n")
    os.replace(temp, OPEN)


def text_of(file: str) -> list[str]:
    path = Path(file).expanduser()
    path = path if path.is_absolute() else ROOT / path
    return path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if path.is_file() else []


def flat(lines: list[str]) -> list[str]:
    return [" ".join(line.split()) for line in lines]


def place(row: dict) -> list[int] | None:
    """Where the commented lines are now: the file may have been edited since. None when that text is gone."""
    if not row["file"]:
        return None
    wanted, now = flat(row["quote"].split("\n")), flat(text_of(row["file"]))
    found = [i + 1 for i in range(len(now) - len(wanted) + 1) if now[i:i + len(wanted)] == wanted]
    if not found:
        return None
    start = min(found, key=lambda line: abs(line - row["lines"][0]))
    return [start, start + len(wanted) - 1]


def add(on: str, text: str, file: str, lines: str, about: str = "") -> str:
    rows, span, quote = read(OPEN), [], ""
    if file:
        first, _, last = lines.partition("-")
        span = [int(first), int(last or first)]
        whole = text_of(file)
        if not 1 <= span[0] <= span[1] <= len(whole):
            raise SystemExit(f"{file} has {len(whole)} lines, not {lines}")
        quote = "\n".join(whole[span[0] - 1:span[1]])
    key = hashlib.sha256(f"{date.today()} {len(rows)} {on} {file} {lines} {text}".encode()).hexdigest()[:6]
    save([*rows, {"id": key, "date": date.today().isoformat(), "on": on, "about": " ".join(about.split())[:200], "file": file, "lines": span, "quote": quote,
                  "text": text.strip(), "reply": ""}])
    return key


def known(keys: list[str], rows: list[dict]) -> None:
    if unknown := set(keys) - {row["id"] for row in rows}:
        raise SystemExit(f"no comment {', '.join(sorted(unknown))}")


def answer(key: str, reply: str) -> None:
    rows = read(OPEN)
    known([key], rows)
    if not reply.strip():
        raise SystemExit("say what was done")
    save([row | {"reply": reply.strip()} if row["id"] == key else row for row in rows])


def resolve(keys: list[str]) -> None:
    rows = read(OPEN)
    known(keys, rows)
    with RESOLVED.open("a", encoding="utf-8", newline="\n") as done:
        for row in rows:
            if row["id"] in keys:
                done.write(json.dumps(row | {"resolved": date.today().isoformat()}, ensure_ascii=False) + "\n")
    save([row for row in rows if row["id"] not in keys])


def rename(old: str, new: str) -> None:
    """A reworded mistake gets a new id; its comments follow."""
    rows = read(OPEN)
    if any(row["on"] == old for row in rows):
        save([row | {"on": new} if row["on"] == old else row for row in rows])


def line(row: dict) -> str:
    where = row["on"] + (f" ({row['about']})" if row.get("about") else "")
    if row["file"]:
        now = place(row)
        where = f"{row['file']}:{now[0]}-{now[1]}" if now else f"{row['file']} (was line {row['lines'][0]}, text changed since)"
        where += f" \"{' '.join(row['quote'].split())[:120]}\""
    return f"comment {row['id']} on {where}: {row['text'][:600]}" + (f"  -> answered: {row['reply'][:300]}" if row["reply"] else "")


def waiting(on: set[str]) -> list[str]:
    return [line(row) for row in read(OPEN) if not row["reply"] and row["on"] in on]


def hook() -> str:
    rows = read(OPEN)
    todo, done = [r for r in rows if not r["reply"]], [r for r in rows if r["reply"]]
    out = []
    if todo:
        out += ["The user left these comments in the skillgraph dashboard. Say they are there, and handle them with skill "
                "`review-comments` when they fit the work:", *map(line, todo[:MOST])]
        out += [f"and {len(todo) - MOST} more: `review_comments.py list`"] if len(todo) > MOST else []
    if done:
        out += ["Answered comments. Ask the user whether to resolve them; only after a yes run `review_comments.py resolve <id>...`:",
                *map(line, done[:MOST])]
    return "\n".join(out)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("add")
    new.add_argument("on")
    new.add_argument("text")
    new.add_argument("--file", default="", help="path from the repo root")
    new.add_argument("--lines", default="1", help="8 or 8-12")
    new.add_argument("--about", default="", help="what a mistake or problem id stands for")
    reply = sub.add_parser("answer")
    reply.add_argument("comment")
    reply.add_argument("reply")
    sub.add_parser("resolve").add_argument("comments", nargs="+")
    for name in ("list", "hook"):
        sub.add_parser(name)
    args = parser.parse_args()
    if args.command == "add":
        print(add(args.on, args.text, args.file, args.lines, args.about))
    elif args.command == "answer":
        answer(args.comment, args.reply)
    elif args.command == "resolve":
        resolve(args.comments)
    elif args.command == "hook":
        if said := hook():
            print(said)
    else:
        print("\n".join(map(line, read(OPEN))) or "no comments")


if __name__ == "__main__":
    main()
