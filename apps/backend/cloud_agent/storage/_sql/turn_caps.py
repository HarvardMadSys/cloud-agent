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
    "owner_at_running_cap",
    "owner_has_running_place",
    "owners_at_running_cap",
    "running_places",
]
