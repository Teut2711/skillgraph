"""Several people on one repo: real clones, merges and conflicts."""

import functools
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from test_router_repo import ENGINE, repo, sg, state, typed, write  # noqa: F401  (repo is a fixture)

DATA = Path(".claude") / "skills" / "skillgraph"
SH = shutil.which("sh")


def git(folder: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=folder, check=check, capture_output=True, encoding="utf-8")
    return done.stdout + done.stderr


@pytest.fixture
def team(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:  # noqa: F811
    """Asha set skillgraph up; Ravi cloned it and ran no installer."""
    git(repo, "init", "-qb", "main")
    ravi = tmp_path_factory.mktemp("ravi") / "clone"
    for name, folder in (("Asha", repo), ("Ravi", ravi)):
        if folder is ravi:
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "skillgraph")
            git(repo.parent, "clone", "-q", repo.as_posix(), ravi.as_posix())
        git(folder, "config", "user.name", name)
        git(folder, "config", "user.email", f"{name}@example.com")
    return repo, ravi


def commit(folder: Path) -> None:
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "work")


def conflict(folder: Path, name: str, top: object, bottom: object) -> Path:
    path = folder / DATA / name
    sides = [json.dumps(side, indent=2) for side in (top, bottom)]
    write(path, f"<<<<<<< HEAD\n{sides[0]}\n=======\n{sides[1]}\n>>>>>>> theirs\n")
    return path


def test_two_people_add_mistakes_without_a_conflict(team: tuple[Path, Path]) -> None:
    asha, ravi = team
    sg(asha, "learn", "asha deployed on friday", "never on friday")
    sg(ravi, "learn", "ravi dropped a table", "back it up")
    commit(asha)
    commit(ravi)
    assert "CONFLICT" not in git(ravi, "pull", "--no-rebase", "--no-edit", "origin", "main")
    sg(ravi, "learn", "not committed yet", "commit it")
    by = {m["what"]: m["by"] for m in state(ravi)["mistakes"]}
    assert by == {"asha deployed on friday": "Asha", "ravi dropped a table": "Ravi", "not committed yet": "Ravi"}
    assert "example.com" not in json.dumps(state(ravi)["mistakes"])


def test_rules_made_by_two_people_are_joined(team: tuple[Path, Path]) -> None:
    asha, ravi = team
    sg(asha, "learn", "a", "never do that thing here", "--when", "push --force", "--block")
    typed(asha, "approve never-do-that-thing-here")
    sg(ravi, "learn", "b", "never do that thing here", "--when", "drop table")
    commit(asha)
    commit(ravi)
    assert "CONFLICT" in git(ravi, "pull", "--no-rebase", "--no-edit", "origin", "main", check=False)
    event = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "git push --force"}}
    refused = sg(ravi, "guard", stdin=json.dumps(event))
    assert refused.returncode == 2 and "approved by Asha" in refused.stderr, "a conflict must not switch rules off"
    before = (ravi / DATA / "rules.json").read_bytes()
    late = sg(ravi, "learn", "c", "third rule", "--when", "rm -rf")
    assert late.returncode and "sg.py resolve" in late.stderr and "Traceback" not in late.stderr
    assert (ravi / DATA / "rules.json").read_bytes() == before
    assert "merge conflict" in sg(ravi, "hint", stdin=json.dumps({"source": "startup"})).stdout
    assert "both sides kept" in sg(ravi, "resolve").stdout
    rules = json.loads((ravi / DATA / "rules.json").read_text(encoding="utf-8"))["rules"]
    assert {(r["when"], r["by"]) for r in rules} == {("push --force", "Asha"), ("drop table", "Ravi")}
    assert len({r["id"] for r in rules}) == 2


def test_hooks_go_on_while_the_settings_are_in_conflict(repo: Path) -> None:  # noqa: F811
    old = json.loads((repo / DATA / "config.json").read_text(encoding="utf-8"))
    on, off = (old | {"dashboard": {"enabled": wanted}} for wanted in (True, False))
    path = conflict(repo, "config.json", on, off)
    done = sg(repo, "hook", stdin=json.dumps({"prompt": "please sync the ledger now", "session_id": "s"}))
    assert (done.returncode, done.stderr) == (0, "")
    assert "contradict" in sg(repo, "resolve").stdout and "<<<<<<<" in path.read_text(encoding="utf-8")
    sg(repo, "resolve", "--take", "bottom")
    assert json.loads(path.read_text(encoding="utf-8"))["dashboard"] == {"enabled": False}


