"""The dashboard reads and writes a repo only through its installed engine."""

import asyncio
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi import HTTPException

from skillgraph.web import dashboard

ENGINE = Path(__file__).parents[1] / "router" / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"


def test_reads_an_installed_repo_and_saves_a_comment(tmp_path: Path) -> None:
    subprocess.run([sys.executable, str(ENGINE), "install", str(tmp_path)], check=True, capture_output=True)
    dashboard.run_engine(tmp_path, "add", "--about=", "--", "repo", "- starts with a dash")
    found = dashboard.read_state(tmp_path)
    assert [c["text"] for c in found["comments"]] == ["- starts with a dash"]
    assert {s["name"] for s in found["skills"]} >= {"skillgraph", "review-comments"}
    assert dashboard.create_dashboard(str(tmp_path))


def test_what_is_kept_about_you_is_added_and_deleted(tmp_path: Path) -> None:
    subprocess.run([sys.executable, str(ENGINE), "install", str(tmp_path)], check=True, capture_output=True)
    dashboard.run_engine(tmp_path, "user", "means", "--", "ship it", "- commit and push")
    dashboard.run_engine(tmp_path, "user", "mixup", "--", "port 80 is open", "it was closed", "curl it")
    told = dashboard.read_all(tmp_path)
    assert [r["kind"] for r in told["about"]] == ["means", "mixup"]
    assert "about" not in dashboard.read_state(tmp_path)
    ui = dashboard.Ui("", "", (0, 0), *[lambda *_: None] * 5)
    page = str(dashboard.page_body(told, "About you", "", ui, None))
    assert "- commit and push" in page and "Check: curl it" in page
    for row in told["about"]:
        dashboard.run_engine(tmp_path, "user", "forget", row["id"])
    assert dashboard.read_about(tmp_path) == []


def test_trends_show_a_quiet_day_as_a_gap_and_serve_their_own_scripts(tmp_path: Path) -> None:
    days = [
        {"day": "2026-01-01", "tokens": 3000, "calls": 3, "suggested": 4, "opened": 1, "requests": 50, "pushback": 1},
        {"day": "2026-01-02"},
    ]
    drawn = str(dashboard.trends(days))
    assert '"values": [25.0, null]' in drawn and '"values": [2.0, null]' in drawn and '"values": [1000, null]' in drawn
    assert "after two days" in str(dashboard.trends(days[:1]))
    app = dashboard.create_dashboard(str(tmp_path))
    script = next(route.endpoint for route in app.routes if getattr(route, "path", "") == "/chart/{name}")
    assert all(Path(script(name).path).is_file() for name in dashboard.SCRIPTS)
    with pytest.raises(HTTPException):
        script("dashboard.py")


def test_says_when_skillgraph_is_not_installed(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        dashboard.read_state(tmp_path)


@pytest.mark.parametrize(("origin", "passes"), [(b"http://127.0.0.1:8000", True), (b"https://evil.example", False)])
def test_only_its_own_page_may_open_the_socket(origin: bytes, passes: bool) -> None:
    reached, sent = [], []

    async def inner(scope, receive, send):
        reached.append(scope)

    async def send(message):
        sent.append(message)

    scope = {"type": "websocket", "headers": [(b"host", b"127.0.0.1:8000"), (b"origin", origin)]}
    asyncio.run(dashboard.SameOrigin(inner)(scope, None, send))
    assert bool(reached) is passes and bool(sent) is not passes


def test_typed_in_the_chat_it_starts_and_stops_without_the_model(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SKILLGRAPH_OPEN", "0")
    subprocess.run([sys.executable, str(ENGINE), "install", str(tmp_path)], check=True, capture_output=True)
    engine = tmp_path / ".claude" / "skills" / "skillgraph" / "scripts" / "sg.py"

    def typed(prompt: str) -> dict:
        done = subprocess.run(
            [sys.executable, str(engine), "hook"],
            input=json.dumps({"prompt": prompt}),
            capture_output=True,
            encoding="utf-8",
            timeout=25,
        )
        return json.loads(done.stdout)

    started = typed("/skillgraph dashboard")
    try:
        assert started["decision"] == "block"
        url = re.search(r"http://127\.0\.0\.1:\d+", started["reason"])[0]
        for _ in range(60):
            try:
                urllib.request.urlopen(url + "/api/state", timeout=10)
                break
            except OSError:
                time.sleep(0.5)
        assert "already running" in typed("/skillgraph dashboard")["reason"]
    finally:
        assert typed("/skillgraph dashboard stop")["reason"] == "Dashboard stopped."


def test_one_repo_of_several_shows_only_its_own() -> None:
    rows = [{"repo": "backend", "id": 1}, {"repo": "shop", "id": 2}, {"id": 3}]
    kinds = ("mistakes", "skills", "findings", "history")
    state = dict.fromkeys(kinds, rows) | {"repo": "shop", "comments": [1]}
    assert dashboard.only(state, "") is state
    assert dashboard.only(state, "backend") == state | dict.fromkeys(kinds, rows[:1])
    assert dashboard.only(state, "shop") == state | dict.fromkeys(kinds, rows[1:])
