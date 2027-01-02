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


def typed(repo: Path, words: str) -> str:
    return json.loads(sg(repo, "hook", stdin=json.dumps({"prompt": f"/skillgraph {words}"})).stdout)["reason"]


def prompt(repo: Path, words: str, session: str = "p") -> str:
    return sg(repo, "hook", stdin=json.dumps({"prompt": words, "session_id": session})).stdout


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
    asked = sg(repo, "learn", "pushed by force", "never force push", "--when", "push --force", "--block").stdout

    def call(command: str) -> subprocess.CompletedProcess:
        event = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": command}}
        return sg(repo, "guard", stdin=json.dumps(event))

    assert call("git push --force").returncode == 0, "a proposal must not refuse"
    assert "waits for the user" in asked and "--force" in typed(repo, "approve")
    assert "now refuses" in typed(repo, "approve never-force-push")
    assert "back it up first" in call("psql -c 'DROP TABLE x'").stdout
    assert call("psql -c 'DROP TABLE x'").stdout == ""
    for _ in range(2):
        refused = call("git push --force")
        assert refused.returncode == 2 and "never force push" in refused.stderr
    assert "PreToolUse" in (repo / ".claude" / "settings.json").read_text(encoding="utf-8")
    typed(repo, "reject never-force-push")
    assert call("git push --force").returncode == 0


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
    typed(repo, "approve never-force-push")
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
    assert [len(hooks[e]) for e in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")] == [2, 1, 1, 1]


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
        "import sg, sys, json; from pathlib import Path; "
        "sg.review(sg.load(), [Path(sys.argv[1])]); print(sg.LOG.read_text(), end='')"
    )
    calls = [
        {"type": "tool_use", "id": str(i), "name": "Skill", "input": {"skill": name}}
        for i, name in enumerate(["ledger-sync", "billing-invoice-export"])
    ]
    rows = [
        {"type": "user", "message": {"content": "sync the ledger"}},
        {"attachment": {"type": "hook_success", "content": "skillgraph (open only):\nskill ledger-sync  x"}},
        {"type": "assistant", "message": {"content": calls}},
    ]
    session = tmp_path / "s.jsonl"
    session.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    here = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    done = subprocess.run([sys.executable, "-c", code, str(session)], cwd=here, capture_output=True, encoding="utf-8")
    scores = {row["skill"]: row["score"] for row in map(json.loads, done.stdout.splitlines())}
    assert scores == {"ledger-sync": 0.5, "billing-invoice-export": 1}


def session_rows(*turns_: tuple[str, str, list[dict]]) -> str:
    """(what the user said, the skill the brief named, the tool calls made) per request."""
    rows: list[dict] = []
    for said, named, calls in turns_:
        rows.append({"type": "user", "timestamp": "2026-01-02T03:04:05Z", "message": {"content": said}})
        if named:
            text = f"skillgraph (open only):\nskill {named}  x"
            rows.append({"attachment": {"type": "hook_success", "content": text}})
        parts = [{"type": "tool_use", "id": f"{len(rows)}-{i}", **call} for i, call in enumerate(calls)]
        rows.append({"type": "assistant", "message": {"content": parts}})
    return "\n".join(map(json.dumps, rows)) + "\n"


def logged(repo: Path) -> list[tuple[str, str, str]]:
    log = repo / ".claude" / "skills" / "skillgraph" / "log.jsonl"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
    return [(row["id"].split(":")[1], row["skill"], row["result"]) for row in rows if row.get("result")]


CAT = {"name": "Bash", "input": {"command": "cat .claude/skills/ledger-sync/SKILL.md | head -50"}}
LS = {"name": "Bash", "input": {"command": "ls"}}


