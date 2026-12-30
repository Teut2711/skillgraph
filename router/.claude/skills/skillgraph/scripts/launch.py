"""`/skillgraph`, `help`, `scan` and `dashboard` typed in the chat: answered by the prompt hook, with no model call."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import sg

# bare /skillgraph means help; /skillgraph:scan (the menu entry) is the same as /skillgraph scan
ASKED = r"\s*/skillgraph(?:(?:\s+|:)(help|dashboard(?:[\s-]+stop)?|scan))?\s*$"
HELP = """Type / then skillgraph to see these in the menu. No tokens used:
  /skillgraph:help            this list
  /skillgraph:scan            read the skills again, list what changed
  /skillgraph:dashboard       mistakes, skills, tokens in your browser
  /skillgraph:dashboard-stop
Done by the agent:
  /skillgraph:learn           after a correction, so it is not repeated
  /skillgraph:tokens          token report
  /skillgraph:doctor          broken, stale or contradictory skills
  /skillgraph:tools           turn a repeated chore into a command"""
TIPS = (
    "/skillgraph:help lists the commands",
    "/skillgraph:dashboard shows mistakes, skills and tokens, with no tokens used",
    "/skillgraph:scan says what changed since the last scan",
    "after a correction, /skillgraph:learn remembers it",
    "/skillgraph:tokens says where your tokens went",
    "/skillgraph:tools turns a repeated chore into a command",
)
SOURCE = "skillgraph-py[web] @ git+https://github.com/Teut2711/skillgraph"
PORTS = range(8765, 8775)
STATE = sg.DATA / "dashboard.json"
LOG = sg.DATA / "dashboard.log"
LOG_LIMIT = 1_000_000  # bytes, then the log moves to dashboard.log.1
FIRST_LOOK = 6         # seconds: a wrong source or a broken install dies within this
SLOWEST_START = 300   # seconds: the first uvx start downloads everything


def command() -> list[str]:
    """The installed package if this Python has it, else uvx fetches it (the first time takes a minute)."""
    if importlib.util.find_spec("skillgraph") and importlib.util.find_spec("reactpy"):
        return [sys.executable, "-m", "skillgraph"]
    uvx = shutil.which("uvx") or shutil.which("uvx", path=str(Path.home() / ".local" / "bin"))
    if not uvx:
        raise RuntimeError("uv is not installed: run skillgraph's install.sh again, or pip install 'skillgraph-py[web]'")
    return [uvx, "--from", os.environ.get("SKILLGRAPH_SOURCE", SOURCE), "skillgraph"]


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def ours(port: int) -> bool:
    """Is the server on this port this repo's dashboard? Never stop or reuse a stranger's."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=15) as answer:
            return Path(json.load(answer)["path"]) == sg.ROOT
    except (OSError, ValueError, KeyError, TypeError):
        return False


def alive(pid: int) -> bool:
    if os.name == "nt":  # os.kill would end the process here, not test it
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False)
        return str(pid) in listed.stdout.split()
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def last() -> dict:
    return json.loads(sg.read(STATE)) if STATE.is_file() else {}


def still_starting(saved: dict) -> bool:
    fresh = saved and time.time() - saved.get("started", 0) < SLOWEST_START
    return bool(fresh) and not listening(saved["port"]) and alive(saved["pid"])


def start() -> str:
    saved = last()
    if still_starting(saved):
        return f"Dashboard still starting: http://127.0.0.1:{saved['port']} (log: {sg.rel(LOG)})"
    if saved and listening(saved["port"]) and ours(saved["port"]):
        return f"Dashboard already running: http://127.0.0.1:{saved['port']}"
    port = next((p for p in PORTS if not listening(p)), None)
    if port is None:
        return f"Ports {PORTS.start}-{PORTS.stop - 1} are all in use."
    run = [*command(), "dashboard", str(sg.ROOT), "--port", str(port)]
    if os.environ.get("SKILLGRAPH_OPEN") != "0":
        run.append("--open")
    alone = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" \
        else {"start_new_session": True}
    if LOG.is_file() and LOG.stat().st_size > LOG_LIMIT:
        os.replace(LOG, LOG.with_name("dashboard.log.1"))
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} port {port}\n")
        log.flush()
        child = subprocess.Popen(run, stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=sg.ROOT, **alone)
    try:
        child.wait(timeout=FIRST_LOOK)
    except subprocess.TimeoutExpired:
        pass
    else:
        tail = "\n".join(sg.read(LOG).strip().splitlines()[-4:])
        return f"Dashboard did not start. From {sg.rel(LOG)}:\n{tail}"
    STATE.write_text(json.dumps({"pid": child.pid, "port": port, "started": time.time()}), encoding="utf-8")
    return (f"Dashboard starting: http://127.0.0.1:{port} (opens in your browser; the first start can take a minute).\n"
            f"Stop it with: /skillgraph dashboard stop. Log: {sg.rel(LOG)}")


def stop() -> str:
    saved = last()
    if not (still_starting(saved) or (saved and listening(saved["port"]) and ours(saved["port"]))):
        return "No dashboard of this repo is running."
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(saved["pid"])], capture_output=True, check=False)
    else:
        os.killpg(saved["pid"], signal.SIGTERM)
    for _ in range(20):
        if not listening(saved["port"]):
            break
        time.sleep(0.25)
    else:
        return f"Could not stop it: http://127.0.0.1:{saved['port']} still answers."
    STATE.unlink()
    return "Dashboard stopped."


def reply(word: str) -> str:
    """The hook's answer: blocking the prompt means no model call, and the reason is shown to the user."""
    try:
        if word == "help":
            said = HELP
        elif word == "scan":
            import scan
            said = scan.scan()
        else:
            said = stop() if word.endswith("stop") else start()
    except (OSError, RuntimeError, ValueError) as problem:
        said = f"/skillgraph {word} failed: {problem}"
    quiet = {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}
    return json.dumps({"decision": "block", "reason": said, "hookSpecificOutput": quiet}, ensure_ascii=False)
