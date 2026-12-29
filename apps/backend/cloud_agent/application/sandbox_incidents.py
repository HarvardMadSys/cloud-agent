"""Sandbox incidents: stored from host heartbeats, then told to users and agents.

See "Sandbox incidents" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.sandbox_incidents import (
    DROPPED_KIND,
    FILES_RESTORED_KIND,
    KINDS_SHOWN_IN_NEXT_TURN,
    KINDS_SHOWN_TO_USER,
    KINDS_TOLD_TO_AGENT,
    REPEATED_SUFFIX,
    SandboxIncident,
    base_kind,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.schemas.hosts import RetainedSandboxBeat
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

#: The most incidents one prompt's note lists; the rest are counted.
MAX_TOLD = 5
#: The most characters of a path that a note names.
_MOST_PATH = 200
#: The incident rows one note reads; the count covers the rest.
_TOLD_KINDS = sorted(KINDS_TOLD_TO_AGENT | {kind + REPEATED_SUFFIX for kind in KINDS_TOLD_TO_AGENT})

BROWSER_NOTE = (
    "[Platform note] This sandbox has a Chromium browser, shared with the other chats in this workspace. "
    "`cloud-agent-browser start` prints its CDP WebSocket URL; any CDP client can drive it. "
    "Save screenshots and downloads under /workspace/.cloud-agent-artifacts, where the user "
    "sees them.\n\n"
)


def _row(incident: SandboxIncident) -> dict[str, Any]:
    """The event-table row of one reported incident, with the notice it puts in turns."""
    details: dict[str, Any] = {
        "incident_id": incident.incident_id,
        "scope": incident.scope,
        "observed_at": datetime.fromtimestamp(incident.observed_at, UTC).isoformat(),
        "count": incident.count,
        **incident.details,
    }
    if incident.thread_id is not None:
        details["thread_id"] = incident.thread_id
    row: dict[str, Any] = {"event_type": f"incident.{incident.kind}", "details": details}
    payload = _notice(row)
    if payload is not None:
        row["notice"] = {"payload": payload, "thread_id": incident.thread_id}
    return row


def _notice(row: dict[str, Any]) -> dict[str, Any] | None:
    """The ``lifecycle`` payload the chat shows for one stored row, if it shows one."""
    kind = row["event_type"].removeprefix("incident.")
    if kind not in KINDS_SHOWN_TO_USER:
        return None  # a summary of repeats, a drop count, or one nobody is shown
    details = row["details"]
    notice: dict[str, Any] = {"phase": "sandbox_incident", "incident": kind}
    if kind == "mcp_server_failed":
        notice["alias"] = details.get("alias")
        notice["server_phase"] = details.get("phase")
    return notice


async def record_heartbeat_incidents(
    store: Storage, host: str, retained: Sequence[RetainedSandboxBeat]
) -> bool:
    """Store each reported group's incidents, and show new ones in the turns they broke.

    Whether every row was stored: a host forgets its rows only on that answer. A
    group's rows and notices commit together. Never raises into the heartbeat.
    """
    complete = True
    for group in retained:
        if not group.incidents:
            continue
        try:
            await store.sandbox_incidents.record_sandbox_incidents(
                host=host,
                sandbox_id=group.sandbox_id,
                generation=group.generation,
                incidents=[_row(incident) for incident in group.incidents],
            )
        except Exception:
            complete = False
            logger.exception(
                "sandbox incidents could not be stored",
                extra={"event": "sandbox_incidents_failed", "sandbox_id": group.sandbox_id},
            )
    return complete


def _clock(details: dict[str, Any]) -> str:
    try:
        return datetime.fromisoformat(str(details.get("observed_at"))).strftime("%H:%M UTC")
    except ValueError:
        return "an unknown time"


def _quoted(path: str) -> str:
    """A path as a note names it. An agent chose it, so it cannot end its quotes or its line."""
    shown = path if len(path) <= _MOST_PATH else f"{path[:_MOST_PATH]}…"
    return "".join(
        char if char.isprintable() and char != "`" else f"\\u{ord(char):04x}" for char in shown
    ).join("``")


def _files_restored_line(at: str, details: dict[str, Any]) -> str:
    done = {
        "unknown": (
            f"At {at} the user asked to put the files in /workspace back to an earlier state, and "
            "it is not known whether that was done."
        ),
        "partial": (
            f"At {at} putting the files in /workspace back to an earlier state, as the user asked, "
            "stopped half way, so some may be old and others new."
        ),
    }.get(str(details.get("outcome")))
    if done is None:
        files = int(details.get("files") or 0)
        paths = [_quoted(str(path)) for path in details.get("paths") or []]
        named = ""
        if paths:
            more = files - len(paths)
            named = ": " + ", ".join(paths) + (f" and {more} more" if more > 0 else "")
        done = (
            f"At {at} the user put the files in /workspace back to an earlier state, which changed "
            f"or removed {files} file(s){named}. Do not redo what they undid."
        )
    return f"{done} Read a file again before you rely on what you knew of it."


def incident_line(event_type: str, details: dict[str, Any]) -> str:
    """One incident, as the agent's note says it."""
    kind = event_type.removeprefix("incident.")
    at = _clock(details)
    if kind.endswith(REPEATED_SUFFIX):
        times = int(details.get("count") or 1)
        return f"{incident_line('incident.' + base_kind(kind), details)} It happened {times} more time(s)."
    if kind == FILES_RESTORED_KIND:
        return _files_restored_line(at, details)
    alias = f"`{details.get('alias')}`"
    return {
        "out_of_memory": f"The sandbox ran out of memory at {at}, and some processes were stopped.",
        "container_exited": (
            f"The sandbox stopped unexpectedly at {at} and was started again; "
            "processes that were running then are gone."
        ),
        "browser_crashed": f"The browser stopped at {at}; pages that were open are gone.",
        "mcp_server_failed": (
            f"The MCP server {alias} stopped unexpectedly at {at}."
            if details.get("phase") == "crashed"
            else f"The MCP server {alias} could not start at {at}."
        ),
        DROPPED_KIND: f"More incidents happened around {at} than were recorded.",
    }.get(kind, f"Something went wrong in the sandbox at {at}.")


