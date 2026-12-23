"""The locks that order owners' installation snapshots, and discarding an environment's."""

from __future__ import annotations

from typing import Any


async def lock_environment_snapshots(conn: Any, user_id: str) -> None:
    """Take the owner's snapshot lock, before any of their snapshot or environment-run rows.

    A write that locks more than one of an owner's installation snapshots,
    or a snapshot and its run, takes this first and holds it to the end of
    its transaction, so no two of them take those rows in different orders.
    A receipt takes the snapshot it makes ready and its run, then the older
    builds it supersedes and the snapshots the owner's quota evicts; a
    deletion takes an environment's snapshots in whatever order its one
    statement scans them, then their runs.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('agent-environment-snapshots:' || $1, 0))",
        user_id,
    )


async def lock_team_environment_snapshots(conn: Any, environment_ids: list[str]) -> list[str]:
    """Take the snapshot lock of every member with a snapshot of these team environments.

    A team environment's snapshots belong to whichever members built them, so
    a write over several of them takes each of those owners' locks, in one
    order, before any of the rows. Returns the owners; a snapshot queued by
    anyone else afterwards is not the write's to touch.
    """
    owners = [
        row["user_id"]
        for row in await conn.fetch(
            "SELECT DISTINCT user_id FROM agent_environment_snapshots "
            "WHERE environment_id=ANY($1::text[]) ORDER BY user_id",
            environment_ids,
        )
    ]
    for owner in owners:
        await lock_environment_snapshots(conn, owner)
    return owners


async def discard_environment_snapshots(
    conn: Any, owners: list[str], environment_ids: list[str], detail: str
) -> int:
    """Hand the environments' snapshots to a host for deletion and cancel their builds; how many.

    The caller holds the snapshot locks of ``owners``, whose snapshots go: the
    statement below locks them in whatever order it scans them, and a receipt
    holding one of them may be waiting for another.
    """
    rows = await conn.fetch(
        "UPDATE agent_environment_snapshots SET state=CASE WHEN object_key IS NULL THEN 'deleted' ELSE 'deleting' END, "
        "detail=$3, updated_at=NOW(), "
        "deleted_at=CASE WHEN object_key IS NULL THEN NOW() ELSE NULL END "
        "WHERE user_id=ANY($1::text[]) AND environment_id=ANY($2::text[]) "
        "AND state IN ('queued','building','ready','superseded','failed') "
        "RETURNING run_id",
        owners,
        environment_ids,
        detail,
    )
    await conn.execute(
        "UPDATE agent_environment_runs SET cancel_requested=TRUE, cleanup_complete=(host IS NULL), "
        "state='cancelled', detail='The installation snapshot was deleted', "
        "finished_at=NOW(), updated_at=NOW() "
        "WHERE id=ANY($1::text[]) AND user_id=ANY($2::text[]) AND purpose='prebuild' AND state IN ('queued','running')",
        [row["run_id"] for row in rows if row["run_id"]],
        owners,
    )
    return len(rows)
