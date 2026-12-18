"""What a host holds now, for the archive requests it asks the control plane to sign.

Every answer is computed from the live rows when a request arrives, never
cached, so a host that loses a group, a restore, a snapshot build or a
deletion lease loses the matching archive access with it. The host itself was
authenticated by its ``aht.`` credential against its live row just before.
"""

from __future__ import annotations

from cloud_agent.domain.sandbox_group import DeletionState, GroupState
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


class ArchiveAccessMixin(HostPoolBase):
    """Answer the archive entitlement questions for one authenticated host."""

    async def pin_archive_namespace(self, *, host: str, namespace_sha256: str) -> bool:
        """Whether ``namespace_sha256`` is ``host``'s lifecycle namespace, recording a first one.

        The namespace is the SHA-256 digest of the host deployment's Compose
        project name, which is not secret and which hosts may share. The first
        lifecycle request granted after enrollment records the one it names,
        and every later request must name the same, so the host's credential
        is held to that one namespace. It is asked only once a request has
        passed every other check, so a refused request records nothing. What
        keeps a host out of another host's lifecycle archives is
        :meth:`holds_sandbox`. Of two first requests that race, the second
        waits on the row lock, writes nothing, and is answered from what the
        first recorded.
        """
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

    async def holds_sandbox(self, *, host: str, sandbox_sha256: str, generation: int) -> bool:
        """Whether ``host`` holds the sandbox at ``generation``.

        A group's host and generation change together when another host
        claims it to restore, so the host that held an earlier generation has
        no group to write for. The group's own index on ``host`` keeps the
        digest comparison to that host's rows.
        """
        async with self._pool.acquire() as conn:
            held = await conn.fetchval(_HOLDS_SANDBOX_SQL, host, sandbox_sha256, generation)
        return bool(held)

    async def restoring_checkpoint(self, *, host: str, key: str, version_id: str | None) -> bool:
        """Whether ``host`` restores a group from exactly this checkpoint object, now.

        No version matches nothing: a read is signed only for a recorded version.
        """
        async with self._pool.acquire() as conn:
            restoring = await conn.fetchval(_RESTORING_CHECKPOINT_SQL, host, key, version_id)
        return bool(restoring)

    async def building_snapshot(self, *, host: str, owner_sha256: str, snapshot_id: str) -> bool:
        """Whether ``host`` builds this snapshot for its own owner, under the run's live lease.

        Writes are signed only while the build could still make the snapshot
        ready. Once its run is cancelled, ends, loses its lease or outlasts
        the longest a run may last, none are, even while the snapshot still
        reads ``building``. An upload the host leaves behind is reaped by the
        bucket's ``AbortIncompleteMultipartUpload`` rule, as for a host that
        vanishes mid-upload.
        """
        async with self._pool.acquire() as conn:
            user_id = await conn.fetchval(_BUILDING_SNAPSHOT_SQL, snapshot_id, host)
        return isinstance(user_id, str) and owner_hash(user_id) == owner_sha256

    async def usable_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        """Whether a live attempt on ``host`` runs a job that may start from this snapshot.

        No version matches nothing, as for :meth:`restoring_checkpoint`.
        """
        async with self._pool.acquire() as conn:
            usable = await conn.fetchval(_USABLE_SNAPSHOT_SQL, host, snapshot_id, key, version_id)
        return bool(usable)

    async def deleting_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        """Whether this snapshot's deletion was handed to ``host`` and its lease still runs."""
        async with self._pool.acquire() as conn:
            deleting = await conn.fetchval(
                _DELETING_SNAPSHOT_SQL, host, snapshot_id, key, version_id, DELETION_LEASE_S
            )
        return bool(deleting)
