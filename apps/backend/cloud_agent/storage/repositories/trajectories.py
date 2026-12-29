"""Reading what was recorded of the turns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.trajectory import Attempt, AttemptTrajectory, OwnTurn
from cloud_agent.storage._sql.attempt_totals import (
    JOIN_TOTALS_SQL,
    TOTALS_COLUMNS_SQL,
    totals_of_row,
)
from cloud_agent.storage._sql.trajectory import SPAN_COLUMNS_SQL, span_of_row

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    import asyncpg

    from cloud_agent_shared.trajectory.facts import Kind

#: The turns ``j`` with their attempts ``a``, one row for a turn that has none.
_ATTEMPTS_SQL: Final = f"""
    SELECT j.id AS job_id, a.id, a.attempt_no AS no, a.status, a.continuity_mode, a.context_status,
           a.started_at, a.finished_at, {TOTALS_COLUMNS_SQL}{{more}}
    FROM agent_jobs j
    LEFT JOIN agent_attempts a ON a.job_id = j.id
    {JOIN_TOTALS_SQL}
"""
_IS_OWN_SQL: Final = """
    j.user_id = $2
    AND EXISTS (SELECT FROM agent_threads t WHERE t.id = j.thread_id AND t.deleted_at IS NULL)
"""

#: Up to ``$3`` attempts, and one row more for each turn that may have none.
_TURNS_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")}
    WHERE j.id = ANY($1::text[]) AND {_IS_OWN_SQL}
    ORDER BY j.id, a.attempt_no, a.id
    LIMIT $3 + CARDINALITY($1)
"""

#: The statement's snapshot, as a text that sorts with the time it was taken. The next transaction
#: id only grows, and while it stays, the transactions still running only become fewer.
_VERSION_SQL: Final = """
    LPAD(pg_snapshot_xmax(pg_current_snapshot())::text, 20, '0') || '.' || LPAD(
        (999999 - (SELECT COUNT(*) FROM pg_snapshot_xip(pg_current_snapshot())))::text, 6, '0')
"""
_OWN_TURN_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more=f", j.model_connection_id, {_VERSION_SQL} AS version")}
    WHERE j.id = $1 AND {_IS_OWN_SQL}
    ORDER BY a.attempt_no, a.id
"""
_CONVERSATION_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")}
    WHERE j.thread_id = (SELECT thread_id FROM agent_jobs WHERE id = $1) AND {_IS_OWN_SQL}
    ORDER BY j.turn_no, j.id, a.attempt_no, a.id
"""
_TURN_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")} WHERE j.id = $1 ORDER BY a.attempt_no, a.id
"""
_ATTEMPT_SQL: Final = f"{_ATTEMPTS_SQL.format(more='')} WHERE j.id = $1 AND a.id = $2"

_SPANS_SQL: Final = f"""
    SELECT {SPAN_COLUMNS_SQL} FROM agent_spans
    WHERE attempt_id = $1 AND kind = ANY($2::text[])
    ORDER BY opened, no
    LIMIT $3
"""


class PostgresTrajectoryRepository:
    """Turns as the spans that were recorded of them.

    A method without ``user_id`` leaves it to the caller to check who may read the turn.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def attempts(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[Attempt]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. An
        answer with ``limit`` attempts or more can lack some.
        """
        return _by_turn(await self._pool.fetch(_TURNS_SQL, job_ids, user_id, limit))

    async def own_turn(self, job_id: str, *, user_id: str) -> OwnTurn | None:
        """The user's turn, or None if it is not theirs or its conversation was deleted."""
        rows = await self._pool.fetch(_OWN_TURN_SQL, job_id, user_id)
        if not rows:
            return None
        return OwnTurn(
            attempts=_by_turn(rows)[job_id],
            model_connection_id=rows[0]["model_connection_id"],
            version=rows[0]["version"],
        )

    async def conversation(self, job_id: str, *, user_id: str) -> dict[str, list[Attempt]] | None:
        """The attempts of every turn in the conversation of ``job_id``, or None as above."""
        return _by_turn(await self._pool.fetch(_CONVERSATION_SQL, job_id, user_id)) or None

    async def turn(self, job_id: str) -> list[Attempt]:
        """The attempts of a turn, oldest first."""
        return _by_turn(await self._pool.fetch(_TURN_SQL, job_id)).get(job_id, [])

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such."""
        async with self._pool.acquire() as conn:
            # First, so that an attempt that ends meanwhile still reads as running, and is read
            # again.
            row = await conn.fetchrow(_ATTEMPT_SQL, job_id, attempt_id)
            if row is None:
                return None
            spans = await conn.fetch(_SPANS_SQL, attempt_id, list(kinds), limit + 1)
        return AttemptTrajectory(
            attempt=_attempt_of_row(row),
            spans=tuple(map(span_of_row, spans[:limit])),
            cut=len(spans) > limit,
        )


def _by_turn(rows: Iterable[Any]) -> dict[str, list[Attempt]]:
    """The attempts of each turn in ``rows``, in their order; none for a turn that has none."""
    turns: dict[str, list[Attempt]] = {}
    for row in rows:
        attempts = turns.setdefault(row["job_id"], [])
        if row["id"] is not None:
            attempts.append(_attempt_of_row(row))
    return turns


def _attempt_of_row(row: Any) -> Attempt:
    return Attempt(
        id=row["id"],
        no=row["no"],
        status=row["status"],
        continuity_mode=row["continuity_mode"],
        context_status=row["context_status"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        totals=totals_of_row(row),
    )
