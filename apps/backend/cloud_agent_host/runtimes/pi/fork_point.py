"""Where a turn of a pi chat with plugins ends in pi's session."""

from __future__ import annotations

import json
from typing import Any

#: The command of ``deploy/sandbox/pi-mcp-bridge.ts`` that numbers the turns.
TURNS_COMMAND = "cloud-agent-turns"


def read_entries(value: dict[str, Any]) -> dict[str, Any] | None:
    """The session's entries, if ``value`` is the line with which the bridge reports them."""
    if value.get("type") != "extension_ui_request" or value.get("method") != "notify":
        return None
    try:
        report = json.loads(str(value.get("message")))
    except ValueError:
        return None
    return report if isinstance(report, dict) and TURNS_COMMAND in report else None


def has_numbers(session: dict[str, Any]) -> bool:
    """Whether any turn of the session was numbered, or lost its number."""
    return any(entry["turn"] is not None for entry in session[TURNS_COMMAND])


def highest_turn(session: dict[str, Any]) -> int:
    """The highest number a turn of the session has; 0 if none has one."""
    return max((entry["turn"] or 0 for entry in session[TURNS_COMMAND]), default=0)


def end_of_turn(session: dict[str, Any], turn_no: int) -> str | None:
    """The last entry of turn ``turn_no``; ``None`` if the session does not tell it for certain.

    Every turn begins with an entry that holds its number, so a turn ends with the entry before
    the next number, or with the last entry of all. The way there from the session's beginning
    has to pass each number up to ``turn_no`` once, and no other: it does not in a chat that was
    begun without numbers, nor after a plugin has moved pi to an earlier entry or another session,
    nor after a number was lost. It also has to pass an answer, because pi saves no session
    without one.
    """
    entries = {entry["id"]: entry for entry in session[TURNS_COMMAND]}
    following = next((e for e in entries.values() if e["turn"] == turn_no + 1), None)
    end = session["leaf"] if following is None else following["parent"]
    way = []
    passed = set()
    entry = entries.get(end)
    while entry is not None:
        # The sandbox writes the entries, so the way may lead in a circle.
        if entry["id"] in passed:
            return None
        passed.add(entry["id"])
        way.append(entry)
        entry = entries.get(entry["parent"])
    numbers = [entry["turn"] for entry in reversed(way) if entry["turn"] is not None]
    if numbers != list(range(1, turn_no + 1)) or not any(entry["answer"] for entry in way):
        return None
    return str(end)
