"""Every command works on the folder it is run in, without naming it."""

import subprocess
import sys
from pathlib import Path

import pytest

from skillgraph.cli import main

ENGINE = Path(__file__).parents[1] / "router" / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"


def test_a_skill_folder_needs_no_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--name", "demo"]) == 0
    assert main(["scan"]) == 0
    assert "nodes ->" in capsys.readouterr().out
    assert main(["report"]) == 0
    assert main(["query", "demo"]) == 0
    assert "demo" in capsys.readouterr().out
    assert main(["context", "demo"]) == 0


def test_naming_the_folder_still_works(tmp_path: Path, capsys) -> None:
    assert main(["init", str(tmp_path / "demo")]) == 0
    assert main(["scan", str(tmp_path / "demo")]) == 0
    assert main(["query", str(tmp_path / "demo"), "demo"]) == 0
    assert "demo" in capsys.readouterr().out


def test_in_a_project_it_scans_the_project_from_any_folder(tmp_path: Path, monkeypatch, capfd) -> None:
    subprocess.run([sys.executable, str(ENGINE), "install", str(tmp_path)], check=True, capture_output=True)
    engine = tmp_path / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"
    subprocess.run([sys.executable, str(engine), "scan"], check=True, capture_output=True)
    (tmp_path / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "src" / "deep")
    assert main(["scan"]) == 0
    assert "No changes since" in capfd.readouterr().out
    assert not list(tmp_path.rglob("graph.nodes.jsonl"))
