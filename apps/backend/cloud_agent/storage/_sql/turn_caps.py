"""How many turns one owner may run at once: the one place that decides it.

``agent_local_accounts.max_running_turns`` is an administrator's exception for
one account, and replaces the deployment's cap (the
``turns.max_running_per_user`` setting, which the caller reads and passes as
``default``). The column holds:

- ``NULL``: no exception, so the deployment's cap applies;
- ``0``: an exception that sets no limit;
- ``N``: an exception of ``N`` turns.

The *effective* cap this module computes is a number, or ``NULL`` (``None``)
for no limit, whether the setting or an exception says so. An owner with no
account row has no exception.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import ATTEMPT_ABORTED

if TYPE_CHECKING:
    from collections.abc import Iterable


def effective_running_cap(owner: str, default: str) -> str:
    """SQL: the cap on ``owner``'s running turns, ``NULL`` for no limit.

    Args:
        owner: A trusted SQL expression naming the owner's id.
        default: The placeholder of the deployment's cap, ``0`` for no limit.
    """
    return (
        "NULLIF(COALESCE((SELECT capped.max_running_turns FROM agent_local_accounts capped "
        f"WHERE capped.id = {owner}), {default}::bigint), 0)"
    )


def owners_at_running_cap(default: str) -> str:
    """SQL: the owners who may start no further turn, for ``ARRAY(...)`` or ``IN (...)``.

    One row for each owner with a turn running is read, never the queue. An
    owner with none running is never at a cap, which is at least one.
    """
    return f"""
            SELECT active.user_id FROM (
                SELECT user_id, COUNT(*) AS running FROM agent_jobs
                WHERE state = 'running' GROUP BY user_id
            ) active
            WHERE {effective_running_cap("active.user_id", default)} <= active.running"""


def last_at_running_cap(owner: str, default: str, *, since: str, until: str) -> str:
    """SQL: when ``owner`` last stopped being at their cap, or ``NULL`` for never.

    That is the last end of a turn, after ``since`` and up to ``until``, before
    which as many of the owner's turns ran as the cap allows. Until then the
    cap kept their queued turns waiting, and only from then on a Host could.

    A turn runs exactly while one of its attempts does, and attempts keep both
    times, so who ran when is known. An ``aborted`` attempt is left out: it was
    handed back before the agent had the prompt, and may be handed back again
    without limit, so counting it could hide for as long that nothing starts.
    A ``superseded`` one may not have got further either, but it held the
    owner's place until its lease ended, and the retry budget bounds how often.

    Which cap applied then is not recorded: the one that applies now is used
    for the whole time. Always ``NULL`` for an owner without a limit. It reads
    the owner's attempts, so ask it once for each owner, not for each turn.

    Args:
        owner: A trusted SQL expression naming the owner's id.
        default: The placeholder of the deployment's cap, ``0`` for no limit.
        since: SQL: ends up to this time are of no interest.
        until: SQL: only turns that started before this time are looked at.
    """
    return f"""(
        SELECT MAX(change.at) FROM (
            SELECT moment.at, moment.step,
                   -- Ends before starts at the same time: the place was free first.
                   SUM(moment.step) OVER (
                       ORDER BY moment.at, moment.step ROWS UNBOUNDED PRECEDING
                   ) AS running
            FROM agent_jobs own
            JOIN agent_attempts ran ON ran.job_id = own.id
            CROSS JOIN LATERAL (
                VALUES (ran.started_at, 1), (ran.finished_at, -1)
            ) AS moment (at, step)
            WHERE own.user_id = {owner}
              -- What ends a turn's run writes the turn too, so the attempts of
              -- turns written last before need no look. An attempt closed
              -- after its turn had moved on held no place by then.
              AND (own.state = 'running' OR own.updated_at > {since})
              AND ran.status <> '{ATTEMPT_ABORTED}'
              AND ran.started_at < {until}
              AND (ran.finished_at IS NULL OR ran.finished_at > {since})
              AND moment.at IS NOT NULL
        ) change
        WHERE change.step = -1 AND change.at <= {until}
          AND change.running + 1 >= {effective_running_cap(owner, default)}
    )"""


#: Whether the owner ``$1`` may start one more turn under the deployment's cap
#: ``$2``. A turn asked to stop still counts until it ends: it still holds its
#: host's slot.
OWNER_HAS_RUNNING_PLACE_SQL = f"""
SELECT ({effective_running_cap("$1::text", "$2")} <= (
    SELECT COUNT(*) FROM agent_jobs WHERE user_id = $1 AND state = 'running'
)) IS NOT TRUE
"""

#: Whether the owner ``$1`` runs as many turns as the cap allows, or more,
#: without the turn ``$3``. ``FALSE`` for an owner without a limit.
_OWNER_AT_CAP_SQL = f"""
SELECT ({effective_running_cap("$1::text", "$2")} <= (
    SELECT COUNT(*) FROM agent_jobs
    WHERE user_id = $1 AND state = 'running' AND id IS DISTINCT FROM $3::text
)) IS TRUE
"""

_RUNNING_PLACES_SQL = f"""
SELECT o.user_id, {effective_running_cap("o.user_id", "$2")} AS cap, (
    SELECT COUNT(*) FROM agent_jobs j WHERE j.user_id = o.user_id AND j.state = 'running'
) AS running
FROM unnest($1::text[]) AS o (user_id)
"""


async def owner_has_running_place(conn: Any, owner: str, *, default: int) -> bool:
    """Whether ``owner``'s effective cap leaves room for one more running turn now."""
    return bool(await conn.fetchval(OWNER_HAS_RUNNING_PLACE_SQL, owner, default))


async def owner_at_running_cap(
    conn: Any, owner: str, *, default: int, except_job_id: str | None
) -> bool:
    """Whether ``owner``'s running turns, but for one, have reached their effective cap."""
    return bool(await conn.fetchval(_OWNER_AT_CAP_SQL, owner, default, except_job_id))


async def running_places(
    conn: Any, owners: Iterable[str], *, default: int
) -> dict[str, int | None]:
    """How many more turns each owner may start now, ``None`` for no limit."""
    rows = await conn.fetch(_RUNNING_PLACES_SQL, sorted(set(owners)), default)
    return {
        row["user_id"]: None if row["cap"] is None else max(0, row["cap"] - row["running"])
        for row in rows
    }


__all__ = [
    "OWNER_HAS_RUNNING_PLACE_SQL",
    "effective_running_cap",
    "last_at_running_cap",
    "owner_at_running_cap",
    "owner_has_running_place",
    "owners_at_running_cap",
    "running_places",
]