def test_approved_against_rejected_is_asked_not_guessed(repo: Path) -> None:  # noqa: F811
    rule = {"id": "x", "when": "x", "say": "x"}
    path = conflict(repo, "rules.json", {"rules": [rule]}, {"rules": [rule | {"block": True}]})
    assert "approved on one side, rejected on the other" in sg(repo, "resolve").stdout
    assert "<<<<<<<" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["repeats.json", "rules.json"])
def test_a_change_that_cannot_be_finished_is_not_begun(repo: Path, name: str) -> None:  # noqa: F811
    sg(repo, "learn", "deployed on friday", "never on friday")
    key = next(m["id"] for m in state(repo)["mistakes"] if m["kind"] == "mistake")
    conflict(repo, name, {"a": ["2026-01-01"]}, {"b": ["2026-01-01"]})
    kept = {file.name: file.read_bytes() for file in (repo / DATA).iterdir() if file.suffix in {".md", ".json"}}
    tried = [("again", key, "--when", "deploy")] + ([("amend", key, "x", "y")] if name == "repeats.json" else [])
    for args in tried:
        assert "nothing was written" in sg(repo, *args).stderr
        for file in ("mistakes.md", name):
            assert (repo / DATA / file).read_bytes() == kept[file]
        assert name == "repeats.json" or not (repo / DATA / "repeats.json").exists()


def test_a_guard_that_cannot_start_refuses_nothing(repo: Path) -> None:  # noqa: F811
    sg(repo, "learn", "a", "b", "--when", "drop table")
    hooks = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    assert hooks["PreToolUse"][0]["hooks"][0]["onFailure"] == "continue"


def test_the_dashboard_says_who(team: tuple[Path, Path]) -> None:
    dashboard = pytest.importorskip("skillgraph.web.dashboard")
    asha, ravi = team
    write(asha / ".claude" / "skills" / "tide" / "SKILL.md", "---\nname: tide\ndescription: Tides\n---\n")
    sg(asha, "learn", "asha deployed on friday", "never on friday", "--when", "deploy", "--block")
    typed(asha, "approve never-on-friday")
    commit(asha)
    git(ravi, "pull", "-q", "origin", "main")
    told = state(ravi)
    ui = dashboard.Ui("", "", (0, 0), *[lambda *_: None] * 5)
    pages = {name: str(dashboard.page_body(told, name, "", ui, None)) for name in ("Mistakes", "Skills", "History")}
    assert "refuses, approved by Asha" in pages["Mistakes"] and "'Who'" in pages["Mistakes"]
    assert all("Asha" in page for page in pages.values())


def test_no_committed_file_names_this_machine(repo: Path) -> None:  # noqa: F811
    committed = [repo / ".claude" / "settings.json", *(repo / ".claude" / "commands").rglob("*.md"),
                 *(repo / ".opencode").rglob("*.md"),
                 *(ENGINE.parents[2]).glob("*/SKILL.md")]
    text = "".join(file.read_text(encoding="utf-8") for file in committed)
    assert ".venv/" not in text and "python.exe" not in text and str(repo) not in text
    assert "python .claude" not in text, "not every machine calls it python"


def test_an_older_hook_is_replaced_not_doubled(repo: Path) -> None:  # noqa: F811
    file = repo / ".claude" / "settings.json"
    old = json.loads(file.read_text(encoding="utf-8"))
    old["hooks"]["Stop"][0]["hooks"][0]["command"] = (
        '"$CLAUDE_PROJECT_DIR/.venv/Scripts/python.exe" '
        '"$CLAUDE_PROJECT_DIR/.claude/skills/skillgraph/scripts/sg.py" stop'
    )
    old["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo mine"}]})
    file.write_text(json.dumps(old), encoding="utf-8")
    subprocess.run([sys.executable, str(ENGINE), "install", str(repo)], check=True, capture_output=True)
    said = [h["command"] for g in json.loads(file.read_text(encoding="utf-8"))["hooks"]["Stop"] for h in g["hooks"]]
    assert len(said) == 2 and "run.sh" in said[0] and said[1] == "echo mine"


