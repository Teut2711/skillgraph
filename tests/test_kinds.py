"""Skill or memory: patterns pick, an agent judges, the verdict is kept, the text is moved whole."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_router_repo import ENGINE, repo, sg, state, write  # noqa: F401  (repo is a fixture)

sys.path.insert(0, str(ENGINE.parent))
import kinds  # noqa: E402

SKILL = """---
name: bakery
description: "Bake bread for the shop"
---

# bakery

## Oven rules

- Never open the oven early (head baker, 2026-01-05).
- Always weigh the flour.

## Status 2026-02-03 (read first when resuming)

The rye was moved to the small oven and the timer was not yet fixed. See [the plan](plan.md).

## Shaping

Fold twice, then rest the dough.
"""
MEMORY = """# 2026-02-01: flat loaves

## What happened

The yeast was old and 12 loaves were thrown away.

## Rule to reuse

- Test the yeast in warm water before mixing.
"""


@pytest.fixture
def bakery(repo: Path) -> Path:  # noqa: F811
    folder = repo / ".claude" / "skills" / "bakery"
    write(folder / "SKILL.md", SKILL)
    write(folder / "memories" / "old" / "2026-02-01-flat.md", MEMORY)
    return repo


def architect(repo: Path, *args: str) -> str:  # noqa: F811
    script = repo / ".claude" / "skills" / "skill-architect" / "scripts" / "architect_skills.py"
    done = subprocess.run([sys.executable, str(script), *args], capture_output=True, encoding="utf-8")
    return done.stdout + done.stderr


@pytest.mark.parametrize(
    ("title", "text", "sure"),
    [
        ("Oven rules (lead, 2026-01-05)", "- Never open it early (lead, 2026-01-05).\n- Always weigh the flour.", 0),
        ("Reading the results", "| Mark | Meaning |\n|---|---|\n| ok | bake on |", 0),
        ("Historical data export", "1. Run the export.\n2. Check the row count.", 0),
        ("Fix status 2026-02-03", "Read [reference/fix.md](reference/fix.md) when this comes up.", 0),
        ("Old oven (superseded 2026-02-01)", "It heats from below.", 2),
        ("Seen so far", "- 2026-02-01: rye sank.\n- 2026-02-02: rye was fine.", 2),
        ("Status 2026-02-03 (read first when resuming)", "The timer was moved.", 2),
        ("Deliveries", "Flour was late on 2026-02-01 and the owner said to wait.\n\nAlways sign for it.", 1),
    ],
)
def test_what_may_be_a_memory_in_a_skill(title: str, text: str, sure: int) -> None:
    assert kinds.memory_in_skill(title, text) == sure


@pytest.mark.parametrize(
    ("file", "memory"),
    [
        ("a/memories/x.md", True),
        ("a/memories/old/x.md", True),
        ("a/crew/critic-memory/x.md", True),
        ("a/memory.md", True),
        ("a/story_memory.md", True),
        ("a/SKILL.md", False),
        ("a/reference/memory-limits.md", False),
    ],
)
def test_the_place_says_what_a_file_means_to_be(file: str, memory: bool) -> None:
    assert kinds.is_memory(file) is memory


def test_both_directions_are_found_and_code_is_not_a_heading(bakery: Path) -> None:
    listed = architect(bakery, "kinds")
    assert 'likely: a memory in a skill?  .claude/skills/bakery/SKILL.md  "Status 2026-02-03' in listed
    note = ".claude/skills/bakery/memories/old/2026-02-01-flat.md"
    assert f'likely: a rule in a memory?  {note}  "Rule to reuse"' in listed
    assert "Oven rules" not in listed and "What happened" not in listed
    assert "mixed up: 2 likely" in sg(bakery, "scan").stdout
    assert "more parts were not judged" in listed, "no match is not a verdict"
    everything = architect(bakery, "kinds", "--all", "--most", "999")
    assert 'no sign: a memory in a skill?  .claude/skills/bakery/SKILL.md  "Shaping"' in everything
    assert "skill-doctor" not in everything, "its own skills are not this repo's to sort"
    assert [t for t, _ in kinds.sections("# T\n\n## A\nx\n## A\ny\n")] == ["A", "A (2)"]
    assert kinds.sections("## A\n```\n## not one\n```\n## B\n") == [("A", "```\n## not one\n```"), ("B", "")]


def test_a_project_with_its_own_scheme(bakery: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=bakery, check=True)
    write(bakery / "notes" / "diario" / "horno.md", "El horno se averi\u00f3 el lunes.\n\nSiempre pesar la harina.\n")
    assert "notes/diario/  1 ?: horno.md" in architect(bakery, "layout")
    config = bakery / ".claude" / "skills" / "skillgraph" / "config.json"
    chosen = json.loads(config.read_text(encoding="utf-8")) | {"memory_files": ["notes/diario/*.md"]}
    config.write_text(json.dumps(chosen), encoding="utf-8")
    assert "notes/diario/  1 memory: horno.md" in architect(bakery, "layout")
    assert "horno" not in architect(bakery, "kinds"), "the patterns cannot read it"
    listed = architect(bakery, "kinds", "--all", "--most", "999")
    assert 'no sign: a rule in a memory?  notes/diario/horno.md  "(whole file)"' in listed, "and it is not passed over"
    architect(bakery, "judge", "notes/diario/horno.md", "--heading", "(whole file)", "--is", "both")
    assert "judged both: a rule in a memory?  notes/diario/horno.md" in architect(bakery, "kinds")


def change(page: Path, old: str, new: str) -> None:
    page.write_text(page.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_a_verdict_holds_until_the_text_changes(bakery: Path) -> None:
    file, title = ".claude/skills/bakery/SKILL.md", "Status 2026-02-03 (read first when resuming)"
    assert "in the right place" in architect(bakery, "judge", file, "--heading", title, "--is", "skill")
    assert "Status" not in architect(bakery, "kinds")
    change(bakery / file, "# bakery\n", "# bakery\n\nNew lines above.\n")
    assert "Status" not in architect(bakery, "kinds")
    change(bakery / file, "not yet fixed", "not yet found")
    assert "Status" in architect(bakery, "kinds")
    architect(bakery, "judge", file, "--heading", "Shaping", "--is", "both")
    assert "judged both" in architect(bakery, "kinds"), "the agent's word counts where no pattern matched"
    assert "no section" in architect(bakery, "judge", file, "--heading", "Nope", "--is", "skill")


def test_a_finding_the_user_rejected_stays_hidden(bakery: Path) -> None:
    line = next(x for x in sg(bakery, "doctor").stdout.splitlines() if "a memory inside a skill" in x)
    sg(bakery, "decide", line.split()[0], "rejected")
    change(bakery / ".claude" / "skills" / "bakery" / "SKILL.md", "# bakery\n", "# bakery\n\nMore.\n")
    assert "a memory inside a skill" not in sg(bakery, "doctor").stdout


def test_a_memory_moves_whole_and_is_still_found(bakery: Path) -> None:
    folder, title = bakery / ".claude" / "skills" / "bakery", "Status 2026-02-03 (read first when resuming)"
    move = ("split", "bakery", "--heading", title, "--to", "memories")
    assert "dry run" in architect(bakery, *move) and len(list((folder / "memories").glob("*.md"))) == 0
    architect(bakery, *move, "--apply")
    note = next((folder / "memories").glob("*.md"))
    assert note.name.startswith("2026-02-03-status")
    moved = note.read_text(encoding="utf-8")
    assert "The rye was moved" in moved and "](../plan.md)" in moved
    page = (folder / "SKILL.md").read_text(encoding="utf-8")
    assert f"](memories/{note.name})" in page and "The rye was moved" not in page
    assert "Status" not in architect(bakery, "kinds"), "a link to a memory is how it should be"
    said = sg(bakery, "brief", "bakery status: rye small oven timer").stdout
    assert f"check that it still is: .claude/skills/bakery/memories/{note.name}" in said


def test_verdicts_of_two_people_that_differ_are_asked(bakery: Path) -> None:
    store = bakery / ".claude" / "skills" / "skillgraph" / "kinds.json"
    top, bottom = (json.dumps({"a#b": {"is": word, "of": "1", "by": "x"}}, indent=2) for word in ("skill", "memory"))
    write(store, f"<<<<<<< HEAD\n{top}\n=======\n{bottom}\n>>>>>>> theirs\n")
    assert 'a#b is: "skill" or "memory"' in sg(bakery, "resolve").stdout
    assert any("merge conflict" in f["text"] for f in state(bakery)["findings"])
