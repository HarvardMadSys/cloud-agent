"""What came before an attempt, as the rules on trying a turn again want it."""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.execution import ATTEMPT_ABORTED
from cloud_agent.domain.turn_endings import Tries
from cloud_agent.storage._sql.jobs import release_reason_sql
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_UNAVAILABLE

#: The longest pause between two hand-backs for an absent sandbox manager that belong to one
#: absence, in seconds: the longest wait before a retry, four minutes, and a claim that then fails.
_UNSERVED_RUN_GAP_S = 600


def unserved_sql(attempt: str) -> str:
    """Two columns on the row ``attempt`` of ``agent_attempts``, a trusted alias.

    ``unserved_attempts`` counts the turn's attempts before it that were handed back because their
    sandbox manager was away. ``unserved_seconds`` is how long before its claim the present absence
    began.
    """
    backs = f"""
        SELECT b.finished_at AS at FROM agent_attempts b
        WHERE b.job_id = {attempt}.job_id AND b.attempt_no < {attempt}.attempt_no
          AND b.status = '{ATTEMPT_ABORTED}'
          AND {release_reason_sql("b")} = '{SANDBOX_MANAGER_UNAVAILABLE}'
    """
    return f"""
        (SELECT COUNT(*) FROM ({backs}) backs) AS unserved_attempts,
        -- Since the first of those that followed each other closely: after a longer pause, this
        -- attempt's claim included, the manager has answered in between.
        (SELECT EXTRACT(EPOCH FROM MAX(at) - MAX(at) FILTER (WHERE first))
         FROM (SELECT at, COALESCE(at - LAG(at) OVER (ORDER BY at)
                                   > make_interval(secs => {_UNSERVED_RUN_GAP_S}), TRUE) AS first
               FROM ({backs} UNION ALL SELECT {attempt}.started_at) backs) runs
        )::float8 AS unserved_seconds
    """


async def read_tries(conn: Any, where: str, *args: Any) -> Tries | None:
    """The attempts of a turn up to the one ``a`` that ``where`` finds, or ``None`` without it."""
    row = await conn.fetchrow(
        f"SELECT a.attempt_no, {unserved_sql('a')} FROM agent_attempts a WHERE {where}", *args
    )
    if row is None:
        return None
    return Tries(
        attempt_no=row["attempt_no"],
        unserved=row["unserved_attempts"],
        unserved_s=row["unserved_seconds"],
    )
