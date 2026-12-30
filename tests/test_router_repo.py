"""The agent router on a repo with nested skills, pointer stubs and its own skill-doctor."""

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ENGINE = Path(__file__).parents[1] / "router" / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def page(name: str, description: str, body: str) -> str:
    return f'---\nname: {name}\ndescription: "{description}"\n---\n\n{body}\n'


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Skills in the home folder join every ranking: without this the tests depend on whose machine runs them.
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path / "home"))
    real = tmp_path / ".agents" / "skills"
    write(
        real / "billing" / "invoice-export" / "SKILL.md",
        page("billing-invoice-export", "Export invoices to CSV", "## Export steps\n\nSee `ledger-sync`."),
    )
    write(real / "ledger-sync" / "SKILL.md", page("ledger-sync", "Sync the ledger", "## Sync\n"))
    write(real / "skill-doctor" / "SKILL.md", page("skill-doctor", "Our own doctor", "## Ours\n"))
    for name in ("billing-invoice-export", "skill-doctor"):
        nested = "billing/invoice-export" if name.startswith("billing") else name
        write(
            tmp_path / ".claude" / "skills" / name / "SKILL.md",
            page(name, "stub", f"Pointer. Read `.agents/skills/{nested}/SKILL.md`."),
        )
    subprocess.run([sys.executable, str(ENGINE), "install", str(tmp_path)], check=True, capture_output=True)
    return tmp_path