def test_hits_and_misses_are_recorded_while_the_session_runs(repo: Path, tmp_path: Path) -> None:
    session = tmp_path / "live.jsonl"
    event = json.dumps({"transcript_path": str(session)})
    first = ("sync the ledger today", "ledger-sync", [LS])
    unused = ("export the invoices", "billing-invoice-export", [LS])
    session.write_text(session_rows(first, unused), encoding="utf-8")
    sg(repo, "stop", stdin=event)
    assert logged(repo) == [], "both may still be opened"
    session.write_text(session_rows(first, unused, ("go on with it", "", [CAT])), encoding="utf-8")
    said = json.loads(sg(repo, "stop", stdin=event).stdout)
    assert said == {"systemMessage": "skillgraph: ledger-sync +0.5 (named and used)"}, "for the user, not the agent"
    assert sg(repo, "stop", stdin=event).stdout == "", "said once"
    assert logged(repo) == [("0", "ledger-sync", "hit")], "once, also when only a shell command opened it"
    more = ("and now the next", "", [LS])
    session.write_text(session_rows(first, unused, ("go on with it", "", [CAT]), more), encoding="utf-8")
    assert "billing-invoice-export -0.5 (named, not used)" in sg(repo, "stop", stdin=event).stdout
    assert logged(repo)[1:] == [("1", "billing-invoice-export", "miss")]
    assert "hits 1 (50%), misses 1" in sg(repo, "eval").stdout


def test_each_message_gets_its_own_result(repo: Path, tmp_path: Path) -> None:
    def queued(text: str, kind: str = "human") -> dict:
        return {"attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": kind}}}

    def named(skill: str) -> dict:
        return {"attachment": {"type": "hook_success", "content": f"skillgraph (open only):\nskill {skill}  x"}}

    def calls(call: dict) -> dict:
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", **call}]}}

    doctor = {"name": "Skill", "input": {"skill": "skill-doctor"}}
    rows = [
        {"type": "user", "timestamp": "2026-01-02T03:04:05Z", "message": {"content": "yes"}},
        queued("sync the ledger today"),
        named("ledger-sync"),
        queued("export the invoices"),
        named("billing-invoice-export"),
        queued("<task-notification>x</task-notification>", "task-notification"),
        named("tool-smith"),
        calls(CAT),
        queued("check whether pages are stale"),
        calls(doctor),
    ]
    session = tmp_path / "mid.jsonl"
    session.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    sg(repo, "review", "--hook", stdin=json.dumps({"transcript_path": str(session)}))
    log = repo / ".claude" / "skills" / "skillgraph" / "log.jsonl"
    found = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(r["task"], r["skill"], r["result"]) for r in found] == [
        ("sync the ledger today", "ledger-sync", "hit"),
        ("export the invoices", "billing-invoice-export", "miss"),
        ("check whether pages are stale", "skill-doctor", "found"),
    ]


def test_a_message_no_skill_fits_records_nothing(repo: Path, tmp_path: Path) -> None:
    session = tmp_path / "new.jsonl"
    session.write_text(session_rows(("who won the cricket match", "", [LS])), encoding="utf-8")
    sg(repo, "review", "--hook", stdin=json.dumps({"transcript_path": str(session)}))
    assert logged(repo) == []


def test_rewards_can_be_turned_off_and_keep_the_log(repo: Path, tmp_path: Path) -> None:
    data = repo / ".claude" / "skills" / "skillgraph"
    write(data / "config.json", '{"rewards": {"enabled": false}}')
    row = {"date": "2026-01-02", "task": "t", "skill": "ledger-sync", "score": 0.5, "result": "hit"}
    row["id"] = "off:0:ledger-sync"
    write(data / "log.jsonl", json.dumps(row) + "\n")
    session = tmp_path / "off.jsonl"
    session.write_text(session_rows(("export the invoices", "billing-invoice-export", [LS])), encoding="utf-8")
    event = json.dumps({"transcript_path": str(session)})
    sg(repo, "stop", stdin=event)
    sg(repo, "review", "--hook", stdin=event)
    assert logged(repo) == [("0", "ledger-sync", "hit")]


