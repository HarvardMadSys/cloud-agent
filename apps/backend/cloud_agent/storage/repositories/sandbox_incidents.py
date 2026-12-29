"""The incidents a host reports for its sandboxes, and what each chat was told.

Incidents are ``incident.<kind>`` rows of ``agent_sandbox_events``. The unique index
``uq_agent_sandbox_events_incident`` makes a row a host sends again a no-op. A row and the notices
it puts in running turns commit together, so a committed row was notified and its replay notifies
nobody twice. Rows are inserted before the running attempts are locked, in id order, so no runner
append waits on anything this holds. See "Sandbox incidents" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.storage._sql.event_batches import append_attempt_events
from cloud_agent.storage._sql.incidents import INCIDENT_ENDED_SQL
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import asyncpg

    from cloud_agent.ports.change_wakes import ChangeWakes

_INSERT_INCIDENT_SQL = """
INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source, details)
VALUES ($1, $2, $3, 'host', $4::jsonb)
ON CONFLICT (sandbox_id, (details->>'incident_id'))
    WHERE starts_with(event_type, 'incident.') DO NOTHING
RETURNING id
"""

_RUNNING_TURNS_SQL = """
SELECT a.id AS attempt_id, a.lease_generation, a.job_id, m.thread_id
FROM agent_thread_sandbox_memberships m
JOIN agent_attempts a ON a.id = m.active_attempt_id
WHERE m.sandbox_id = $1
  AND a.status = 'running'
  AND a.lease_expires_at > clock_timestamp()
ORDER BY a.id
"""

_CURSOR_SQL = """
SELECT m.sandbox_id, c.told_through,
       (SELECT max(e.id) FROM agent_sandbox_events e
        WHERE e.sandbox_id = m.sandbox_id AND starts_with(e.event_type, 'incident.')) AS newest
FROM agent_thread_sandbox_memberships m
LEFT JOIN agent_thread_incident_cursors c ON c.thread_id = m.thread_id
WHERE m.thread_id = $1
"""

_UNTOLD_FROM_SQL = f"""
FROM agent_sandbox_events e
WHERE e.sandbox_id = $1 AND e.id > $2 AND e.id <= $3
  AND e.event_type = ANY($4::text[])
  AND (e.details->>'scope' = 'sandbox' OR e.details->>'thread_id' = $5)
  AND NOT {INCIDENT_ENDED_SQL}