@dataclass(frozen=True)
class SandboxNotes:
    """What a claim's prompt says about the sandbox, and the cursor it tells through."""

    browser: bool = False
    incident_lines: tuple[str, ...] = ()
    untold: int = 0

    def incidents_text(self) -> str:
        """The incident note, prepended to the prompt; empty when there is nothing to tell."""
        if not self.incident_lines:
            return ""
        more = self.untold - len(self.incident_lines)
        lines = [f"- {line}" for line in self.incident_lines]
        if more > 0:
            lines.append(f"- And {more} more.")
        return (
            "[Platform note] Since you were last told, in this chat's sandbox:\n"
            + "\n".join(lines)
            + "\n\n"
        )


async def _show_unsaved(store: Storage, claim: Mapping[str, Any]) -> None:
    """Show in this turn that the sandbox's last stop left no copy of it, if none came since.

    The stop comes after the turn it follows, so no turn was running to show it in.
    """
    unsaved = await store.sandbox_incidents.untold_incidents(
        thread_id=str(claim["thread_id"]), kinds=sorted(KINDS_SHOWN_IN_NEXT_TURN), limit=1
    )
    if unsaved is None or not unsaved["rows"]:
        return
    kind = str(unsaved["rows"][0]["event_type"]).removeprefix("incident.")
    await store.sandbox_incidents.show_in_attempt(
        attempt_id=int(claim["attempt_id"]),
        lease_generation=int(claim["lease_generation"]),
        job_id=str(claim["id"]),
        payload={"phase": "sandbox_incident", "incident": kind},
    )


async def sandbox_notes(store: Storage, claim: Mapping[str, Any]) -> SandboxNotes:
    """What this claim tells the agent about its sandbox; marks what it told.

    The mark moves the chat's cursor only once this attempt's ``turn_started`` event
    is stored, so a claim whose prompt never went out tells the incidents again.
    """
    thread_id = str(claim["thread_id"])
    attempt_id = int(claim["attempt_id"])
    browser = int(claim.get("turn_no") or 1) <= 1
    try:
        untold = await store.sandbox_incidents.untold_incidents(
            thread_id=thread_id, kinds=_TOLD_KINDS, limit=50
        )
        if untold is None:
            return SandboxNotes(browser=browser)
        await _show_unsaved(store, claim)
        await store.sandbox_incidents.mark_attempt_incidents(
            attempt_id=attempt_id, thread_id=thread_id, through_id=int(untold["through_id"])
        )
    except Exception:
        logger.exception(
            "sandbox incidents could not be read for a claim",
            extra={"event": "sandbox_incidents_unread", "thread_id": thread_id},
        )
        return SandboxNotes(browser=browser)
    rows = untold["rows"]
    told = sorted(rows, key=lambda row: str(row["details"].get("observed_at")), reverse=True)
    return SandboxNotes(
        browser=browser,
        incident_lines=tuple(
            incident_line(row["event_type"], row["details"]) for row in told[:MAX_TOLD]
        ),
        untold=int(untold["total"]),
    )