def test_a_skill_that_does_not_stand_out_is_not_named(repo: Path) -> None:
    code = (
        "import sg\n"
        "class Even(sg.Router):\n"
        "    def rank(self, query, near=''):\n"
        "        return dict.fromkeys(super().rank(query, near), 0.1)\n"
        "g = sg.load()\n"
        "print([bool(sg.named(g, q, router=r(g))) for q in ('reconcile the accounts', 'run billing invoice export')"
        " for r in (sg.Router, Even)])"
    )
    here = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    rows = {"tasks": {"ledger-sync": ["reconcile accounts ledger"]}, "test": []}
    write(repo / ".claude" / "skills" / "skillgraph" / "curated.json", json.dumps(rows))
    done = subprocess.run([sys.executable, "-c", code], cwd=here, capture_output=True, encoding="utf-8")
    assert done.stdout.strip() == "[True, False, True, True]", done.stderr


def test_the_end_of_a_session_settles_what_still_waits(repo: Path, tmp_path: Path) -> None:
    session = tmp_path / "over.jsonl"
    rows = session_rows(("sync the ledger today", "ledger-sync", [LS]), ("read our doctor page", "", [CAT]))
    session.write_text(rows.replace("skills/ledger-sync", "skills/skill-doctor"), encoding="utf-8")
    log = repo / ".claude" / "skills" / "skillgraph" / "log.jsonl"
    guess = {"date": "2026-01-02", "task": "t", "skill": "ledger-sync", "score": -1}
    kept = guess | {"id": "another:0:ledger-sync"}
    old = [guess | {"id": "over:0:ledger-sync"}, kept, guess]
    log.write_text("".join(json.dumps(r) + "\n" for r in old), encoding="utf-8")
    sg(repo, "review", "--hook", stdin=json.dumps({"transcript_path": str(session)}))
    assert logged(repo) == [("0", "ledger-sync", "miss"), ("1", "skill-doctor", "found")]
    assert len(log.read_text(encoding="utf-8").splitlines()) == 4, "an older version's guess about this session went"


def test_a_session_closed_before_its_first_prompt_is_not_reviewed(repo: Path, tmp_path: Path) -> None:
    data = repo / ".claude" / "skills" / "skillgraph"
    (data / "REVIEW.md").write_text("the last review\n", encoding="utf-8")
    for event in ({"transcript_path": str(tmp_path / "never-written.jsonl")}, {}):
        done = subprocess.run(
            [sys.executable, str(data / "scripts" / "sg.py"), "review", "--hook"],
            input=json.dumps(event),
            cwd=repo,
            capture_output=True,
            encoding="utf-8",
        )
        assert (done.returncode, done.stderr) == (0, "")
    assert (data / "REVIEW.md").read_text(encoding="utf-8") == "the last review\n"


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


