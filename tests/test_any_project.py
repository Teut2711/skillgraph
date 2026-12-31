"""A project nothing was made for: other languages, other folders, other tools. Silence is not an answer."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_router_repo import ENGINE, repo, sg, write  # noqa: F401  (repo is a fixture)

sys.path.insert(0, str(ENGINE.parent))
import router  # noqa: E402

PAGE = "---\nname: {0}\ndescription: {1}\n---\n\n# {0}\n\n## {2}\n\nText.\n"
SKILLS = {
    "rasid": ("ग्राहक की रसीद छापना और भेजना", "रसीद छापो"),
    "factura": ("Exportación de facturas a contabilidad según el año, para la oficina de la ciudad", "Exportar"),
    "fapiao": ("导出每月发票", "步骤"),
    "रसोई": ("खाना पकाने की विधि", "विधि"),
    "pack": ("Publish the web package", "Steps"),
}


@pytest.fixture
def odd(repo: Path) -> Path:  # noqa: F811
    for name, (about, heading) in SKILLS.items():
        write(repo / ".claude" / "skills" / name / "SKILL.md", PAGE.format(name, about, heading))
    write(repo / ".claude/skills/pack/scripts/pack_web.mjs", "#!/usr/bin/env node\n// Publish the web package\n")
    write(repo / ".claude/skills/pack/scripts/check_web.ts", "/* Look at the web package */\n")
    write(repo / ".harbour/skills/tide/SKILL.md", PAGE.format("tide", "Tide tables", "Steps"))
    return repo


def ask(repo: Path, said: str) -> str:  # noqa: F811
    return sg(repo, "brief", said).stdout


@pytest.mark.parametrize(
    ("said", "skill"),
    [
        ("कृपया ग्राहक की रसीद छापना", "rasid"),
        ("EXPORTACION de facturas a contabilidad", "factura"),
        ("请导出每月发票", "fapiao"),
    ],
)
def test_a_request_in_any_script_finds_its_skill(odd: Path, said: str, skill: str) -> None:
    assert f"skill {skill}  " in ask(odd, said)


@pytest.mark.parametrize(
    "said", ["que hora es en la ciudad de para", "今天天气怎么样", "Как погода сегодня", "मौसम कैसा है आज"]
)
def test_little_words_and_other_topics_find_nothing(odd: Path, said: str) -> None:
    assert "skill: no match" in ask(odd, said)


def test_a_name_of_little_words_fits_only_when_it_is_typed(odd: Path) -> None:
    write(odd / ".claude/skills/big/SKILL.md", PAGE.format("big", "Cranes in the yard", "Steps"))
    assert "skill big  " in ask(odd, "big cranes")
    assert "skill big  " not in ask(odd, "count the cranes")


def test_words() -> None:
    assert router.tokens("snake_case, C3PO's Año!") == ["snake", "case", "c3po", "s", "ano"]
    assert router.tokens("की रसीद") == ["की", "रसीद"], "a vowel sign does not part a word"
    assert set(router.words("导出pdf发票")) == {"导出", "pdf", "发票"}


def test_a_notice_from_the_program_is_no_request(odd: Path) -> None:
    notice = "<task-notification>publish the web package pack</task-notification>"
    for said, answered in ((notice, False), ("publish the web package pack", True)):
        event = json.dumps({"prompt": said, "session_id": said})
        line = [sys.executable, str(odd / ".claude/skills/skillgraph/scripts/sg.py"), "hook"]
        out = subprocess.run(line, input=event, capture_output=True, encoding="utf-8")
        assert ("skill pack" in out.stdout) is answered, out.stderr


def test_scripts_of_other_languages_and_no_promise_that_one_is_safe(odd: Path) -> None:
    said = ask(odd, "pack: publish the web package")
    assert "ask first, it changes things: .claude/skills/pack/scripts/pack_web.mjs" in said
    assert "script .claude/skills/pack/scripts/check_web.ts" in said and "run  " not in said


@pytest.mark.parametrize("in_git", [True, False])
def test_the_scan_says_what_it_does_not_read(odd: Path, in_git: bool) -> None:
    if in_git:
        subprocess.run(["git", "init", "-q"], cwd=odd, check=True)
        write(odd / ".gitignore", ".claude/\n")
    said = sg(odd, "scan").stdout
    assert "skills in folders that are not read: .harbour/skills (1)" in said
    assert ("git ignores" in said) is in_git
    assert "no past sessions at" in said


def test_two_headings_in_another_script_become_two_files(odd: Path) -> None:
    folder = odd / ".claude/skills/rasid"
    write(folder / "SKILL.md", PAGE.format("rasid", "x", "पहला भाग") + "\n## दूसरा भाग\n\nMore.\n")
    script = odd / ".claude/skills/skill-architect/scripts/architect_skills.py"
    for heading in ("पहला भाग", "दूसरा भाग"):
        done = subprocess.run([sys.executable, str(script), "split", "rasid", "--heading", heading, "--apply"],
                              capture_output=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
    assert {p.stem for p in (folder / "reference").glob("*.md")} == {"पहला-भाग", "दूसरा-भाग"}


@pytest.mark.parametrize("pattern", ["", "/abs/*.md", "~/x/*.md", "[", "nowhere/**"])
def test_a_bad_memory_pattern_breaks_no_hook(odd: Path, pattern: str) -> None:
    config = odd / ".claude/skills/skillgraph/config.json"
    chosen = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    config.write_text(json.dumps(chosen | {"memory_files": [pattern]}), encoding="utf-8")
    assert "skill pack" in ask(odd, "pack: publish the web package")
    script = odd / ".claude/skills/skill-architect/scripts/architect_skills.py"
    out = subprocess.run([sys.executable, str(script), "layout"], capture_output=True, encoding="utf-8")
    assert "matches no text file" in out.stdout, out.stderr


def test_past_sessions_are_looked_for_where_the_user_keeps_them(odd: Path, tmp_path: Path) -> None:
    code = "import sg; print(sg.TRANSCRIPTS.as_posix())"
    where = odd / ".claude/skills/skillgraph/scripts"
    out = subprocess.run([sys.executable, "-c", code], cwd=where, capture_output=True, encoding="utf-8",
                         env=os.environ | {"CLAUDE_CONFIG_DIR": str(tmp_path / "mine")})
    assert out.stdout.startswith((tmp_path / "mine" / "projects").as_posix()), out.stderr
