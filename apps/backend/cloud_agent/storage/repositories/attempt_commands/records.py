"""What a host that writes a turn's records sends of it, and what the control plane adds."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.notices import WORKSPACE_PREPARING, WORKSPACE_READY
from cloud_agent.ports.change_wakes import OwnerChange
from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.turn_log import add_notice, store_upload
from cloud_agent.storage.deadlocks import retry_deadlock_victim
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase

if TYPE_CHECKING:
    from cloud_agent.domain.record_uploads import RecordUpload


class RecordsMixin(AttemptCommandsBase):
    """Write the log of a running attempt."""

    async def store_upload(
        self, *, attempt_id: int, lease_generation: int, upload: RecordUpload
    ) -> bool | None:
        """Store the records a host sent of its turn, and act on what else it says, once.

        Returns whether the turn's owner asked it to stop, or ``None`` when the caller lost the
        lease, or claimed the turn as one that it tells of in events. The stop is the job's flag as
        this transaction read it: a runner sends an upload every few hundred milliseconds while a
        turn's output flows, so the answer brings an owner's Stop well before the next heartbeat
        does. An upload whose number was stored already changes nothing and answers the same.
        """

        async def store() -> bool | None:
            async with self._pool.acquire() as conn, conn.transaction():
                stored = await store_upload(
                    conn, attempt_id=attempt_id, lease_generation=lease_generation, upload=upload
                )
            if stored is None:
                return None
            # Told after the commit, so the upload never holds Postgres's notify lock.
            changes = []
            if upload.tells_costs:
                changes.append(OwnerChange(stored.user_id, "usage", stored.job_id))
            if stored.answered:
                changes.append(OwnerChange(stored.user_id, "thread", stored.thread_id))
            await self._wakes.committed(job_events=(stored.job_id,), owner_changes=changes)
            return stored.cancel_requested

        return await retry_deadlock_victim("store_upload", store)

    async def set_workspace_ready(
        self, *, attempt_id: int, lease_generation: int, ready: bool
    ) -> bool:
        """Say whether the turn's workspace may be written to beside the agent, and log it.

        False when the caller lost the lease.
        """

        async def set_ready() -> bool:
            async with self._pool.acquire() as conn, conn.transaction():
                job_id = await lock_live_attempt(conn, attempt_id, lease_generation)
                if job_id is None:
                    return False
                await conn.execute(
                    "UPDATE agent_attempts SET terminal_ready = $2 WHERE id = $1", attempt_id, ready
                )
                notice = WORKSPACE_READY if ready else WORKSPACE_PREPARING
                await add_notice(conn, job_id=job_id, attempt_id=attempt_id, notice=notice)
            await self._wakes.committed(job_events=(job_id,))
            return True

        # Its runner takes a refusal as a lost turn, and marks the chat's retained context lost.
        return await retry_deadlock_victim("set_workspace_ready", set_ready)