def git(folder: Path, *args: str) -> None:
    quiet = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "protocol.file.allow=always"]
    subprocess.run(["git", *quiet, *args], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def meta(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The same repo with a real submodule, a package with skills, and somebody else's clone."""
    source = tmp_path_factory.mktemp("source")
    skills = source / ".claude" / "skills"
    write(skills / "zebra-cache" / "SKILL.md", page("zebra-cache", "Flush the zebra", "## Flush\n"))
    write(skills / "ledger-sync" / "SKILL.md", page("ledger-sync", "Sync quokka", "## Quokka\n"))
    git(source, "init", "-q")
    git(source, "add", ".")
    git(source, "commit", "-qm", "first")
    git(repo, "init", "-q")
    git(repo, "submodule", "add", "-q", source.as_posix(), "backend")
    package = repo / "packages" / "ui" / ".claude" / "skills"
    write(package / "walrus" / "SKILL.md", page("walrus", "Paint walrus", "## Paint\n"))
    clone = repo / "tools" / "borrowed"
    write(clone / ".claude" / "skills" / "intruder" / "SKILL.md", page("intruder", "Narwhal things", "## Narwhal\n"))
    git(clone, "init", "-q")
    return repo


def test_a_plain_repo_has_no_parts(repo: Path) -> None:
    out = sg(repo, "repos").stdout
    assert "is a single repo" in out and len(out.splitlines()) == 2


def test_inspects_a_repo_of_repos(meta: Path) -> None:
    out = sg(meta, "repos").stdout
    assert "is a repo of repos" in out
    assert "backend  (submodule)  2 skills" in out and "packages/ui  (package)  1 skills" in out
    assert "tools/borrowed  (separate clone)  not used" in out
    assert "backend/.claude/skills/zebra-cache/SKILL.md" in sg(meta, "brief", "flush zebra cache").stdout
    assert "intruder" not in sg(meta, "brief", "narwhal things intruder").stdout
    # The same name in two repos stays two skills.
    skills = {s["name"]: s["repo"] for s in state(meta)["skills"]}
    assert skills["backend:ledger-sync"] == "backend" and skills["ledger-sync"] == meta.name


def test_a_plain_folder_of_clones_uses_them(repo: Path) -> None:
    write(
        repo / "api" / ".claude" / "skills" / "zebra-cache" / "SKILL.md", page("zebra-cache", "Flush it", "## Flush\n")
    )
    git(repo / "api", "init", "-q")
    assert "api  (separate clone)  1 skills" in sg(repo, "repos").stdout


def test_the_part_being_worked_in_leads(meta: Path, tmp_path: Path) -> None:
    def first(**event: str) -> str:
        said = json.dumps({"prompt": "please run the ledger sync now"} | event)
        return sg(meta, "hook", stdin=said).stdout.splitlines()[1]

    assert ".agents/skills/ledger-sync" in first()
    assert "backend/.claude/skills/ledger-sync" in first(cwd=str(meta / "backend"))
    call = {"type": "tool_use", "name": "Edit", "input": {"file_path": str(meta / "backend" / "src" / "a.py")}}
    write(tmp_path / "s.jsonl", json.dumps({"message": {"content": [call]}}) + "\n")
    assert "backend/.claude/skills/ledger-sync" in first(transcript_path=str(tmp_path / "s.jsonl"))


def test_what_is_learned_stays_with_its_part(meta: Path) -> None:
    ledger = meta / "backend" / ".claude" / "skills" / "skillgraph" / "mistakes.md"
    sg(meta, "learn", "flushed the wrong zebra herd", "count the herd first", "--skill", "zebra-cache")
    assert "wrong zebra herd" in ledger.read_text(encoding="utf-8")
    told = next(m for m in state(meta)["mistakes"] if "zebra herd" in m["what"])
    assert told["repo"] == "backend"
    assert sg(meta, "amend", told["id"], "flushed another herd", "count twice").returncode == 0
    assert "count twice" in ledger.read_text(encoding="utf-8")
    sg(meta, "new", "herd-count", "Count the herd", "how many zebras", "--repo", "backend")
    assert (meta / "backend" / ".claude" / "skills" / "herd-count" / "SKILL.md").is_file()
    assert "herd-count" in sg(meta, "brief", "herd count: how many zebras").stdout
    shared = meta / ".claude" / "skills" / "skillgraph" / "mistakes.md"
    sg(meta, "learn", "shared thing went wrong", "do it right", "--repo", "main")
    assert "shared thing" in shared.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("command", "about"),
    [
        ("cat /d/shop/backend/src/a.rs", ["backend"]),
        ("cd backend && cargo check", ["backend"]),
        ("git -C D:/shop/backend status", ["backend"]),
        ("ls ./backend/src", ["backend"]),
        ("cat /d/other/backend/src/a.rs", []),
        ("ls my-backend/src backend-old/src", []),
    ],
)
def test_which_part_a_command_is_about(command: str, about: list[str]) -> None:
    sys.path.insert(0, str(ENGINE.parent))
    import repos

    assert repos.named(command, ["backend"], Path("D:/shop")) == about


def test_scan_says_what_changed(meta: Path) -> None:
    def scan() -> str:
        answer = json.loads(sg(meta, "hook", stdin=json.dumps({"prompt": "/skillgraph scan"})).stdout)
        assert answer["decision"] == "block"
        return answer["reason"]

    scan()  # what the fixture added after the install
    assert "No changes since" in scan()
    # A submodule added, a skill removed, a mistake recorded.
    git(meta / "tools" / "borrowed", "add", ".")
    git(meta / "tools" / "borrowed", "commit", "-qm", "first")
    git(meta, "submodule", "add", "-q", (meta / "tools" / "borrowed").as_posix(), "extra")
    (meta / "packages" / "ui" / ".claude" / "skills" / "walrus" / "SKILL.md").unlink()
    assert "walrus" not in sg(meta, "brief", "paint the walrus").stdout
    sg(meta, "learn", "flushed the wrong zebra herd", "count the herd first", "--repo", "backend")
    git(meta / "backend", "commit", "--allow-empty", "-qm", "second")
    out = scan()
    assert "set up skillgraph in: extra" in out
    assert (meta / "extra" / ".claude" / "skills" / "skillgraph" / "mistakes.md").is_file()
    assert not (meta / "tools" / "borrowed" / ".claude" / "skills" / "skillgraph").exists()
    assert "repos added: extra" in out and "skills removed: walrus" in out
    assert "new mistake:" in out and "zebra herd" in out and "backend: 1 new commits" in out


@pytest.mark.parametrize("typed", ["/skillgraph", "/skillgraph help ", "/skillgraph:help"])
def test_help_is_answered_without_a_model_call(repo: Path, typed: str) -> None:
    answer = json.loads(sg(repo, "hook", stdin=json.dumps({"prompt": typed})).stdout)
    assert answer["decision"] == "block"
    assert "/skillgraph dashboard" in answer["reason"]
    assert (repo / ".claude" / "commands" / "skillgraph" / "scan.md").is_file()


def test_a_tip_is_shown_at_a_new_session_only(repo: Path) -> None:
    assert "not set up yet" in sg(repo, "hint", stdin=json.dumps({"source": "startup"})).stdout
    sg(repo, "scan")
    said = json.loads(sg(repo, "hint", stdin=json.dumps({"source": "startup"})).stdout)
    assert said["systemMessage"].startswith("skillgraph tip: ")
    assert sg(repo, "hint", stdin=json.dumps({"source": "compact"})).stdout == ""
    hooks = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    assert any(h["command"].endswith("sg.py\" hint") or h["command"].endswith("sg.py hint")
               for group in hooks["SessionStart"] for h in group["hooks"])


def test_both_editors_get_menu_commands_that_run(repo: Path) -> None:
    for editor in (".claude", ".opencode"):
        for name in ("help", "init", "scan", "dashboard", "dashboard-stop", "learn", "usage", "doctor", "architect",
                     "tools", "approve", "reject", "me"):
            text = (repo / editor / "commands" / "skillgraph" / f"{name}.md").read_text(encoding="utf-8")
            assert text.startswith('---\ndescription: "')
    assert "/skillgraph scan" in sg(repo, "help").stdout
    assert (repo / ".opencode" / "commands" / "skillgraph.md").is_file()


def test_opencode_help_does_not_claim_to_be_free(repo: Path) -> None:
    said = sg(repo, "help", "opencode").stdout
    assert "/skillgraph scan" in said and "no tokens" not in said and "approve" not in said


def test_a_weak_match_names_no_skill_but_keeps_the_mistake(repo: Path) -> None:
    sg(repo, "learn", "uploaded the customer photo unscaled", "resize photos before upload")
    said = prompt(repo, "upload the customer photo, then sync")
    assert "\nskill " not in said and "-> resize photos before upload" in said


def test_a_skill_that_worked_earns_its_name(repo: Path) -> None:
    ask = "sync month end totals with accounts"
    assert "skill ledger-sync" not in prompt(repo, ask)
    for task in ("sync month end totals", "sync month end totals with accounts", "month end totals sync accounts") * 3:
        sg(repo, "reward", task, "ledger-sync", "1")
    assert "skill ledger-sync" in prompt(repo, ask, "later")


def test_a_repeat_is_counted_and_becomes_a_proposal(repo: Path) -> None:
    sg(repo, "learn", "exported invoices without the date filter", "always pass the date filter")
    twin = sg(repo, "learn", "exported invoices again without a date filter", "pass the date filter").stdout
    key = re.search(r"sg\.py again (\w+)", twin)[1]
    assert "sg.py again" not in sg(repo, "learn", "painted the shed green", "ask for the colour").stdout
    assert "happened 2 times" in sg(repo, "again", key, "--when", "export .*invoices").stdout
    assert "always pass the date filter" in typed(repo, "approve")
    assert "[mistake x2]" in prompt(repo, "export invoices with a date filter")
    sg(repo, "scan")
    assert "wait for your yes or no" in sg(repo, "hint", stdin=json.dumps({"source": "startup"})).stdout
    sg(repo, "amend", key, "exported invoices without the date filter", "pass --since")
    assert "[mistake x2]" in prompt(repo, "export invoices with a date filter", "after")
    assert "not a regex" in sg(repo, "again", key, "--when", "(").stderr


def test_pushback_asks_whose_mistake_it_is(repo: Path) -> None:
    assert "Whose mistake" in prompt(repo, "no, i said it is already deployed")
    assert "Whose mistake" not in prompt(repo, "no, i said it is already deployed"), "once a session"
    assert "Whose mistake" not in prompt(repo, "please deploy the website", "calm")
    assert "Whose mistake" not in sg(repo, "brief", "no, i said it is already deployed").stdout


@pytest.mark.parametrize(
    ("said", "told"),
    [
        ("the backup is already deleted, run the cleanup", "Look before"),
        ("you just test on the main repo", "narrowed the task"),
        ("why does the export have two dates", ""),
        ("please deploy the website tonight", ""),
    ],
)
def test_a_moment_gets_its_line(repo: Path, said: str, told: str) -> None:
    out = prompt(repo, said)
    assert told in out if told else "user  " not in out


def test_what_the_user_means_is_shown_to_claude_alone(repo: Path) -> None:
    sg(repo, "user", "means", "relax it", "change it now, do not explain")
    sg(repo, "user", "mixup", "folder ab10 equals folder ab01", "last letters differ", "compare letter by letter")
    assert "change it now" in prompt(repo, "Relax it")
    assert prompt(repo, "relax it") == ""
    assert "change it now" not in prompt(repo, "relaxation", "other")
    ask = "folder ab10 versus ab01 please"
    assert "look first" in prompt(repo, ask)
    for command in (["brief", ask], ["brief", "relax it please now"], ["state"]):
        assert "last letters" not in (out := sg(repo, *command).stdout) and "change it now" not in out
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    private = ".claude/skills/skillgraph/about-user.jsonl"
    ignored = subprocess.run(["git", "check-ignore", private], cwd=repo, check=False)
    assert ignored.returncode == 0
    sg(repo.parent / repo.name, "install", str(repo))
    key = re.search(r"(\w{6})  mixed up", typed(repo, "me"))[1]
    typed(repo, f"me forget {key}")
    assert "mixed up" not in typed(repo, "me") and "relax it" in typed(repo, "me")


def test_install_from_an_installed_copy_names_the_targets_python(repo: Path, tmp_path: Path) -> None:
    command = repo / ".claude" / "commands" / "skillgraph" / "usage.md"
    command.write_text(command.read_text(encoding="utf-8").replace("`python", "`./gone/python.exe"), encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    sg(repo, "install", str(other))
    assert "gone" not in (other / ".claude" / "commands" / "skillgraph" / "usage.md").read_text(encoding="utf-8")


def test_help_the_menu_and_install_sh_name_the_same_commands(repo: Path) -> None:
    router = ENGINE.parents[4]
    listed = set(re.findall(r"^  /skillgraph (\w+(?: stop)?)", sg(repo, "help").stdout, re.M))
    menu = {f.stem.replace("-", " ") for f in (router / ".claude" / "commands" / "skillgraph").glob("*.md")}
    assert listed == menu
    script = (router / "install.sh").read_text(encoding="utf-8")
    shipped = {f.relative_to(router).as_posix() for f in router.rglob("*.md") if "commands" in f.parts}
    assert shipped <= set(re.findall(r"\S+\.md", script))


@pytest.mark.parametrize(
    ("typed", "told"),
    [
        ("/skillgraph docter", "/skillgraph doctor"),
        ("/skillgraph tokens", "/skillgraph usage"),
        ("/skillgraph architecture main", "/skillgraph architect main"),
        ("/skillgraph doctor nowhere", "Repos: main"),
        ("/skillgraph scan main", "always covers every repo"),
    ],
)
def test_a_wrong_call_is_told_what_to_type(repo: Path, typed: str, told: str) -> None:
    answer = json.loads(sg(repo, "hook", stdin=json.dumps({"prompt": typed})).stdout)
    assert answer["decision"] == "block" and told in answer["reason"]


@pytest.mark.parametrize("typed", ["/skillgraph doctor", "/skillgraph doctor main", "/skillgraph:architect ledger-sync",
                                   "/skillgraph architect purge", "/skillgraph learn", "/skillgraph why is it slow"])
def test_a_right_call_or_a_request_reaches_the_agent(repo: Path, typed: str) -> None:
    assert '"decision"' not in sg(repo, "hook", stdin=json.dumps({"prompt": typed})).stdout


def test_doctor_on_one_repo_or_skill(repo: Path) -> None:
    everything = sg(repo, "doctor").stdout.splitlines()
    one = sg(repo, "doctor", "ledger-sync").stdout.splitlines()
    assert all("ledger-sync" in line for line in one if line != "no findings")
    assert sg(repo, "doctor", "main").stdout.splitlines() == everything
    assert "No repo or skill" in sg(repo, "doctor", "nowhere").stderr


def test_a_suggestion_is_made_once_per_session_until_compaction(repo: Path) -> None:
    def ask(session: str) -> str:
        return prompt(repo, "billing invoice export steps", session)

    assert "skill billing-invoice-export" in ask("one")
    assert ask("one") == ""
    assert "skill billing-invoice-export" in ask("two")
    sg(repo, "hint", stdin=json.dumps({"source": "compact", "session_id": "one"}))
    assert "skill billing-invoice-export" in ask("one")


@pytest.mark.parametrize("typed", ["yes that is right, very good", "no, it is fine already"])
def test_small_talk_gets_no_brief(repo: Path, typed: str) -> None:
    assert sg(repo, "hook", stdin=json.dumps({"prompt": typed})).stdout == ""


def test_init_writes_settings_and_scan_obeys_them(meta: Path) -> None:
    data = meta / ".claude" / "skills" / "skillgraph"
    (data / "config.json").unlink(missing_ok=True)
    said = typed(meta, "init")
    assert "repo backend: on" in said and "/skillgraph scan" in said
    config = json.loads((data / "config.json").read_text(encoding="utf-8"))
    assert config["rewards"] == {"enabled": True}
    del config["rewards"]
    write(data / "config.json", json.dumps(config))
    typed(meta, "init")
    config = json.loads((data / "config.json").read_text(encoding="utf-8"))
    assert config["rewards"] == {"enabled": True}, "a config from before the switch gets it"
    assert config["dashboard"] == {"enabled": True} and config["repos"]["backend"] is True
    config["repos"]["backend"] = False
    write(data / "config.json", json.dumps(config))
    assert "your settings stay" in typed(meta, "init")
    assert json.loads((data / "config.json").read_text(encoding="utf-8")) == config
    assert "turned off in config.json" in sg(meta, "scan").stdout


def test_the_dashboard_can_be_turned_off(repo: Path) -> None:
    write(repo / ".claude" / "skills" / "skillgraph" / "config.json", '{"dashboard": {"enabled": false}}')
    assert "dashboard is off" in typed(repo, "dashboard")
    assert "dashboard is off" in sg(repo, "dashboard").stdout


def test_old_yaml_settings_are_converted_not_ignored(repo: Path) -> None:
    pytest.importorskip("yaml")
    config = repo / ".claude" / "skills" / "skillgraph" / "config.yaml"
    write(config, "repos_skip: [vendor]  # not ours\n")
    config.with_suffix(".json").unlink()
    assert "install.sh" in sg(repo, "brief", "anything at all").stderr
    subprocess.run([sys.executable, str(ENGINE), "install", str(repo)], check=True, capture_output=True)
    assert json.loads(config.with_suffix(".json").read_text(encoding="utf-8"))["repos_skip"] == ["vendor"]
    assert sg(repo, "brief", "anything at all").returncode == 0


def test_days_outlive_the_transcripts(repo: Path) -> None:
    code = (
        "import usage;from datetime import datetime as d;from collections import Counter as C;"
        "usage.keep({'2026-01-01':C(calls=9),'2026-01-02':C(calls=5)},d(2025,12,31).timestamp());"
        "usage.keep({'2026-01-02':C(calls=1),'2026-01-03':C(calls=2)},d(2026,1,2,12).timestamp());"
        "print(usage.DAYS.read_text())"
    )
    scripts = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    done = subprocess.run([sys.executable, "-c", code], cwd=scripts, capture_output=True, encoding="utf-8")
    assert [json.loads(row)["calls"] for row in done.stdout.split("\n") if row] == [9, 5, 2]


def test_usage_counts_suggested_and_opened_skills(repo: Path, tmp_path: Path) -> None:
    code = (
        "import json,sys,usage;from pathlib import Path;"
        "f=usage.study(Path(sys.argv[1]),0);print(json.dumps(f['offers']))"
    )
    now = datetime.now(timezone.utc).isoformat()
    brief = {"type": "hook_success", "content": "skillgraph (open only):\nskill a-one  x\nskill b-two  y"}
    opened = {"file_path": "C:\\r\\.claude\\skills\\a-one\\SKILL.md"}
    use = {"type": "tool_use", "id": "1", "name": "Read", "input": opened}
    answer = {"timestamp": now, "type": "assistant", "message": {"content": [use]}}
    rows = [{"timestamp": now, "attachment": brief}, answer]
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    scripts = repo / ".claude" / "skills" / "skillgraph" / "scripts"
    done = subprocess.run([sys.executable, "-c", code, str(log)], cwd=scripts, capture_output=True, encoding="utf-8")
    assert [(o["skills"], o["opened"]) for o in json.loads(done.stdout)] == [(2, 1)]


def test_only_a_changed_skill_is_indexed_again(repo: Path) -> None:
    code = (
        "import json,sg,router;done=[];real=router.weigh;"
        "sg.weigh=lambda n,s:(done.append(n),real(n,s))[1];g=sg.build();"
        "again={n:real(n,s) for n,s in g['skills'].items()};"
        "print(json.dumps([done,all(dict(again[n])==dict(s['bag']) for n,s in g['skills'].items())]))"
    )
    scripts = repo / ".claude" / "skills" / "skillgraph" / "scripts"

    def build() -> list:
        done = subprocess.run([sys.executable, "-c", code], cwd=scripts, capture_output=True, encoding="utf-8")
        return json.loads(done.stdout)

    build()
    assert build() == [[], True]
    write(repo / ".agents" / "skills" / "ledger-sync" / "SKILL.md", page("ledger-sync", "Sync the walrus", "## Sync"))
    assert build() == [["ledger-sync"], True]
    assert "skill ledger-sync" in sg(repo, "brief", "sync the walrus ledger").stdout


def test_agent_that_starts_is_told_the_mistakes(repo: Path) -> None:
    assert sg(repo, "agent", stdin="{}").stdout == ""
    sg(repo, "learn", "exported twice", "check the flag first")
    said = json.loads(sg(repo, "agent", stdin="{}").stdout)["hookSpecificOutput"]
    assert said["hookEventName"] == "SubagentStart" and "check the flag first" in said["additionalContext"]