def sg(repo: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    engine = repo / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"
    return subprocess.run([sys.executable, str(engine), *args], input=stdin, capture_output=True, encoding="utf-8")


def test_stub_is_followed_to_the_nested_page(repo: Path) -> None:
    out = sg(repo, "brief", "billing invoice export").stdout
    assert ".agents/skills/billing/invoice-export/SKILL.md" in out
    assert "also  ledger-sync (linked" in out


def test_install_keeps_the_repos_own_skill(repo: Path) -> None:
    assert "Pointer" in (repo / ".claude" / "skills" / "skill-doctor" / "SKILL.md").read_text(encoding="utf-8")


def test_words_typed_apart_find_the_skill(repo: Path) -> None:
    assert "skill skillgraph" in sg(repo, "brief", "please repair the skill graph").stdout


def test_doctor_names_a_skill_that_will_not_load(repo: Path) -> None:
    write(repo / ".agents" / "skills" / "bad" / "SKILL.md", "---\nname: bad\ndescription: Use when: broken\n---\n")
    out = sg(repo, "doctor").stdout
    assert "may not load" in out
    assert out.count("no routing rows") == 1


def test_rule_is_told_once_and_a_block_every_time(repo: Path) -> None:
    sg(repo, "learn", "dropped a table", "back it up first", "--when", "drop table")
    sg(repo, "learn", "pushed by force", "never force push", "--when", "push --force", "--block")

    def call(command: str) -> subprocess.CompletedProcess:
        event = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": command}}
        return sg(repo, "guard", stdin=json.dumps(event))

    assert "back it up first" in call("psql -c 'DROP TABLE x'").stdout
    assert call("psql -c 'DROP TABLE x'").stdout == ""
    for _ in range(2):
        refused = call("git push --force")
        assert refused.returncode == 2 and "never force push" in refused.stderr
    assert "PreToolUse" in (repo / ".claude" / "settings.json").read_text(encoding="utf-8")


def test_architect_sees_nested_pages_not_stubs(repo: Path) -> None:
    script = repo / ".claude" / "skills" / "skill-architect" / "scripts" / "architect_skills.py"
    moved = subprocess.run(
        [sys.executable, str(script), "split", "billing-invoice-export", "--heading", "Export steps"],
        capture_output=True,
        encoding="utf-8",
    )
    assert moved.returncode == 0 and "dry run" in moved.stdout


def test_guard_leaves_other_tools_alone(repo: Path) -> None:
    sg(repo, "learn", "forced", "never force push", "--when", "push --force", "--block")
    event = {"session_id": "s", "tool_name": "Write", "tool_input": {"content": "git push --force"}}
    assert sg(repo, "guard", stdin=json.dumps(event)).returncode == 0


def test_doctor_cross_checks_and_verdicts(repo: Path) -> None:
    skills = repo / ".agents" / "skills"
    write(
        skills / "one" / "SKILL.md", page("one", "First", "Never edit the ledger file.\n\nconda run python tools/x.py")
    )
    write(skills / "two" / "SKILL.md", page("two", "Second", "Always edit the ledger file.\n\nuv run tools/x.py"))
    out = sg(repo, "doctor").stdout
    assert "but always" in out and "x.py is run 2 ways" in out
    key = next(line.split()[0] for line in out.splitlines() if "but always" in line)
    sg(repo, "decide", key, "rejected")
    assert "but always" not in sg(repo, "doctor").stdout


def test_brief_warns_before_a_script_that_changes_things(repo: Path) -> None:
    write(repo / ".agents" / "skills" / "ledger-sync" / "scripts" / "wipe_ledger.py", '"""Delete ledger rows."""\n')
    out = sg(repo, "brief", "sync the ledger then wipe ledger rows").stdout
    assert "ask first, it changes things" in out


def test_purge_moves_reference_but_keeps_rules(repo: Path) -> None:
    big = (
        "## MUST FOLLOW\n" + "keep me\n" * 900 + "## Field notes\n[doc][d]\n" + "detail\n" * 2000 + "\n[d]: http://x\n"
    )
    target = repo / ".agents" / "skills" / "big" / "SKILL.md"
    write(target, page("big", "Big one", big))
    script = repo / ".claude" / "skills" / "skill-architect" / "scripts" / "architect_skills.py"
    subprocess.run([sys.executable, str(script), "purge", "--apply"], check=True, capture_output=True)
    left = target.read_text(encoding="utf-8")
    assert "keep me" in left and "detail\ndetail" not in left
    assert "reference/field-notes.md" in sg(repo, "brief", "big field notes detail").stdout
    assert "[d]: http://x" in (target.parent / "reference" / "field-notes.md").read_text(encoding="utf-8")


def test_stop_asks_once_for_a_correction_then_stays_quiet(repo: Path, tmp_path: Path) -> None:
    transcript = tmp_path / "session1.jsonl"
    rows = [
        {"type": "user", "message": {"content": text}}
        for text in ("export the invoices", "try again, wifi is back", "no, that is wrong")
    ]
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    event = json.dumps({"transcript_path": str(transcript)})
    first = json.loads(sg(repo, "stop", stdin=event).stdout)
    assert first["decision"] == "block" and "that is wrong" in first["reason"] and "wifi" not in first["reason"]
    assert sg(repo, "stop", stdin=event).stdout == ""


def test_stop_asks_for_a_skill_after_repeats_over_sessions(repo: Path, tmp_path: Path) -> None:
    reasons = []
    for session in ("a", "b", "c"):
        transcript = tmp_path / f"{session}.jsonl"
        calls = [
            {"type": "tool_use", "id": str(i), "name": "Bash", "input": {"command": "make ledger-report all"}}
            for i in range(3)
        ]
        rows = [
            {"type": "user", "message": {"content": "report"}},
            {"type": "assistant", "message": {"content": calls}},
        ]
        transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        reasons.append(sg(repo, "stop", stdin=json.dumps({"transcript_path": str(transcript)})).stdout)
    assert reasons[:2] == ["", ""] and "make ledger-report" in reasons[2]


def test_usage_counts_each_reply_once(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    folder = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(repo.resolve()))
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "type": "assistant",
        "timestamp": now,
        "message": {
            "id": "m1",
            "content": [{"type": "text", "text": "ok"}],
            "usage": {"input_tokens": 100, "output_tokens": 23},
        },
    }
    write(folder / "s.jsonl", (json.dumps(row) + "\n") * 3)
    out = sg(repo, "usage").stdout
    assert "**123 tokens** in 1 model calls, 1 sessions" in out


