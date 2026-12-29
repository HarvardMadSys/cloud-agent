"""Erasing a deleted account's Agent data: every owner row, children first.

An account's data is every table that has a ``user_id`` column, the rows that
reference those through foreign keys, and the rows of
:data:`THREAD_KEYED_TABLES`, which only name its conversations. This module deletes all of it in the
caller's transaction, walking the foreign keys from the catalog so a table
added later is covered too:

- A referencing row is deleted before the row it references. A reference that
  would close a cycle (a job pointing at its current attempt) is cleared
  first: the columns of its key that may be NULL are set to NULL.
- **Another owner's row is never touched.** If a row to delete is in a table
  with a ``user_id`` and belongs to someone else (a fork in another owner's
  sandbox, a team other members still use), the erasure stops with
  :class:`ErasureBlocked` naming the table, and the transaction rolls back.
- A sandbox's history is append-only. Its trigger lets a row be deleted only
  while the transaction has set :data:`ERASING_SETTING` to the owner of the
  sandbox (``0169_erase_sandbox_events``).

What runs outside the database is the caller's precondition: the account is
deleted, its termination acknowledged, none of its turns queued, running or
resident, every sandbox it owns already deleted, and every environment run of
it cleaned up by its host (:func:`require_hosts_clean`): a host learns what to
clean only from those rows. A host removed from the pool is never asked again, so
erasure does not wait for it: what it may still hold is returned for the operator
(:mod:`cloud_agent.storage._sql.erasure_leftovers`). Sandbox deletion archives and environment snapshots
are objects in the bucket whose rows go; their keys are returned for the operator.

**Teams** (:func:`settle_teams`) are shared, so the walk does not reach them
by ``user_id``. Before it runs, a team the account owns alone is deleted as
its owner would delete it; one other members still use stops the erasure
(``team_transfer_required``) until an administrator hands it to one of them;
invitations the account issued stop working; and a team environment it
created stays with its team, recorded as the team owner's. One of a deleted
team nobody may use again: it is erased, and the bindings and defaults of others
that still name it let go of it, the one write to another owner's rows. What stays are ids
in team, audit and invitation columns that name a person without owning a row.
They name an erased account, which nothing can resolve to a person again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from cloud_agent.domain.accounts import listed
from cloud_agent.domain.compute import ENDING_A_COPY
from cloud_agent.storage._sql.environment_snapshots import (
    discard_environment_snapshots,
    lock_team_environment_snapshots,
)
from cloud_agent.storage._sql.erasure_leftovers import (
    RUN_ON_REMOVED_HOST_SQL,
    UNCLEANED_RUN_SQL,
    UNDELETED_SANDBOXES_SQL,
    servers_with_copies,
)

#: Tables erased by the account flow itself, not by this walk.
_SKIP_PREFIX = "agent_local_"
#: Tables whose ``thread_id`` names a conversation with no foreign key for the
#: walk to follow.
THREAD_KEYED_TABLES = ("agent_goal_wakeups", "agent_operation_measurements")
#: Walks over the owner tables before the erasure gives up on a moving target.
_PASSES = 4
#: The setting, local to the transaction, that names the account whose sandbox
#: history ``agent_reject_sandbox_event_mutation`` lets this transaction delete.
ERASING_SETTING = "agent.erasing_account"


class ErasureBlocked(Exception):
    """The account's data cannot be erased without touching another owner's, or yet."""

    def __init__(
        self, message: str, table: str | None = None, *, code: str = "erase_blocked"
    ) -> None:
        """Keep the table that blocked it and the refusal code the administrator sees."""
        super().__init__(message)
        self.table = table
        self.code = code


@dataclass(frozen=True)
class _Reference:
    child: str
    child_cols: tuple[str, ...]
    parent_cols: tuple[str, ...]
    #: The ``child_cols`` that may be NULL. PostgreSQL does not check a key with
    #: a NULL in it, so clearing them releases the row the key names.
    nullable_cols: tuple[str, ...]


@dataclass
class _Walk:
    references: dict[str, list[_Reference]]
    owned: set[str]
    deleted: dict[str, int] = field(default_factory=dict)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _cols(names: tuple[str, ...]) -> str:
    return ", ".join(_quote(name) for name in names)


async def _references(conn: Any) -> dict[str, list[_Reference]]:
    """Every foreign key in this schema, keyed by the table it references."""
    rows = await conn.fetch(
        """
        SELECT parent.relname AS parent, child.relname AS child,
               array_agg(ca.attname ORDER BY k.ord) AS child_cols,
               array_agg(pa.attname ORDER BY k.ord) AS parent_cols,
               coalesce(
                   array_agg(ca.attname ORDER BY k.ord) FILTER (WHERE NOT ca.attnotnull), '{}'
               ) AS nullable_cols
        FROM pg_constraint c
        JOIN pg_class parent ON parent.oid = c.confrelid
        JOIN pg_class child ON child.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = child.relnamespace AND n.nspname = current_schema()
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k(ck, pk, ord)
        JOIN pg_attribute ca ON ca.attrelid = c.conrelid AND ca.attnum = k.ck
        JOIN pg_attribute pa ON pa.attrelid = c.confrelid AND pa.attnum = k.pk
        WHERE c.contype = 'f'
        GROUP BY c.oid, parent.relname, child.relname
        """
    )
    graph: dict[str, list[_Reference]] = {}
    for row in rows:
        graph.setdefault(row["parent"], []).append(
            _Reference(
                child=row["child"],
                child_cols=tuple(row["child_cols"]),
                parent_cols=tuple(row["parent_cols"]),
                nullable_cols=tuple(row["nullable_cols"]),
            )
        )
    return graph


async def owner_tables(conn: Any) -> set[str]:
    """The ``agent_`` tables with a ``user_id``, as the namespace guard finds owner data."""
    rows = await conn.fetch(
        "SELECT DISTINCT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND left(table_name, 6) = 'agent_' "
        "AND column_name = 'user_id'"
    )
    return {row["table_name"] for row in rows if not row["table_name"].startswith(_SKIP_PREFIX)}


#: Tables whose rows an account has without having made anything: its name and picture, what its
#: pages were told, and settings and requests that serve only its own next steps. A new account that
#: may use Agent is sent on to set up models, so the model connection that leaves is none either: it
#: can be made again, and one that was used has a conversation.
_NO_WORK_TABLES = {
    "agent_memory_settings",
    "agent_model_account_handles",
    "agent_model_connection_checks",
    "agent_model_connections",
    "agent_notification_change_floors",
    "agent_notification_changes",
    "agent_oauth_states",
    "agent_user_profiles",
}


async def has_work(conn: Any, account_id: str) -> bool:
    """Whether the account holds anything its owner would miss, as a conversation or a team.

    A table added later counts until it is listed in :data:`_NO_WORK_TABLES`. Some of the tables have
    no index by owner. An account without work reads those in full. That is rare and short, and
    a caller's row locks keep only the owner waiting.
    """
    tables = sorted(await owner_tables(conn) - _NO_WORK_TABLES)
    rows = " OR ".join(
        f"EXISTS (SELECT 1 FROM {_quote(table)} WHERE user_id = $1)" for table in tables
    )
    return bool(await conn.fetchval(f"SELECT {rows}", account_id))


async def _delete(
    conn: Any, walk: _Walk, table: str, where: str, args: list[Any], path: tuple[str, ...]
) -> None:
    """Delete ``table`` rows matching ``where``, after everything that references them."""
    # Counted: ``EXISTS`` is planned to stop at the first row of another owner. There is usually
    # none, and that plan then looks up every row of theirs.
    if table in walk.owned and await conn.fetchval(
        f"SELECT COUNT(*) FROM {_quote(table)} WHERE ({where}) AND user_id <> $1", *args
    ):
        raise ErasureBlocked(
            "The account's data is shared with another account and cannot be erased.", table
        )
    for ref in walk.references.get(table, []):
        selected = (
            f"({_cols(ref.child_cols)}) IN (SELECT {_cols(ref.parent_cols)} "
            f"FROM {_quote(table)} WHERE {where})"
        )
        if ref.child == table and ref.nullable_cols != ref.child_cols:
            # The key also carries the conversation or the owner (a turn's parent,
            # a side chat's conversation): one statement below deletes both rows.
            continue
        if ref.child in path or ref.child == table:
            if not ref.nullable_cols:
                continue
            assignments = ", ".join(f"{_quote(col)} = NULL" for col in ref.nullable_cols)
            await conn.execute(
                f"UPDATE {_quote(ref.child)} SET {assignments} WHERE {selected}", *args
            )
            continue
        await _delete(conn, walk, ref.child, selected, args, (*path, table))
    status = await conn.execute(f"DELETE FROM {_quote(table)} WHERE {where}", *args)
    count = int(status.split()[-1])
    if count:
        walk.deleted[table] = walk.deleted.get(table, 0) + count


#: Environment runs a host has not let go of yet: still queued or running, or
#: ended and to be cleaned up by a host that is in the pool. The account's impact
#: read counts the rows of these pre-checks too.
HOST_UNSETTLED_RUNS_SQL = f"""
SELECT id, host FROM agent_environment_runs r
WHERE user_id = $1 AND (state IN ('queued', 'running')
    OR ({UNCLEANED_RUN_SQL} AND NOT {RUN_ON_REMOVED_HOST_SQL}))