@pytest.mark.skipif(not SH, reason="no sh")
def test_the_committed_hooks_run_on_a_fresh_clone(team: tuple[Path, Path]) -> None:
    ravi = team[1]
    hooks = json.loads((ravi / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    event = json.dumps({"source": "startup", "prompt": "please sync the ledger now", "session_id": "s"})
    for command in [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]:
        env = os.environ | {"CLAUDE_PROJECT_DIR": str(ravi)}
        done = subprocess.run([SH, "-c", command], input=event, env=env, capture_output=True, encoding="utf-8")
        assert (done.returncode, done.stderr) == (0, ""), command


@pytest.mark.skipif(not SH, reason="no sh")
def test_without_any_python_it_says_so_once(repo: Path, tmp_path: Path) -> None:  # noqa: F811
    # Only what the launcher itself needs is on PATH.
    tools = tmp_path / "bin"
    write(tools / "dirname", f"#!{SH}\necho '{(repo / DATA).as_posix()}'\n")
    os.chmod(tools / "dirname", 0o755)
    env = {k: v for k, v in os.environ.items() if k.upper() != "PATH"} | {"PATH": str(tools), "HOME": str(tmp_path)}

    def run(verb: str) -> subprocess.CompletedProcess:
        line = [SH, str(repo / DATA / "run.sh"), "skillgraph/scripts/sg.py", verb]
        return subprocess.run(line, env=env, input="{}", capture_output=True, encoding="utf-8")

    assert "install.sh" in json.loads(run("hint").stdout)["systemMessage"]
    assert (run("hook").returncode, run("hook").stdout) == (0, "")


def test_works_where_there_is_no_git(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    for name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LocalAppData", "PATH"):
        monkeypatch.setenv(name, str(tmp_path / "none"))
    assert sg(repo, "build").returncode == 0 and state(repo)["skills"]


@pytest.mark.skipif(os.name != "nt", reason="Windows folders")
def test_git_is_found_when_it_is_not_on_path(tmp_path: Path) -> None:
    write(tmp_path / "Programs" / "Git" / "cmd" / "git.exe", "")
    env = os.environ | {"LocalAppData": str(tmp_path), "PATH": ""}
    env |= dict.fromkeys(("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"), "")
    code = "import shared; print(shared.git_program())"
    run = [sys.executable, "-c", code]
    done = subprocess.run(run, cwd=ENGINE.parent, env=env, capture_output=True, encoding="utf-8")
    assert done.stdout.strip() == str(tmp_path / "Programs" / "Git" / "cmd" / "git.exe")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        """Nothing: a request per file would bury the test's own output."""


@pytest.mark.skipif(os.name != "nt" or not shutil.which("uv"), reason="Windows with uv")
@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
def test_powershell_installs_the_same_files(repo: Path, tmp_path_factory: pytest.TempPathFactory, shell: str) -> None:  # noqa: F811
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    target = tmp_path_factory.mktemp("power") / "a repo"
    target.mkdir()
    serve = functools.partial(Quiet, directory=str(ENGINE.parents[4]))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        run = [shell, "-NoProfile", "-Command", f"irm {base}/install.ps1 | iex; 'session goes on'"]
        env = os.environ | {"SKILLGRAPH_URL": base}
        done = subprocess.run(run, cwd=target, env=env, capture_output=True, encoding="utf-8", errors="replace")
        server.shutdown()
    assert done.returncode == 0 and "session goes on" in done.stdout, done.stderr

    def files(top: Path) -> dict[str, bytes]:
        found = [p for d in (".claude", ".opencode") for p in (top / d).rglob("*") if p.is_file()]
        ours = [p for p in found if ".venv" not in p.parts and "__pycache__" not in p.parts]
        return {p.relative_to(top).as_posix(): p.read_bytes() for p in ours}

    # The fixture's repo has skills of its own, one of which the installer leaves alone.
    want = {name: data for name, data in files(repo).items() if "billing" not in name and "skill-doctor" not in name}
    got = files(target)
    assert {name: got.get(name) for name in want} == want
    assert ".claude/skills/skill-doctor/SKILL.md" in got
