"""What skillgraph has added to and learned about a repo. Reads and writes only through sg.py."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from reactpy import component, hooks, html
from reactpy.backend.fastapi import Options, configure
from starlette.middleware.trustedhost import TrustedHostMiddleware

ENGINE = Path(".claude/skills/skillgraph/scripts/sg.py")
COMMENTS = Path(".claude/skills/review-comments/scripts/review_comments.py")
PAGES = ("Overview", "Mistakes", "Skills", "Comments", "Rewards", "Problems", "Tokens", "History", "About you")
ORIGINS = {
    "base": "came with skillgraph",
    "made": "made with skillgraph",
    "repo": "this repo's own",
    "home": "from your home folder",
}
KINDS = {"mistake": "correction", "command": "command fix", "lesson": "lesson", "problem": "known problem"}
VERDICTS = {"": "open", "approved": "to fix", "deferred": "later", "rejected": "not a problem"}
SHOWN = 200
SCRIPTS = ("echarts.common.min.js", "charts.js")  # Apache ECharts 6.1.0, Apache License 2.0

CSS = Path(__file__).with_name("dashboard.css").read_text(encoding="utf-8")


def run_engine(repo: str | Path, *args: str) -> str:
    """All reading and writing is done by the repo's own engine, so the two can never disagree."""
    script = COMMENTS if args[0] in {"add", "answer", "resolve"} else ENGINE
    engine = Path(repo).resolve() / script
    if not engine.is_file():
        raise FileNotFoundError(f"skillgraph is not installed in {Path(repo).resolve()} (no {script.as_posix()})")
    done = subprocess.run(
        [sys.executable, str(engine), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    if done.returncode:
        reason = (done.stderr.strip().splitlines() or ["no message"])[-1]
        if "invalid choice:" in done.stderr:
            reason = "its skillgraph is older than this dashboard; run install.sh again"
        raise RuntimeError(reason)
    return done.stdout


def read_state(repo: str | Path) -> dict:
    return json.loads(run_engine(repo, "state"))


def read_about(repo: str | Path) -> list[dict]:
    """What is kept about the user. Never part of the state, which other tools may read."""
    try:
        return json.loads(run_engine(repo, "user", "list"))
    except RuntimeError:  # an engine from before this page
        return []


def read_all(repo: str | Path) -> dict:
    return read_state(repo) | {"about": read_about(repo)}


def matching(rows: list[dict], wanted: str) -> list[dict]:
    parts = wanted.lower().split()
    return [r for r in rows if all(part in json.dumps(r, ensure_ascii=False).lower() for part in parts)]


def table(heads: list[tuple[str, str]], rows: list[list], empty: str):
    """heads: (title, css class). A cell is text or an element."""
    if not rows:
        return html.p({"class_name": "dim"}, empty)
    body = [
        html.tr(
            {"key": str(i)}, *[html.td({"class_name": css}, cell) for (_, css), cell in zip(heads, row, strict=True)]
        )
        for i, row in enumerate(rows[:SHOWN])
    ]
    more = [html.p({"class_name": "dim"}, f"Showing {SHOWN} of {len(rows):,}. Filter to see the rest.")]
    return html.div(
        {"class_name": "wide"},
        html.table(
            html.thead(html.tr(*[html.th({"class_name": css, "scope": "col"}, title) for title, css in heads])),
            html.tbody(*body),
        ),
        *(more if len(rows) > SHOWN else []),
    )


def thread(state: dict, on: str, ui: Ui) -> list:
    return [note(c, ui) for c in state["comments"] if c["on"] == on]


def note(comment: dict, ui: Ui):
    answered, where = bool(comment["reply"]), ""
    if comment["file"]:
        start, end = comment["now"] or comment["lines"]
        where = f"{comment['file']} lines {start} to {end}" + ("" if comment["now"] else ", changed since")
    return html.div(
        {"key": comment["id"], "class_name": "note done" if answered else "note"},
        *([html.div({"class_name": "dim"}, where)] if where else []),
        comment["text"],
        *([html.div({"class_name": "good"}, f"Agent: {comment['reply']}")] if answered else []),
        html.div(
            {"class_name": "dim"},
            f"{comment['date']} · {'answered' if answered else 'waiting for the next session'} · ",
            html.button({"class_name": "link", "on_click": ui.run("resolve", comment["id"])}, "Resolve"),
        ),
    )


@component
def Form(fields: list[tuple[str, str]], button: str, save, cancel=None):
    """Text boxes as (label, first value). They keep their own text, so typing never waits for the server."""
    typed = hooks.use_ref([value for _, value in fields])
    round_, set_round = hooks.use_state(0)

    def keep(index: int):
        def handler(event):
            typed.current[index] = event["target"]["value"]

        return handler

    async def send(_event=None):
        if all(text.strip() for text in typed.current) and await save(*typed.current):
            typed.current = [value for _, value in fields]
            set_round(round_ + 1)

    return html.div(
        {"class_name": "compose"},
        *[
            html.label(
                {"key": f"{label}-{round_}"},
                label,
                html.textarea({"default_value": value, "on_change": keep(i), "aria-label": label}),
            )
            for i, (label, value) in enumerate(fields)
        ],
        html.button({"class_name": "act main", "on_click": send}, button),
        *([html.button({"class_name": "act", "on_click": cancel}, "Cancel")] if cancel else []),
    )


def waiting(state: dict) -> list[dict]:
    """The user's corrections that no skill repeats yet."""
    return [m for m in state["mistakes"] if m["kind"] == "mistake" and not m["in_skill"]]


def live(state: dict) -> list[dict]:
    return [f for f in state["findings"] if f["verdict"] != "rejected"]


def only(state: dict, part: str) -> dict:
    """The state as one repo of a repo of repos sees it. Comments and rewards belong to the whole project."""
    if not part:
        return state
    return state | {
        # A history row that names no repo was written by the main folder.
        key: [r for r in state[key] if r.get("repo", state["repo"]) == part]
        for key in ("mistakes", "skills", "findings", "history")
    }


def ratio(part: int, whole: int) -> float | None:
    """Per 100; None where there is nothing to divide by, so a quiet day is a gap and not a zero."""
    return round(100 * part / whole, 1) if whole else None


# Title, what good looks like, kind, unit, value of a day, what the numbers were.
TRENDS = (
    (
        "Suggested skills that were then opened",
        "Higher is better: less noise in each request.",
        "line",
        "%",
        lambda d: ratio(d.get("opened", 0), d.get("suggested", 0)),
        lambda d: f"{d.get('opened', 0)} opened of {d.get('suggested', 0)} suggested",
    ),
    (
        "Times you had to push back, per 100 requests",
        "Lower is better: “I said…”, “you forgot…”, “not working”.",
        "line",
        "",
        lambda d: ratio(d.get("pushback", 0), d.get("requests", 0)),
        lambda d: f"{d.get('pushback', 0)} of {d.get('requests', 0)} requests",
    ),
    (
        "Context sent with each call",
        "Lower is better: shorter sessions, slimmer skills.",
        "line",
        "",
        lambda d: round(d.get("tokens", 0) / d["calls"]) if d.get("calls") else None,
        lambda d: f"tokens per call, {d.get('calls', 0):,} calls",
    ),
    (
        "Tokens a day",
        "How much was used, not how well.",
        "bar",
        "",
        lambda d: d.get("tokens", 0),
        lambda d: f"{d.get('tokens', 0):,} in {d.get('calls', 0):,} calls",
    ),
)


def trends(days: list[dict]):
    """Is it getting better? One figure per question, drawn by charts.js; the table holds the same numbers."""
    if len(days) < 2:
        return html.p({"class_name": "dim"}, "Trends start after two days of use.")
    figures = []
    for title, hint, kind, unit, value, remark in TRENDS:
        data = {
            "kind": kind,
            "unit": unit,
            "days": [d["day"] for d in days],
            "values": [value(d) for d in days],
            "notes": [remark(d) for d in days],
        }
        figures.append(
            html.figure(
                {"key": title},
                html.figcaption(html.strong(title), html.div({"class_name": "dim"}, hint)),
                html.div({"class_name": "chart", "role": "img", "aria-label": title, "data-chart": json.dumps(data)}),
            )
        )
    heads = [("Day", "fit"), *((title, "num") for title, *_ in TRENDS)]
    rows = [
        [d["day"], *("" if (v := value(d)) is None else f"{v:,}{unit}" for _, _, _, unit, value, _ in TRENDS)]
        for d in reversed(days)
    ]
    return html.div(
        html.div({"class_name": "trends"}, *figures),
        html.details(html.summary("The same as a table"), table(heads, rows, "")),
    )


def overview(state: dict, go):
    grown = [s for s in state["skills"] if s["origin"] in {"base", "made"}]
    corrections = sum(m["kind"] == "mistake" for m in state["mistakes"])
    facts = [
        ("Mistakes", f"{corrections} corrections recorded, {len(waiting(state))} not yet written into any skill"),
        ("Skills", f"{len(state['skills'])} skills, {len(grown)} of them from skillgraph"),
        ("Comments", f"{sum(not c['reply'] for c in state['comments'])} waiting for the agent's next session"),
        ("Rewards", f"{len(state['rewards'])} results remembered about which skill fits which request"),
        ("Problems", f"{len(live(state))} things to fix in the skills"),
    ]
    rows = [[html.button({"class_name": "link", "on_click": go(page)}, page), text] for page, text in facts]
    return html.div(
        html.p({"class_name": "dim"}, "What skillgraph has added to this repo and learned from it."),
        html.h2("Is it getting better?"),
        trends(state.get("days", [])),
        html.h2("What it knows"),
        table([("Page", "fit"), ("Now", "")], rows, ""),
        html.h2("Latest"),
        history(state["history"][:8]),
    )


def effect(rule: dict) -> str:
    if rule.get("block"):
        return f"refuses, approved by {rule['approved_by']}" if rule.get("approved_by") else "refuses"
    return "reminds; waits for /skillgraph approve" if rule.get("waits") else "reminds"


def mistakes(state: dict, wanted: str, ui):
    rows = []
    for m in matching(state["mistakes"], wanted):
        mine = m["kind"] == "mistake"
        what = html.div(m["what"], html.div({"class_name": "dim"}, m["where"]), *thread(state, m["id"] or "-", ui))
        if mine and ui.chosen == f"edit {m['id']}":
            what = html.div(
                Form(
                    [("What went wrong", m["what"]), ("Rule for next time", m["rule"])],
                    "Save",
                    ui.saver("amend", m["id"]),
                    ui.choose(""),
                )
            )
        elif mine and ui.chosen == f"note {m['id']}":
            what = html.div(
                what,
                Form(
                    [("Comment for the next session", "")],
                    "Comment",
                    ui.commenter(m["id"], about=m["what"]),
                    ui.choose(""),
                ),
            )
        elif mine and ui.chosen == f"drop {m['id']}":
            what = html.div(
                what,
                html.button({"class_name": "act main", "on_click": ui.run("forget", m["id"])}, "Forget it"),
                html.button({"class_name": "act", "on_click": ui.choose("")}, "Keep"),
            )
        acts = [
            html.div(
                {"key": verb}, html.button({"class_name": "link", "on_click": ui.choose(f"{verb} {m['id']}")}, label)
            )
            for verb, label in (("edit", "Edit"), ("note", "Comment"), ("drop", "Forget"))
        ]
        rows.append(
            [
                m["date"],
                m.get("by", ""),
                KINDS[m["kind"]],
                what,
                m["rule"],
                ("yes" if m["in_skill"] else html.span({"class_name": "bad"}, "no")) if mine else "",
                html.div(*acts) if mine else "",
            ]
        )
    heads = [
        ("Date", "fit"),
        ("Who", "fit"),
        ("Kind", "fit"),
        ("What went wrong", ""),
        ("Rule for next time", ""),
        ("In a skill", "fit"),
        ("Change", "fit"),
    ]
    guards = [
        [
            r.get("id", ""),
            html.code(r.get("when", "")),
            r.get("say", ""),
            effect(r),
        ]
        for r in state["rules"]
    ]
    add = Form(
        [("What went wrong", ""), ("Rule for next time", "")],
        "Record mistake",
        ui.saver("learn", *(["--repo", ui.part] if ui.part else [])),
        ui.choose(""),
    )
    return html.div(
        html.p(
            {"class_name": "dim"},
            "Shown to the agent again when a request looks alike. “In a skill: no” means the "
            "rule lives only in this list, so it is easier to miss.",
        ),
        add
        if ui.chosen == "add"
        else html.button({"class_name": "act", "on_click": ui.choose("add")}, "Record a mistake"),
        table(heads, rows, "Nothing here. Mistakes are added when you correct the agent."),
        html.h2("Checked before a tool runs"),
        table(
            [("Rule", "fit"), ("When the call matches", ""), ("Says", ""), ("Effect", "fit")],
            guards,
            "No rules yet. `sg.py learn ... --when <regex>` adds one.",
        ),
    )


def about_you(state: dict, wanted: str, ui: Ui):
    """The user's own page: every row can be removed, and both kinds can be added by hand."""
    forms = {
        "means": ("Add what you mean", [("When you say", ""), ("You mean", "")]),
        "mixup": ("Add a mix-up", [("What you thought", ""), ("What was true", ""), ("How to check it", "")]),
    }
    if ui.chosen in forms:
        title, fields = forms[ui.chosen]
        add = Form(fields, title, ui.saver("user", ui.chosen), ui.choose(""))
    else:
        add = html.div(
            *[
                html.button({"key": kind, "class_name": "act", "on_click": ui.choose(kind)}, title)
                for kind, (title, _) in forms.items()
            ]
        )
    rows = [
        [
            row["date"],
            "words" if row["kind"] == "means" else "mix-up",
            row.get("said") or row.get("claim"),
            row.get("meaning") or html.div(row["truth"], html.div({"class_name": "dim"}, f"Check: {row['check']}")),
            html.button({"class_name": "link", "on_click": ui.run("user", "forget", row["id"])}, "Delete"),
        ]
        for row in matching(state["about"], wanted)
    ]
    return html.div(
        html.p(
            {"class_name": "dim"},
            "Shown to Claude when you use these words or touch the same thing again. Kept on this machine only: "
            "not in git, not sent to opencode.",
        ),
        add,
        table(
            [("Date", "fit"), ("Kind", "fit"), ("You said", ""), ("It means, or was", ""), ("", "fit")],
            rows,
            "Nothing is kept about you.",
        ),
    )


def source(state: dict, skill: dict, file: str, ui: Ui):
    """One file of the skill. Click a line, then another, to select a range and comment on it, as in a code review."""
    first, last = ui.span
    out = []
    for number, line in enumerate(state["texts"][file].splitlines(), 1):
        chosen = first <= number <= last
        out.append(
            html.button(
                {
                    "key": f"l{number}",
                    "class_name": "line on" if chosen else "line",
                    "aria-label": f"Line {number}",
                    "aria-pressed": "true" if chosen else "false",
                    "on_click": ui.select(number),
                },
                html.span(str(number)),
                html.span(line),
            )
        )
        out += [note(c, ui) for c in state["comments"] if c["file"] == file and c["now"] and c["now"][1] == number]
        if number == last:
            label = f"Comment on line {first}" if first == last else f"Comment on lines {first} to {last}"
            save = ui.commenter(skill["name"], file, f"{first}-{last}")
            out.append(html.div({"key": f"form-{first}"}, Form([(label, "")], "Comment", save, ui.select(0))))
    return html.div({"class_name": "source"}, *out)


def skill_detail(state: dict, skill: dict, ui: Ui):
    links = [
        html.li(
            {"key": link["name"]},
            html.button({"class_name": "link", "on_click": ui.choose(link["name"])}, link["name"]),
            f" ({link['why']})",
        )
        for link in skill["links"]
    ]
    pages = [f for f in (skill["file"], *skill["pages"]) if f in state["texts"]]
    shown = ui.file if ui.file in pages else skill["file"]
    tabs = [
        html.button(
            {
                "key": f,
                "class_name": "act",
                "aria-pressed": "true" if f == shown else "false",
                "title": f,
                "on_click": ui.open_file(f),
            },
            Path(f).name,
        )
        for f in pages
    ]
    # On the whole skill, or on lines that have been rewritten since.
    loose = [note(c, ui) for c in state["comments"] if c["on"] == skill["name"] and not c["now"]]
    scripts = [html.li({"key": s["path"]}, html.code(s["path"]), f" {s['purpose']}") for s in skill["scripts"]]
    return html.section(
        {"class_name": "detail", "key": skill["name"]},
        html.h2(skill["name"]),
        html.p(skill["description"] or "No description, so it cannot be picked."),
        html.p({"class_name": "dim"}, "Asked for as: " + ("; ".join(skill["asked_as"]) or "no example requests yet")),
        *([html.strong("Related skills"), html.ul(*links)] if links else []),
        *([html.strong("Scripts"), html.ul(*scripts)] if scripts else []),
        *loose,
        Form([("Comment on this skill, for the next session", "")], "Comment", ui.commenter(skill["name"])),
        html.div(*tabs),
        html.div({"class_name": "dim"}, "Click a line to comment on it; click another to select the lines between."),
        source(state, skill, shown, ui),
    )


def skills(state: dict, wanted: str, ui):
    rows = [
        [
            html.button({"class_name": "link", "on_click": ui.choose(s["name"])}, s["name"]),
            ORIGINS[s["origin"]],
            s["added"],
            s.get("by", ""),
            f"{s['worked']}",
            f"{s['passed_over']}",
            html.span({"class_name": "bad" if s["size"] > 15_000 else ""}, f"{s['size']:,}"),
        ]
        for s in sorted(matching(state["skills"], wanted), key=lambda s: s["added"], reverse=True)
    ]
    detail = [skill_detail(state, s, ui) for s in state["skills"] if s["name"] == ui.chosen]
    heads = [
        ("Skill", ""),
        ("From", "fit"),
        ("Added", "fit"),
        ("By", "fit"),
        ("Worked", "num"),
        ("Passed over", "num"),
        ("Characters", "num"),
    ]
    return html.div(
        html.p(
            {"class_name": "dim"},
            "Newest first. Pick one to read it, see its files and comment on it. Over 15,000 "
            "characters is shown in red: all of it is read each time the skill loads.",
        ),
        *detail,
        table(heads, rows, "No skill matches."),
    )


def all_comments(state: dict, wanted: str, ui: Ui):
    about = {m["id"]: f"mistake: {m['what'][:60]}" for m in state["mistakes"]}
    about |= {f["id"]: f"problem: {f['text'][:60]}" for f in state["findings"]}
    rows = []
    for c in matching(state["comments"], wanted)[::-1]:
        rows.append([html.code(about.get(c["on"], c["on"])), note(c, ui)])
    return html.div(
        html.p(
            {"class_name": "dim"},
            "The agent gets these at the start of its next session, answers here, and asks you before resolving one. "
            "Resolved comments move to History.",
        ),
        Form([("Comment on the whole repo", "")], "Comment", ui.commenter("repo")),
        table([("On", ""), ("Comment", "")], rows, "No comments."),
    )


def rewards(state: dict, wanted: str):
    rows = [
        [
            r["date"],
            r["task"][:240],
            r["skill"],
            html.span(
                {"class_name": "good" if r["score"] > 0 else "bad"},
                r.get("result") or ("worked" if r["score"] > 0 else "passed over"),
            ),
        ]
        for r in matching(state["rewards"], wanted)
    ]
    accuracy = [html.h2("Accuracy on your test requests"), html.pre(state["accuracy"])] if state["accuracy"] else []
    return html.div(
        html.p(
            {"class_name": "dim"},
            "Hit: the brief named the skill and it was used. Miss: named, not used. Found: used without being "
            "named. Similar requests lean towards what worked; a result "
            "counts half as much after two months.",
        ),
        table([("Date", "fit"), ("Request", ""), ("Skill", "fit"), ("Result", "fit")], rows, "No results yet."),
        *accuracy,
    )


def problems(state: dict, wanted: str, ui):
    rows = []
    for f in matching(state["findings"], wanted):
        text = html.div(f["text"], *thread(state, f["id"], ui))
        if ui.chosen == f["id"]:
            text = html.div(
                text,
                Form(
                    [("Comment for the next session", "")],
                    "Comment",
                    ui.commenter(f["id"], about=f["text"]),
                    ui.choose(""),
                ),
            )
        acts = [
            html.div(
                {"key": verdict},
                html.button({"class_name": "link", "on_click": ui.run("decide", f["id"], verdict)}, label),
            )
            for verdict, label in (("approved", "Fix it"), ("deferred", "Later"), ("rejected", "Not a problem"))
            if verdict != f["verdict"]
        ]
        rows.append(
            [
                text,
                VERDICTS[f["verdict"]],
                html.div(*acts, html.button({"class_name": "link", "on_click": ui.choose(f["id"])}, "Comment")),
            ]
        )
    return html.div(
        html.p(
            {"class_name": "dim"}, "Found by the doctor in this repo's skills. “Not a problem” hides it from the agent."
        ),
        table([("Problem", ""), ("Verdict", "fit"), ("Change", "fit")], rows, "No problems found."),
    )


def tokens(state: dict):
    """USAGE.md is plain headings, tables, bullets and sentences; anything else shows as text."""
    if not state["usage"]:
        return html.p({"class_name": "dim"}, "No report yet. Run `sg.py usage`; the Stop hook also makes one each day.")
    out, block = [], []

    def flush() -> None:
        if block:
            cells = [[c.strip().replace("`", "") for c in line.strip("|").split("|")] for line in block]
            heads = [(title, "num" if title in {"tokens", "calls", "loads", "share"} else "") for title in cells[0]]
            out.append(table(heads, cells[2:], "None."))
            block.clear()

    for line in state["usage"].splitlines()[1:]:
        if line.startswith("|"):
            block.append(line)
            continue
        flush()
        if line.startswith("## "):
            out.append(html.h2(line[3:]))
        elif line.strip():
            out.append(html.p(line.removeprefix("- ").replace("**", "").replace("`", "")))
    flush()
    return html.div(*out)


def history(rows: list[dict]):
    names = {
        "mistake": "mistake recorded",
        "skill": "skill added",
        "rule": "rule added",
        "verdict": "verdict on a problem",
        "reworded": "mistake reworded, was",
        "forgotten": "mistake forgotten",
        "comment": "comment resolved",
    }
    return table(
        [("Date", "fit"), ("Who", "fit"), ("What", "fit"), ("", "")],
        [[r["date"], r.get("by", ""), names.get(r["kind"], r["kind"]), r["what"]] for r in rows],
        "Nothing recorded yet.",
    )


@dataclass
class Ui:
    """What is open on the page, and the ways to change something."""

    chosen: str
    file: str
    span: tuple[int, int]
    choose: Callable
    open_file: Callable
    select: Callable
    run: Callable
    saver: Callable
    part: str = ""  # what `--repo` takes: a submodule, or "main"

    def commenter(self, on: str, file: str = "", lines: str = "1", about: str = ""):
        return self.saver("add", f"--file={file}", f"--lines={lines}", f"--about={about}", "--", on)


def page_body(state: dict, page: str, wanted: str, ui: Ui, go):
    if page == "Overview":
        return overview(state, go)
    if page in {"Mistakes", "Skills", "Comments", "Problems", "About you"}:
        draw = {
            "About you": about_you,
            "Mistakes": mistakes,
            "Skills": skills,
            "Comments": all_comments,
            "Problems": problems,
        }[page]
        return draw(state, wanted, ui)
    if page == "Rewards":
        return rewards(state, wanted)
    return tokens(state) if page == "Tokens" else history(matching(state["history"], wanted))


FAILURES = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)


@component
def Dashboard(repo: str):
    # Its handlers close over the state above them, so they stay in one function.
    # pylint: disable=too-many-locals,too-many-statements
    state, set_state = hooks.use_state(None)
    error, set_error = hooks.use_state("")
    page, set_page = hooks.use_state("Overview")
    wanted, set_wanted = hooks.use_state("")
    chosen, set_chosen = hooks.use_state("")
    file, set_file = hooks.use_state("")
    span, set_span = hooks.use_state((0, 0))
    busy, set_busy = hooks.use_state(True)
    part, set_part = hooks.use_state("")

    async def load(_event=None):
        set_busy(True)
        try:
            set_state(await asyncio.to_thread(read_all, repo))
            set_error("")
        except FAILURES as problem:
            set_error(str(problem))
        set_busy(False)

    hooks.use_effect(load, dependencies=[])

    async def change(*args: str) -> bool:
        set_busy(True)
        try:
            await asyncio.to_thread(run_engine, repo, *args)
        except FAILURES as problem:
            set_error(str(problem))
            set_busy(False)
            return False
        await load()
        return True

    def go(name: str):
        def handler(_event=None):
            set_page(name)
            set_wanted("")
            set_chosen("")
            set_span((0, 0))

        return handler

    def choose(name: str):
        def handler(_event=None):
            set_chosen(name)
            set_file("")
            set_span((0, 0))

        return handler

    def open_file(name: str):
        def handler(_event=None):
            set_file(name)
            set_span((0, 0))

        return handler

    def select(number: int):
        """First click starts a range, a click elsewhere stretches it to there; 0 or the only line clears it."""

        def handler(_event=None):
            if not number or span == (number, number):
                set_span((0, 0))
            elif not span[0]:
                set_span((number, number))
            else:
                set_span((number, span[1]) if number < span[0] else (span[0], number))

        return handler

    def run(*args: str):
        async def handler(_event=None):
            if await change(*args):
                set_chosen("")

        return handler

    def saver(*args: str):
        async def save(*typed: str) -> bool:
            # "--" keeps text that starts with a dash from being read as an option.
            done = await change(*args, *([] if "--" in args else ["--"]), *typed)
            if done:
                set_span((0, 0))
                if page != "Skills":
                    set_chosen("")
            return done

        return save

    several = state["repos"] if state and len(state.get("repos", [])) > 1 else []
    ui = Ui(chosen, file, span, choose, open_file, select, run, saver, "main" if part and part == several[0] else part)
    if state:
        state = only(state, part)
    counts = {}
    if state:
        counts = {
            "Mistakes": sum(m["kind"] == "mistake" for m in state["mistakes"]),
            "Skills": len(state["skills"]),
            "Comments": sum(not c["reply"] for c in state["comments"]),
            "Rewards": len(state["rewards"]),
            "Problems": len(live(state)),
            "History": len(state["history"]),
            "About you": len(state["about"]),
        }
    side = html.nav(
        {"aria-label": "Pages"},
        html.strong(state["repo"] if state else Path(repo).resolve().name),
        html.small(f"read {state['made']}" if state else "skillgraph"),
        *[
            html.button(
                {"key": name, "on_click": go(name), "aria-current": "page" if name == page else "false"},
                name,
                html.span(f"{counts[name]:,}" if name in counts else ""),
            )
            for name in PAGES
        ],
        html.button(
            {
                "key": "refresh",
                "class_name": "refresh busy" if busy else "refresh",
                "on_click": load,
                "disabled": busy,
                "title": "Read the repo again to show what changed since",
            },
            html.i({"aria-hidden": "true"}, "↻"),
            "Reading…" if busy else "Read again",
        ),
    )
    body = [html.h1(page)]
    if several:

        def pick(event) -> None:
            set_part(event["target"]["value"])
            set_chosen("")
            set_span((0, 0))

        options = [html.option({"key": name, "value": name}, name) for name in several]
        body.append(
            html.label(
                {"class_name": "repo"},
                "Repo ",
                html.select(
                    {"on_change": pick, "default_value": ""}, html.option({"key": "all", "value": ""}, "All"), *options
                ),
            )
        )
    if error:
        body.append(html.p({"class_name": "bad", "role": "alert"}, error))
    if state and page not in {"Overview", "Tokens"}:
        # Not controlled: a server round trip per key press must not move the caret.
        body.append(
            html.input(
                {
                    "key": f"filter-{page}",
                    "type": "search",
                    "placeholder": f"Filter {page.lower()}",
                    "aria-label": f"Filter {page.lower()}",
                    "on_change": lambda event: set_wanted(event["target"]["value"]),
                }
            )
        )
    if state:
        body.append(html.div({"key": f"body-{page}"}, page_body(state, page, wanted, ui, go)))
    elif not error:
        body.append(html.p({"class_name": "dim"}, "Reading the repo…"))
    return html.div({"class_name": "app"}, html.style(CSS), side, html.main(*body))


class SameOrigin:
    """The page shows prompts and mistakes, and browsers let any website open a socket to localhost."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            headers = dict(scope["headers"])
            origin = headers.get(b"origin", b"").decode("latin-1")
            if origin and urlsplit(origin).netloc != headers.get(b"host", b"").decode("latin-1"):
                await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


def create_dashboard(repo: str = ".", host: str = "127.0.0.1") -> FastAPI:
    app = FastAPI(title="skillgraph dashboard", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SameOrigin)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", host])

    @app.get("/api/state")
    def api_state():
        return read_state(repo)

    # Its own two scripts, from this machine: the page asks nothing of the internet.
    @app.get("/chart/{name}")
    def script(name: str):
        if name not in SCRIPTS:
            raise HTTPException(404)
        return FileResponse(Path(__file__).with_name(name), media_type="text/javascript")

    @component
    def Root():
        return Dashboard(repo)

    configure(
        app,
        Root,
        Options(
            head=(
                html.title(f"{Path(repo).resolve().name} · skillgraph"),
                html.meta({"name": "viewport", "content": "width=device-width, initial-scale=1"}),
                *(html.script({"src": f"/chart/{name}"}) for name in SCRIPTS),
            )
        ),
    )
    return app


def serve_dashboard(repo: str = ".", host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    uvicorn.run(create_dashboard(repo, host), host=host, port=port)