def test_stop_warns_the_user_once_about_a_heavy_session(repo: Path, tmp_path: Path) -> None:
    transcript = tmp_path / "big.jsonl"
    rows = [
        {"type": "user", "message": {"content": "export the invoices"}},
        {"type": "assistant", "message": {"id": "m", "content": [], "usage": {"cache_read_input_tokens": 200_000}}},
    ]
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    event = json.dumps({"transcript_path": str(transcript)})
    said = json.loads(sg(repo, "stop", stdin=event).stdout)
    assert "200,000 tokens" in said["systemMessage"] and "decision" not in said
    assert sg(repo, "stop", stdin=event).stdout == ""
    assert (repo / ".claude" / "skills" / "skillgraph" / "USAGE.md").exists()


def test_rewards_turn_a_route_around(repo: Path) -> None:
    ask = "zibble quorp yesterday"
    assert "skill ledger-sync" not in sg(repo, "brief", ask).stdout
    router = [
        sys.executable,
        "-c",
        "import sg, router; print(next(iter(router.Router(sg.load()).rank('" + ask + "'))))",
    ]
    here = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    sg(repo, "reward", ask, "ledger-sync", "1")
    assert subprocess.run(router, cwd=here, capture_output=True, encoding="utf-8").stdout.strip() == "ledger-sync"


def state(repo: Path) -> dict:
    return json.loads(sg(repo, "state").stdout)


def rc(repo: Path, *args: str) -> subprocess.CompletedProcess:
    script = repo / ".claude" / "skills" / "review-comments" / "scripts" / "review_comments.py"
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, encoding="utf-8")


def test_told_mistake_can_be_reworded_and_forgotten(repo: Path) -> None:
    sg(repo, "learn", "exported twice", "check the flag first")
    first = state(repo)["mistakes"][0]
    assert sg(repo, "amend", first["id"], "exported\nthree times", "read the flag").returncode == 0
    new = state(repo)["mistakes"][0]
    assert (new["what"], new["rule"]) == ("exported three times", "read the flag")
    assert sg(repo, "forget", first["id"]).returncode != 0  # the old id no longer names a row
    sg(repo, "forget", new["id"])
    after = state(repo)
    assert after["mistakes"] == [] and any(row["kind"] == "forgotten" for row in after["history"])


def test_comment_follows_its_lines_and_waits_for_a_yes(repo: Path) -> None:
    file = ".agents/skills/ledger-sync/SKILL.md"
    key = rc(repo, "add", "ledger-sync", "explain this", "--file", file, "--lines", "6").stdout.strip()
    page_file = repo / file
    page_file.write_text(
        page_file.read_text(encoding="utf-8").replace("## Sync", "new line\n\n## Sync"), encoding="utf-8"
    )
    assert f'{file}:8-8 "## Sync": explain this' in rc(repo, "hook").stdout
    assert key in sg(repo, "brief", "sync the ledger").stdout
    rc(repo, "answer", key, "explained")
    said = rc(repo, "hook").stdout
    assert "Ask the user whether to resolve" in said and "answered: explained" in said
    rc(repo, "resolve", key)
    assert rc(repo, "hook").stdout == "" and state(repo)["comments"] == []
    assert any(row["kind"] == "comment" for row in state(repo)["history"])
    assert rc(repo, "add", "ledger-sync", "x", "--file", file, "--lines", "999").returncode != 0


