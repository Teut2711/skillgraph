"""A model reads part of a session and suggests skill edits. The model here is a stand-in on PATH."""

import json
import os
import sys
import time
from pathlib import Path

import pytest
from test_router_repo import LS, repo, session_rows, sg  # noqa: F401  (repo is a fixture)

FAKE = """import json, pathlib, sys
here = pathlib.Path(__file__).parent
said = sys.stdin.buffer.read().decode("utf-8")
with (here / "asked.jsonl").open("a", encoding="utf-8") as file:
    file.write(json.dumps([sys.argv[1:], said]) + "\\n")
print((here / ("architect.json" if "# Suggestions" in said else "doctor.json")).read_text(encoding="utf-8"))
"""


@pytest.fixture
def model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "model"
    folder.mkdir()
    (folder / "fake.py").write_text(FAKE, encoding="utf-8")
    (folder / "claude.cmd").write_text(f'@"{sys.executable}" "%~dp0fake.py" %*\n', encoding="utf-8")
    script = folder / "claude"
    script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "fake.py"}" "$@"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    good = {"skill": "ledger-sync", "kind": "text", "change": "say that the lock comes first"}
    good["quote"] = "ledger was locked"
    made_up = good | {"quote": "nobody said this"}
    refused = good | {"change": "add what happened on Monday"}
    answer(folder, "doctor", [good, made_up, refused, good | {"skill": "no-such-skill"}])
    answer(folder, "architect", [{"number": 0, "keep": True, "where": "Sync"}, {"number": 1, "keep": False}])
    return folder


def answer(folder: Path, role: str, ideas: list[dict]) -> None:
    (folder / f"{role}.json").write_text("Here:\n" + json.dumps({"ideas": ideas}), encoding="utf-8")


def asked(folder: Path) -> list:
    log = folder / "asked.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []


def talk(path: Path, count: int) -> str:
    turns = [(f"the ledger was locked, take {n}", "ledger-sync", [LS]) for n in range(count)]
    path.write_text(session_rows(*turns), encoding="utf-8")
    return json.dumps({"transcript_path": str(path)})


def test_only_proven_and_approved_suggestions_reach_the_doctor(repo: Path, model: Path, tmp_path: Path) -> None:  # noqa: F811
    talk(tmp_path / "s.jsonl", 2)
    done = sg(repo, "coach", str(tmp_path / "s.jsonl"))
    assert "say that the lock comes first" in done.stdout and "Monday" not in done.stdout, done.stderr
    (args, first), (_, second) = asked(model)
    assert args[args.index("--model") + 1] == "sonnet"
    assert "--safe-mode" in args and args[args.index("--tools") + 1] == ""
    assert "Sync the ledger" in first and "nobody said this" not in second
    found = [line for line in sg(repo, "doctor", "ledger-sync").stdout.splitlines() if "suggested by sonnet" in line]
    assert len(found) == 1 and "ledger was locked" in found[0]
    data = repo / ".claude" / "skills" / "skillgraph"
    (data / "scan.json").write_text("{}", encoding="utf-8")
    hint = json.dumps({"source": "startup"})
    assert "1 suggestion(s)" in sg(repo, "hint", stdin=hint).stdout
    sg(repo, "decide", found[0].split()[0], "rejected")
    assert "suggestion(s)" not in sg(repo, "hint", stdin=hint).stdout
    assert "suggested by" not in sg(repo, "doctor").stdout
    assert "nothing new" in sg(repo, "coach", str(tmp_path / "s.jsonl")).stdout


def test_a_stop_reads_only_after_enough_messages(repo: Path, model: Path, tmp_path: Path) -> None:  # noqa: F811
    answer(model, "doctor", [])
    session, log = tmp_path / "live.jsonl", repo / ".claude" / "skills" / "skillgraph" / "coach.log"

    def settled(count: int) -> int:
        for _ in range(100):
            if len(asked(model)) >= count and "nothing to suggest" in log.read_text(encoding="utf-8"):
                break
            time.sleep(0.1)
        return len(asked(model))

    sg(repo, "stop", stdin=talk(session, 9))
    assert not log.exists()
    sg(repo, "stop", stdin=talk(session, 10))
    assert settled(1) == 1
    sg(repo, "stop", stdin=talk(session, 19))
    assert len(asked(model)) == 1, "nine more are not enough"
    sg(repo, "stop", stdin=talk(session, 20))
    assert settled(2) == 2
    part = asked(model)[1][1].split("# Skills it had")[0]
    assert "take 10" in part and "take 19" in part and "take 9\n" not in part, "only what is new"


def test_the_coach_can_be_turned_off(repo: Path, model: Path, tmp_path: Path) -> None:  # noqa: F811
    data = repo / ".claude" / "skills" / "skillgraph"
    (data / "config.json").write_text('{"coach": {"enabled": false}}', encoding="utf-8")
    sg(repo, "stop", stdin=talk(tmp_path / "s.jsonl", 30))
    assert not (data / "coach.log").exists() and asked(model) == []


def test_an_answer_that_is_not_json_is_an_error_not_a_suggestion(repo: Path, model: Path, tmp_path: Path) -> None:  # noqa: F811
    (model / "doctor.json").write_text("Sorry, I cannot {help}", encoding="utf-8")
    talk(tmp_path / "s.jsonl", 1)
    done = sg(repo, "coach", str(tmp_path / "s.jsonl"))
    assert done.returncode and "not the JSON" in done.stderr
