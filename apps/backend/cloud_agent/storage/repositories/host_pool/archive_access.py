"""What a host holds now, for the archive requests it asks the control plane to sign.

Every answer is computed from the live rows when a request arrives, never
cached, so a host that loses a group, a restore, a snapshot build or a
deletion lease loses the matching archive access with it. The host itself was
authenticated by its ``aht.`` credential against its live row just before.
"""

from __future__ import annotations

from typing import override

from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.storage._sql.environment_runs import env_run_holds_slot
from cloud_agent.storage.repositories.environment_snapshots import DELETION_LEASE_S
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase
from cloud_agent_shared.environment_snapshots import owner_hash
from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_PREFIX

#: A live attempt of ``host`` ($1), binding the attempt as ``a``: running, and
#: its lease not yet run out where the statement reads the clock.
_LIVE_ATTEMPT_ON_HOST = (
    "a.host_id = $1 AND a.status = 'running' AND a.lease_expires_at > clock_timestamp()"
)

_HOLDS_SANDBOX_SQL = f"""
SELECT EXISTS (
    SELECT 1 FROM agent_sandboxes g
    WHERE g.host = $1 AND g.generation = $3
      AND encode(sha256(convert_to(g.id, 'UTF8')), 'hex') = $2
      AND g.deletion_state <> {DeletionState.DELETED.sql}
)
"""

# The recorded key must also be the one the group's own checkpoint is written
# to (``checkpoint_object_key``), so a receipt recorded with any other key,
# such as another sandbox's checkpoint, is never read for this restore.
_RESTORING_CHECKPOINT_SQL = f"""
SELECT EXISTS (
    SELECT 1 FROM agent_sandboxes g
    JOIN agent_sandbox_checkpoints c ON c.id = g.restore_checkpoint_id AND c.sandbox_id = g.id
    JOIN agent_attempts a ON a.id = g.restore_attempt_id
    WHERE g.host = $1 AND g.state = {GroupState.RESTORING.sql}
      AND c.object_key = $2 AND c.object_version_id = $3
      AND c.object_key = '{SANDBOX_ARCHIVE_PREFIX}/v2/'
          || encode(sha256(convert_to(g.id, 'UTF8')), 'hex')
          || '/g' || c.generation || '/' || c.id || '.oci.tar'
      AND {_LIVE_ATTEMPT_ON_HOST}
)
"""

# The jobs a snapshot serves, as ``snapshot_for_claim`` hands one out and
# ``record_use`` hears back: the owner's own, or any member's job on the team
# environment the snapshot was built for.
_USABLE_SNAPSHOT_SQL = f"""
SELECT EXISTS (
    SELECT 1 FROM agent_environment_snapshots s
    WHERE s.id = $2 AND s.object_key = $3 AND s.object_version_id = $4
      AND s.state IN ('ready', 'superseded')
      AND EXISTS (
          SELECT 1 FROM agent_attempts a
          JOIN agent_jobs j ON j.id = a.job_id AND j.current_attempt_id = a.id
          JOIN agent_threads t ON t.id = j.thread_id
          WHERE {_LIVE_ATTEMPT_ON_HOST} AND j.state = 'running'
            AND (
                t.user_id = s.user_id
                OR s.environment_id = (
                    SELECT v.environment_id FROM agent_environment_bindings b
                    JOIN agent_environment_versions v ON v.id = b.environment_version_id
                    WHERE b.id = t.environment_binding_id AND b.team_id IS NOT NULL
                )
            )
      )
)
"""

# The build of a snapshot, by the host running it, as ``record_capture``
# accepts its receipt: a prebuild run still running, not cancelled, and
# holding its slot there (its lease current, not past the longest a run may
# last).
_BUILDING_SNAPSHOT_SQL = f"""
SELECT s.user_id FROM agent_environment_snapshots s
JOIN agent_environment_runs r ON r.id = s.run_id
WHERE s.id = $1 AND s.state = 'building' AND s.host = $2
  AND r.host = $2 AND r.purpose = 'prebuild' AND r.state = 'running'
  AND NOT r.cancel_requested AND {env_run_holds_slot("r")}
"""

_DELETING_SNAPSHOT_SQL = """
SELECT EXISTS (
    SELECT 1 FROM agent_environment_snapshots
    WHERE id = $2 AND object_key = $3 AND object_version_id IS NOT DISTINCT FROM $4
      AND state = 'deleting' AND deletion_host = $1
      AND updated_at > NOW() - make_interval(secs => $5)
)
"""

_NAMESPACE_SQL = "SELECT archive_namespace FROM agent_runner_hosts WHERE host = $1"


class ArchiveAccessMixin(HostPoolBase, HostPoolRepository):
    """Answer the archive entitlement questions for one authenticated host."""

    @override
    async def pin_archive_namespace(self, *, host: str, namespace_sha256: str) -> bool:
        async with self._pool.acquire() as conn:
            pinned = await conn.fetchval(_NAMESPACE_SQL, host)
            if pinned is None:
                pinned = await conn.fetchval(
                    """
                    UPDATE agent_runner_hosts SET archive_namespace = $2
                    WHERE host = $1 AND archive_namespace IS NULL
                    RETURNING archive_namespace
                    """,
                    host,
                    namespace_sha256,
                )
            if pinned is None:
                pinned = await conn.fetchval(_NAMESPACE_SQL, host)
        return pinned == namespace_sha256

    @override
    async def holds_sandbox(self, *, host: str, sandbox_sha256: str, generation: int) -> bool:
        async with self._pool.acquire() as conn:
            held = await conn.fetchval(_HOLDS_SANDBOX_SQL, host, sandbox_sha256, generation)
        return bool(held)

    @override
    async def restoring_checkpoint(self, *, host: str, key: str, version_id: str | None) -> bool:
        async with self._pool.acquire() as conn:
            restoring = await conn.fetchval(_RESTORING_CHECKPOINT_SQL, host, key, version_id)
        return bool(restoring)

    @override
    async def building_snapshot(self, *, host: str, owner_sha256: str, snapshot_id: str) -> bool:
        async with self._pool.acquire() as conn:
            user_id = await conn.fetchval(_BUILDING_SNAPSHOT_SQL, snapshot_id, host)
        return isinstance(user_id, str) and owner_hash(user_id) == owner_sha256

    @override
    async def usable_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        async with self._pool.acquire() as conn:
            usable = await conn.fetchval(_USABLE_SNAPSHOT_SQL, host, snapshot_id, key, version_id)
        return bool(usable)

    @override
    async def deleting_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        async with self._pool.acquire() as conn:
            deleting = await conn.fetchval(
                _DELETING_SNAPSHOT_SQL, host, snapshot_id, key, version_id, DELETION_LEASE_S
            )
        return bool(deleting)