"""

_UNTOLD_SQL = f"""
SELECT e.id, e.event_type, e.details
{_UNTOLD_FROM_SQL}
ORDER BY e.id DESC
LIMIT $6
"""

_UNTOLD_COUNT_SQL = f"SELECT count(*) {_UNTOLD_FROM_SQL}"

#: A chat whose cursor the membership trigger did not start starts here.
_START_SQL = """
INSERT INTO agent_thread_incident_cursors (thread_id, told_through)
VALUES ($1, $2)
ON CONFLICT (thread_id) DO NOTHING
"""

_MARK_SQL = """
INSERT INTO agent_attempt_incident_marks (attempt_id, thread_id, through_id)
VALUES ($1, $2, $3)
ON CONFLICT (attempt_id) DO UPDATE SET through_id = EXCLUDED.through_id
"""


class PostgresSandboxIncidentRepository:
    """Incidents, the turns they are shown in, and each chat's told-through cursor."""

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """Use the caller's pool; ``wakes`` hears which turns were told, once committed."""
        self._pool = pool
        self._wakes = wakes

    async def record_sandbox_incidents(
        self,
        *,
        host: str,
        sandbox_id: str,
        generation: int,
        incidents: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Store a host's rows for a sandbox that host holds; the rows newly stored.

        Each row is ``{event_type, details, notice?}``. A row whose
        ``incident_id`` is already stored is not stored again and is not
        returned. A sandbox the host does not hold stores nothing.

        A ``notice`` (``{payload, thread_id}``) is a ``lifecycle`` payload for
        the running turns the row concerns: every member's, or only
        ``thread_id``'s. It is appended, lease-fenced, in the transaction that
        stores the row, so either both happen or neither does, and a row
        stored once is never notified twice. Once that commits, those turns'
        streams are woken to read it.
        """
        if not incidents:
            return []
        stored: list[dict[str, Any]] = []
        told: list[str] = []
        async with self._pool.acquire() as conn, conn.transaction():
            held = await conn.fetchval(
                "SELECT 1 FROM agent_sandboxes WHERE id = $1 AND host = $2", sandbox_id, host
            )
            if held is None:
                return []
            for incident in incidents:
                event_id = await conn.fetchval(
                    _INSERT_INCIDENT_SQL,
                    sandbox_id,
                    generation,
                    incident["event_type"],
                    json.dumps(incident["details"]),
                )
                if event_id is not None:
                    stored.append({"id": int(event_id), **incident})
            notices = [row["notice"] for row in stored if row.get("notice")]
            if notices:
                told = await _notify_running_turns(conn, sandbox_id, notices)
        if told:
            await self._wakes.committed(job_events=told)
        return stored

    async def untold_incidents(
        self, *, thread_id: str, kinds: Sequence[str], limit: int
    ) -> dict[str, Any] | None:
        """The incidents ``thread_id`` has not been told, of ``kinds``.

        ``{"through_id", "rows", "total"}``: ``through_id`` is the newest
        incident of the chat's sandbox, of any kind, which the cursor may move
        to; ``rows`` the newest ``limit`` of those to tell, each
        ``{id, event_type, details}``. A chat never told anything is told
        nothing and starts at ``through_id``. ``None`` when its sandbox has no
        incident. An archive or checkpoint that was not stored is left out once
        the sandbox has a later checkpoint.
        """
        async with self._pool.acquire() as conn:
            cursor = await conn.fetchrow(_CURSOR_SQL, thread_id)
            if cursor is None:
                return None  # in no sandbox
            if cursor["told_through"] is None:
                # The membership's trigger starts every cursor; one it missed begins after
                # everything already recorded.
                await conn.execute(_START_SQL, thread_id, int(cursor["newest"] or 0))
                return None
            if cursor["newest"] is None:
                return None
            newest = int(cursor["newest"])
            told = int(cursor["told_through"])
            if told >= newest:
                return {"through_id": told, "rows": [], "total": 0}
            event_types = [f"incident.{kind}" for kind in kinds]
            args = (cursor["sandbox_id"], told, newest, event_types, thread_id)
            rows = await conn.fetch(_UNTOLD_SQL, *args, limit)
            total = int(await conn.fetchval(_UNTOLD_COUNT_SQL, *args))
        return {
            "through_id": newest,
            "rows": [
                {
                    "id": int(row["id"]),
                    "event_type": row["event_type"],
                    "details": load_json(row["details"]),
                }
                for row in rows
            ],
            "total": total,
        }

    async def show_in_attempt(
        self, *, attempt_id: int, lease_generation: int, job_id: str, payload: Mapping[str, Any]
    ) -> None:
        """Append a notice to one running turn and wake its streams; nothing without its lease."""
        async with self._pool.acquire() as conn, conn.transaction():
            shown = await append_attempt_events(
                conn,
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                events=(ReportedEvent.now("lifecycle", dict(payload)),),
            )
        if shown is not None:
            await self._wakes.committed(job_events=[job_id])

    async def mark_attempt_incidents(
        self, *, attempt_id: int, thread_id: str, through_id: int
    ) -> None:
        """Record what an attempt's prompt told; its ``turn_started`` moves the cursor there."""
        async with self._pool.acquire() as conn:
            await conn.execute(_MARK_SQL, attempt_id, thread_id, through_id)


async def _notify_running_turns(
    conn: Any, sandbox_id: str, notices: Sequence[Mapping[str, Any]]
) -> list[str]:
    """Append each notice to the running turns it concerns; the jobs of the turns told."""
    told: list[str] = []
    for turn in await conn.fetch(_RUNNING_TURNS_SQL, sandbox_id):
        events = tuple(
            ReportedEvent.now("lifecycle", dict(notice["payload"]))
            for notice in notices
            if notice.get("thread_id") in (None, turn["thread_id"])
        )
        # ``None``: the turn lost its lease meanwhile, and is not told.
        if events and (
            await append_attempt_events(
                conn,
                attempt_id=int(turn["attempt_id"]),
                lease_generation=int(turn["lease_generation"]),
                events=events,
            )
            is not None
        ):
            told.append(str(turn["job_id"]))
    return told
