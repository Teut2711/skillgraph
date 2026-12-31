"""When is the graph out of date? Decided by the files it is made from, their text, and nothing else."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_router_repo import ENGINE, page, repo, sg, write  # noqa: F401  (repo is a fixture)

sys.path.insert(0, str(ENGINE.parent))
import manifest  # noqa: E402


@pytest.fixture
def bakery(repo: Path) -> Path:  # noqa: F811
    folder = repo / ".agents" / "skills" / "bakery"
    write(folder / "SKILL.md", page("bakery", "Bake bread", "Steps."))
    write(folder / "memories" / "2026-02-01-flat.md", "Loaves were flat.\n")
    write(folder / "reference" / "flour.md", "Flour kinds.\n")
    write(folder / "scripts" / "deep" / "oven.py", '"""Heat the oven."""\n')
    sg(repo, "build")
    return repo


def loaded(repo: Path) -> tuple[dict, bool]:  # noqa: F811
    """The graph as a hook gets it, and whether it was made again for that."""
    code = "import json,sg\nmade=[]\nreal=sg.build\nsg.build=lambda:made.append(1) or real()\n"
    code += "print(json.dumps([sg.load(), bool(made)]))"
    where = repo / ".claude/skills/skillgraph/scripts"
    out = subprocess.run([sys.executable, "-c", code], cwd=where, capture_output=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    graph, made = json.loads(out.stdout)
    return graph["skills"]["bakery"], made


def test_nothing_changed_or_only_touched(bakery: Path) -> None:
    assert loaded(bakery)[1] is False
    file = bakery / ".agents/skills/bakery/SKILL.md"
    os.utime(file, (1, 1))
    assert loaded(bakery)[1] is False, "a checkout touches files without changing them"
    kept = json.loads((bakery / ".claude/skills/skillgraph/graph.json").read_text(encoding="utf-8"))["made_from"]
    assert kept["files"][file.resolve().as_posix()][0] == file.stat().st_mtime_ns, "and they are not read next time"


@pytest.mark.parametrize("name", ["memories/2026-02-01-flat.md", "reference/flour.md", "scripts/deep/oven.py"])
def test_a_deleted_file_is_forgotten(bakery: Path, name: str) -> None:
    before, _ = loaded(bakery)
    assert name in json.dumps(before)
    (bakery / ".agents/skills/bakery" / name).unlink()
    after, made = loaded(bakery)
    assert made and name not in json.dumps(after)


def test_a_file_put_back_with_an_old_date_is_noticed(bakery: Path) -> None:
    file = bakery / ".agents/skills/bakery/SKILL.md"
    write(file, page("bakery", "Bake cakes", "Steps."))
    os.utime(file, (1, 1))
    skill, made = loaded(bakery)
    assert made and "cakes" in skill["description"]


def test_a_second_write_within_one_tick_is_noticed(tmp_path: Path) -> None:
    file = tmp_path / "a.md"
    write(file, "one")
    old = manifest.take([file])
    now = file.stat()
    write(file, "two")
    os.utime(file, ns=(now.st_atime_ns, now.st_mtime_ns))
    assert not manifest.same(old, manifest.take([file], old)), "same time and same size, other text"


def test_a_broken_or_older_graph_is_made_again(bakery: Path) -> None:
    graph = bakery / ".claude/skills/skillgraph/graph.json"
    for text in ("{", "{}"):
        graph.write_text(text, encoding="utf-8")
        assert loaded(bakery)[1] is True


def test_a_new_kind_of_source_needs_no_change_to_what_is_there(bakery: Path) -> None:
    write(bakery / "recipes.txt", "rye")
    code = (
        "import sg\n@sg.source\ndef recipes(folders): return [sg.ROOT/'recipes.txt']\n"
        "made=[]\nreal=sg.build\nsg.build=lambda:made.append(1) or real()\n"
        "sg.load(); sg.load(); (sg.ROOT/'recipes.txt').write_text('oat'); sg.load(); print(len(made))"
    )
    where = bakery / ".claude/skills/skillgraph/scripts"
    out = subprocess.run([sys.executable, "-c", code], cwd=where, capture_output=True, encoding="utf-8")
    assert out.stdout.strip() == "2", out.stdout + out.stderr


def test_every_file_the_graph_reads_is_one_it_follows(bakery: Path) -> None:
    """Whoever adds a source to build() and not to inputs() gets a graph that goes stale without a word.

    Finding the skills is left out: that is done anew at every load.
    """
    write(bakery / "docs" / "ovens.md", "# Ovens\n")
    write(bakery / "README.md", "# Bakery\n")
    code = (
        "import sg\nfound=sg.skill_dirs()\nsg.skill_dirs=lambda:found\nseen=set()\nreal=sg.read\n"
        "sg.read=lambda p:(seen.add(p.resolve()),real(p))[1]\nsg.build()\n"
        "known={p.resolve() for p in sg.inputs(sg.skill_dirs())}|{sg.GRAPH.resolve(),(sg.ROOT/'README.md').resolve()}\n"
        "print(len(seen), sorted(map(str, seen-known)))"
    )
    where = bakery / ".claude/skills/skillgraph/scripts"
    out = subprocess.run([sys.executable, "-c", code], cwd=where, capture_output=True, encoding="utf-8")
    count, _, missed = out.stdout.partition(" ")
    assert int(count) > 5 and missed.strip() == "[]", out.stdout + out.stderr
