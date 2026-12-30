"""An administrator's return of a lost sandbox to the checkpoint it can be restored from."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.sandbox_group import DeletionState, GroupState, LostRestorePoint, sql_list
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.hosts import CONTINUABLE_GROUP_SQL
from cloud_agent.storage._sql.sandbox_transitions import RETURN_LOST_GROUP_TO_CHECKPOINT_SQL
from cloud_agent.storage.repositories.sandbox._common import SandboxRepositoryBase
from cloud_agent.storage.repositories.sandbox.admin_deletion import _lock_threads_and_members
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key
from cloud_agent_shared.sandbox_restore import PULLABLE_IMAGE_PATTERN

if TYPE_CHECKING:
    from datetime import datetime
    from typing import Any

#: Lost group ``$1`` with its restore point, where the receipt is one a claim hands to a host.
#: A group that records a container is not lost through its checkpoint: its host may report it.
_LOST_RESTORE_POINT_SQL = f"""
    SELECT c.id, c.object_key, c.object_version_id, c.size_bytes, c.generation
    FROM agent_sandboxes g
    JOIN agent_sandbox_checkpoints c ON c.id = g.restore_checkpoint_id AND c.sandbox_id = g.id
    WHERE g.id = $1 AND g.state = {GroupState.LOST.sql} AND g.container_id IS NULL
      AND g.deletion_state IN {sql_list(DeletionState.NONE, DeletionState.FAILED)}
      AND c.state IN ('reported', 'verified') AND c.object_version_id IS NOT NULL
      AND c.base_image ~ '{PULLABLE_IMAGE_PATTERN}'
"""


async def _restore_point(conn: Any, sandbox_id: str) -> LostRestorePoint | None:
    row = await conn.fetchrow(_LOST_RESTORE_POINT_SQL, sandbox_id)
    # The control plane signs a restore only for the group's own checkpoint key.
    if row is None or row["object_key"] != checkpoint_object_key(
        sandbox_id=sandbox_id, generation=row["generation"], checkpoint_id=row["id"]
    ):
        return None
    return LostRestorePoint(
        checkpoint_id=row["id"],
        object_key=row["object_key"],
        version_id=row["object_version_id"],
        size_bytes=row["size_bytes"],
    )


class LostRestoreMixin(SandboxRepositoryBase):
    """Have a lost sandbox restored again for an administrator."""

    async def lost_restore_point(self, *, sandbox_id: str) -> LostRestorePoint | None:
        """The checkpoint of a lost sandbox that a host could restore it from, if it has one."""
        async with self._pool.acquire() as conn:
            return await _restore_point(conn, sandbox_id)

    async def return_lost_to_checkpoint(
        self,
        *,
        sandbox_id: str,
        checkpoint_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
    ) -> str:
        """Have a lost sandbox wait in ``checkpoint_id`` again, and audit it.

        The next message to one of its chats restores it, as after its host was
        removed. Refused for any sandbox that is not lost, is being or has been
        deleted, changed since it was reviewed, or has no chat left to resume.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            # The rows a deletion of the group locks, in its order: in another, the two could
            # wait for each other. The chats' rows also keep a chat counted below from being
            # deleted before this commits, which would leave a group that nothing restores.
            await _lock_threads_and_members(conn, sandbox_id)
            group = await conn.fetchrow(
                "SELECT id, user_id, host, generation, container_id, last_activity_at, "
                "state, deletion_state FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
                sandbox_id,
            )
            if group is None:
                return "not_found"
            if group["deletion_state"] not in (DeletionState.NONE, DeletionState.FAILED):
                return "deletion"
            if group["state"] != GroupState.LOST:
                return "not_lost"
            if (
                group["generation"] != generation
                or group["container_id"] != container_id
                or group["last_activity_at"] != last_activity_at
            ):
                return "stale"
            point = await _restore_point(conn, sandbox_id)
            if point is None:
                return "no_checkpoint"
            if point.checkpoint_id != checkpoint_id:
                return "stale"
            if not await conn.fetchval(
                f"SELECT {CONTINUABLE_GROUP_SQL} FROM agent_sandboxes g WHERE g.id = $1", sandbox_id
            ):
                return "no_session"
            await conn.execute(RETURN_LOST_GROUP_TO_CHECKPOINT_SQL, sandbox_id)
            details = {"checkpoint_id": checkpoint_id}
            await self._record_history_event(
                conn,
                group=group,
                event_type="admin_restore_allowed",
                source="admin",
                actor_id=actor_id,
                from_state=GroupState.LOST,
                to_state=GroupState.COLD,
                details=details,
            )
            await insert_audit_row(
                conn,
                action="agent.sandbox.restore_checkpoint",
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=group["user_id"],
                details={
                    "sandbox_id": sandbox_id,
                    "host": group["host"],
                    "generation": generation,
                    **details,
                },
            )
        return "accepted"
