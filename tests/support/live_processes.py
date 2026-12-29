"""Which processes of this machine are alive, read from ``/proc``."""

from __future__ import annotations

import os
from pathlib import Path


def live_descendants(root: int, *, everyone: bool = False) -> set[int]:
    """The pids below ``root`` that are not zombies, read from /proc; or, with
    ``everyone``, every live pid."""
    parents = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            fields = Path(f"/proc/{name}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        except (OSError, IndexError):
            continue
        if fields[0] not in {b"Z", b"X"}:
            parents[int(name)] = int(fields[1])
    if everyone:
        return set(parents)
    found, pending = set(), [root]
    while pending:
        parent = pending.pop()
        for pid, ppid in parents.items():
            if ppid == parent and pid not in found:
                found.add(pid)
                pending.append(pid)
    return found


def is_alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state not in {"Z", "X"}