ORDER BY id
"""
LIVE_ACTION_RUNS_SQL = """
SELECT id FROM agent_environment_action_runs
WHERE user_id = $1
  AND state NOT IN ('succeeded', 'failed', 'closed', 'cancelled', 'stopped', 'unknown')
ORDER BY id
"""


async def require_hosts_clean(conn: Any, account_id: str) -> None:
    """Refuse while a host still has to clean up one of the account's environment runs.

    Raises:
        ErasureBlocked: ``host_cleanup_pending``, naming the runs and hosts.
    """
    runs = await conn.fetch(HOST_UNSETTLED_RUNS_SQL, account_id)
    if runs:
        hosts = sorted({row["host"] for row in runs if row["host"]})
        raise ErasureBlocked(
            f"Environment runs {listed([row['id'] for row in runs])} still wait for "
            + (f"host {listed(hosts)} " if hosts else "a host ")
            + "to clean them up. Erase once the host has reported them clean; a host that "
            "is offline does so when it reconnects.",
            "agent_environment_runs",
            code="host_cleanup_pending",
        )
    actions = await conn.fetch(LIVE_ACTION_RUNS_SQL, account_id)
    if actions:
        raise ErasureBlocked(
            f"Environment actions {listed([row['id'] for row in actions])} are still "
            "running. Erase once they have stopped.",
            "agent_environment_action_runs",
            code="host_cleanup_pending",
        )


#: The active teams the account owns, each with whether another active member
#: still uses it (``shared``): those refuse erasure, the others go with it.
OWNED_TEAMS_SQL = (
    "SELECT t.id, t.name, EXISTS (SELECT 1 FROM agent_team_members m "
    "WHERE m.team_id = t.id AND m.user_id <> $1 AND m.state = 'active') AS shared "
    "FROM agent_teams t WHERE t.owner_user_id = $1 AND t.state = 'active' "
    "ORDER BY t.id"
)


async def settle_teams(conn: Any, account_id: str) -> dict[str, list[str]]:
    """Settle the account's teams before its rows are erased; what was done.

    Locks the teams it owns in id order, after the account row the caller
    holds and before their invitations and members, as every team write does.

    Raises:
        ErasureBlocked: ``team_transfer_required``, naming each team the
            account owns that other members still use.
    """
    owned = await conn.fetch(OWNED_TEAMS_SQL + " FOR UPDATE OF t", account_id)
    shared = [f"{row['name']} ({row['id']})" for row in owned if row["shared"]]
    if shared:
        raise ErasureBlocked(
            f"The account owns teams other members still use: {listed(shared)}. Hand each "
            "to one of its members first (Admin → Accounts → this account → Teams it owns).",
            "agent_teams",
            code="team_transfer_required",
        )
    deleted = [row["id"] for row in owned]
    for team_id in deleted:
        await conn.execute(
            "UPDATE agent_teams SET state = 'deleted', deleted_at = NOW(), "
            "revision = revision + 1, updated_at = NOW() WHERE id = $1",
            team_id,
        )
        await conn.execute(
            "INSERT INTO agent_team_audit_events (team_id, actor_user_id, action, details) "
            "VALUES ($1, $2, 'team_deleted', '{\"reason\": \"account_erased\"}'::jsonb)",
            team_id,
            account_id,
        )
    # Whatever the account issued stops working, in its teams and in others'.
    await conn.execute(
        """
        WITH issued AS (
            SELECT id FROM agent_team_invitations
            WHERE created_by_user_id = $1 OR team_id = ANY($2::text[])
        ), cancelled AS (
            UPDATE agent_team_join_requests
               SET state = 'cancelled', decided_at = NOW(), decided_by_user_id = $1
             WHERE state = 'pending' AND invitation_id IN (SELECT id FROM issued)
         RETURNING invitation_id
        )
        UPDATE agent_team_invitations SET state = 'revoked', revoked_at = NOW()
        WHERE id IN (SELECT id FROM issued)
          AND (state = 'open' OR id IN (SELECT invitation_id FROM cancelled))
        """,
        account_id,
        deleted,
    )
    # A team environment belongs to its team; ``user_id`` only says who made
    # it, and the walk would otherwise take it from the members using it.
    handed = await conn.fetch(
        "UPDATE agent_environments e SET user_id = t.owner_user_id, copy_request_key = NULL, "
        "copy_request_fingerprint = NULL, updated_at = NOW() "
        "FROM agent_teams t WHERE e.user_id = $1 AND e.team_id = t.id AND t.state = 'active' "
        "RETURNING e.id",
        account_id,
    )
    await _release_team_environments(conn, account_id)
    return {"deleted_teams": deleted, "handed_environments": sorted(r["id"] for r in handed)}


async def _release_team_environments(conn: Any, account_id: str) -> None:
    """Free the account's environments of deleted teams from the people who used them.

    The environments of active teams are handed over by now. A binding keeps
    its ``team_id``, on which every read that hands its values out refuses, and
    loses the pinned version with the copies of its values taken since.
    """
    rows = await conn.fetch(
        "SELECT id FROM agent_environments WHERE user_id = $1 AND team_id IS NOT NULL "
        "ORDER BY id FOR UPDATE",
        account_id,
    )
    released = [row["id"] for row in rows]
    if not released:
        return
    # Maintenance finds an archived environment's snapshots by its row, which goes.
    owners = await lock_team_environment_snapshots(conn, released)
    await discard_environment_snapshots(
        conn, owners, released, "The team environment's owner was erased"
    )
    await conn.execute(
        "UPDATE agent_environment_bindings SET environment_version_id = NULL, "
        "setup_fingerprint = NULL, runtime_variables = NULL, "
        "runtime_secret_history = '[]'::jsonb "
        "WHERE user_id <> $1 AND environment_version_id IN ("
        "SELECT id FROM agent_environment_versions WHERE environment_id = ANY($2::text[]))",
        account_id,
        released,
    )
    await conn.execute(
        "UPDATE agent_repository_environment_defaults "
        "SET environment_id = NULL, revision = revision + 1 "
        "WHERE user_id <> $1 AND environment_id = ANY($2::text[])",
        account_id,
        released,
    )


async def require_sandboxes_deleted(conn: Any, account_id: str) -> None:
    """Refuse while a host in the pool still holds one of the account's sandboxes.

    Raises:
        ErasureBlocked: ``erase_blocked``.
    """
    if await conn.fetchval(f"SELECT EXISTS ({UNDELETED_SANDBOXES_SQL})", account_id):
        raise ErasureBlocked(
            "Delete the account's sandboxes first (Admin → Sandboxes); a host still holds them.",
            "agent_sandboxes",
        )


async def require_no_copies(conn: Any, account_id: str) -> None:
    """Refuse while a server that a move left has a copy of the account's files.

    Raises:
        ErasureBlocked: ``host_cleanup_pending``, naming the servers.
    """
    servers = await servers_with_copies(conn, account_id)
    if servers:
        raise ErasureBlocked(
            "Servers that a move left still have copies of the account's files: "
            f"{listed(servers)}. Erase again once the move and these servers have ended. An old "
            "server can be released once it is empty. For any other one: "
            f"{ENDING_A_COPY}",
            "agent_compute_allocations",
            code="host_cleanup_pending",
        )


async def erase_owner_rows(conn: Any, account_id: str) -> dict[str, int]:
    """Delete every row of the account's Agent data; rows deleted per table.

    Raises:
        ErasureBlocked: A row to delete belongs to another owner.
    """
    walk = _Walk(references=await _references(conn), owned=await owner_tables(conn))
    await conn.execute(f"SELECT set_config('{ERASING_SETTING}', $1, true)", account_id)
    # The projects before their conversations, as deleting a project takes them. Not ``FOR UPDATE``:
    # a request that holds a conversation may still check its foreign key to the project.
    await conn.execute(
        "SELECT id FROM agent_projects WHERE user_id = $1 ORDER BY id FOR NO KEY UPDATE",
        account_id,
    )
    # The Forks before their conversations, as their reaper takes them: closing the account leaves
    # one that its host never answered in progress.
    await conn.execute(
        "SELECT id FROM agent_session_forks WHERE user_id = $1 ORDER BY id FOR NO KEY UPDATE",
        account_id,
    )
    # Deleting a turn writes its conversation's activity time, and the walk
    # reaches the turns before the conversations: take the conversations
    # first, in id order, as every writer of a turn does.
    await conn.execute(
        "SELECT id FROM agent_threads WHERE user_id = $1 ORDER BY id FOR UPDATE", account_id
    )
    # Then the memberships and the groups. The walk would lock both in the order of its plans, and
    # some groups before their memberships.
    await conn.execute(
        "SELECT thread_id FROM agent_thread_sandbox_memberships WHERE user_id = $1 "
        "ORDER BY thread_id FOR UPDATE",
        account_id,
    )
    await conn.execute(
        "SELECT id FROM agent_sandboxes WHERE user_id = $1 ORDER BY id FOR UPDATE", account_id
    )
    for table in THREAD_KEYED_TABLES:
        await _delete(
            conn,
            walk,
            table,
            "thread_id IN (SELECT id FROM agent_threads WHERE user_id = $1)",
            [account_id],
            (),
        )
    # Deleting rows fires triggers that record the change for the owner (the
    # notification feed), which writes new owner rows. The walk repeats until
    # a pass finds nothing left: the erasure is its own write fence.
    for _ in range(_PASSES):
        for table in sorted(walk.owned):
            await _delete(conn, walk, table, "user_id = $1", [account_id], ())
        if not await _remaining(conn, walk.owned, account_id):
            break
    else:
        raise ErasureBlocked("The account's data kept changing while it was being erased.")
    await conn.execute(f"SELECT set_config('{ERASING_SETTING}', '', true)")
    # The admin audit trail is kept whole, names included: who approved,
    # promoted or suspended an account is still answerable after it is gone.
    return walk.deleted


async def _remaining(conn: Any, tables: set[str], account_id: str) -> bool:
    for table in sorted(tables):
        if await conn.fetchval(
            f"SELECT EXISTS (SELECT 1 FROM {_quote(table)} WHERE user_id = $1)", account_id
        ):
            return True
    return False


#: The archive object keys of the account's deleted sandboxes.
RETAINED_ARCHIVES_SQL = (
    "SELECT deletion_archive_key FROM agent_sandboxes "
    "WHERE user_id = $1 AND deletion_archive_key IS NOT NULL ORDER BY id"
)


async def retained_archives(conn: Any, account_id: str) -> list[str]:
    """The archive object keys of the account's deleted sandboxes, which stay in the bucket."""
    rows = await conn.fetch(RETAINED_ARCHIVES_SQL, account_id)
    return [row["deletion_archive_key"] for row in rows]


#: The installation snapshot objects of the account that no host has deleted.
RETAINED_SNAPSHOTS_SQL = (
    "SELECT object_key FROM agent_environment_snapshots "
    "WHERE user_id = $1 AND object_key IS NOT NULL AND state <> 'deleted' ORDER BY id"
)


async def retained_snapshots(conn: Any, account_id: str) -> list[str]:
    """The object keys of the account's environment snapshots, which stay in the bucket.

    A host learns what to delete only from their rows, and erasure does not
    wait for one that may be offline or lack the permission to delete.
    """
    rows = await conn.fetch(RETAINED_SNAPSHOTS_SQL, account_id)
    return [row["object_key"] for row in rows]
