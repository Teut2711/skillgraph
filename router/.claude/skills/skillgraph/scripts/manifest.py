"""Which files something was made from, and whether they are still the same. Knows nothing of skills.

The idea is git's index: a row per file with its time, its size and a hash of its text. Same time and size: not read again.
Otherwise the text decides, so a checkout that only touched the files changes nothing, while a file that is gone, new, or
put back with its old date is noticed.
"""
from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Iterable
from pathlib import Path

NOT_OURS = {".venv", "node_modules", "__pycache__", ".git"}
# A file written this shortly before the manifest may be written again within the same tick of the clock.
TICK = 2_000_000_000


def walk(folder: Path, ends_at: str = "") -> list[Path]:
    """Every file below, without what tools put there; a folder inside that holds a file called `ends_at` is left out."""
    out = []
    for top, inner, names in os.walk(folder):
        here = Path(top)
        if ends_at and here != folder and ends_at in names:
            inner.clear()
            continue
        inner[:] = sorted(d for d in inner if d not in NOT_OURS)
        out += [here / name for name in sorted(names)]
    return out


def take(files: Iterable[Path], before: dict | None = None) -> dict:
    """The manifest of these files as they are now. Take it before reading them: a change made meanwhile then shows."""
    before = before or {}
    known, since, made = before.get("files", {}), before.get("made", 0) - TICK, time.time_ns()
    rows = {}
    for file in files:
        try:
            now = file.stat()
            row = known.get(name := file.as_posix())
            if not row or row[:2] != [now.st_mtime_ns, now.st_size] or now.st_mtime_ns >= since:
                row = [now.st_mtime_ns, now.st_size, hashlib.sha256(file.read_bytes()).hexdigest()[:16]]
        except OSError:
            continue  # gone since it was listed
        rows[name] = row
    return {"made": made, "files": rows}


def same(old: dict, new: dict) -> bool:
    """The same files with the same text; when they were written does not matter."""
    was, now = old.get("files", {}), new["files"]
    return was.keys() == now.keys() and all(was[name][2] == row[2] for name, row in now.items())