def test_install_adds_the_comment_hook_once(repo: Path) -> None:
    subprocess.run([sys.executable, str(ENGINE), "install", str(repo)], check=True, capture_output=True)
    hooks = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    assert [len(hooks[e]) for e in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")] == [1, 1, 1, 1]


def test_correction_sent_while_the_agent_worked_is_told_once(repo: Path, tmp_path: Path) -> None:
    session = tmp_path / "live.jsonl"
    typed = {"type": "user", "message": {"content": "export the invoices"}}
    queued = {"type": "queued_command", "prompt": "hey we dont need find pod", "origin": {"kind": "human"}}
    rows = [typed, {"type": "attachment", "attachment": queued}]
    session.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    said = sg(repo, "stop", stdin=json.dumps({"transcript_path": str(session)})).stdout
    assert "hey we dont need find pod" in said
    assert "find pod" not in sg(repo, "stop", stdin=json.dumps({"transcript_path": str(session)})).stdout
    again = {"type": "attachment", "attachment": queued | {"prompt": "no, i said the other one"}}
    session.write_text("\n".join(map(json.dumps, [*rows, again])), encoding="utf-8")
    assert "the other one" in sg(repo, "stop", stdin=json.dumps({"transcript_path": str(session)})).stdout


def test_the_repos_name_and_two_shared_words_are_not_enough(repo: Path) -> None:
    sg(repo, "learn", "invoice export ran twice", "check the lock file first")
    assert "past  [mistake]" in sg(repo, "brief", "the invoice export ran again").stdout
    assert "past  [mistake]" not in sg(repo, "brief", "check the weather").stdout
    named = " ".join(re.split(r"[^A-Za-z0-9]+", repo.name))
    assert "skill billing" not in sg(repo, "brief", f"{named} is a user").stdout


@pytest.mark.parametrize(
    ("said", "corrects"),
    [
        ("hey we dont need find pod", True),
        ("i said to copy the architecture and features", True),
        ("no no, do work in skillgraph", True),
        ("nahi, yeh wala", True),
        ("yeh galat hai", True),
        ("i meant the other repo", True),
        ("yes commit push skillgraph", False),
        ("nice", False),
        ("try again the url, i changed the wifi", False),
    ],
)
def test_what_counts_as_a_correction(said: str, corrects: bool) -> None:
    code = "import sg, sys; print(bool(sg.PUSHBACK.search(sys.argv[1])))"
    done = subprocess.run([sys.executable, "-c", code, said], cwd=ENGINE.parent, capture_output=True, encoding="utf-8")
    assert done.stdout.strip() == str(corrects)


def test_a_suggested_skill_earns_half(repo: Path, tmp_path: Path) -> None:
    code = (
        "import sg, sys, json; from pathlib import Path; sg.route = lambda *a, **k: ['ledger-sync']; "
        "sg.review(sg.load(), [Path(sys.argv[1])]); print(sg.LOG.read_text(), end='')"
    )
    calls = [
        {"type": "tool_use", "id": str(i), "name": "Skill", "input": {"skill": name}}
        for i, name in enumerate(["ledger-sync", "billing-invoice-export"])
    ]
    rows = [
        {"type": "user", "message": {"content": "sync the ledger"}},
        {"type": "assistant", "message": {"content": calls}},
    ]
    session = tmp_path / "s.jsonl"
    session.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    here = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    done = subprocess.run([sys.executable, "-c", code, str(session)], cwd=here, capture_output=True, encoding="utf-8")
    scores = {row["skill"]: row["score"] for row in map(json.loads, done.stdout.splitlines())}
    assert scores == {"ledger-sync": 0.5, "billing-invoice-export": 1}


def test_a_file_as_new_as_the_index_rebuilds_it(repo: Path) -> None:
    sg(repo, "build")
    data = repo / ".claude" / "skills" / "skillgraph"
    sg(repo, "learn", "exported the invoices twice", "check the lock file first")
    same = (data / "graph.json").stat().st_mtime_ns
    os.utime(data / "mistakes.md", ns=(same, same))
    assert "lock file" in sg(repo, "brief", "export the invoices twice").stdout


def test_doctor_reads_all_pages_of_a_skill(repo: Path) -> None:
    folder = repo / ".claude" / "skills" / "reels"
    write(folder / "SKILL.md", page("reels", "Cut reels", "See the crew.\n\nIf `tools/extra.md` exists, read it."))
    write(folder / "crew" / "editor.md", "Run place_clip to set a clip.\n")
    write(folder / "scripts" / "place_clip.py", "print(1)\n")
    write(folder / "scripts" / "forgotten.py", "print(1)\n")
    found = sg(repo, "doctor").stdout
    assert "scripts/forgotten.py" in found
    assert "place_clip" not in found and "tools/extra.md" not in found
