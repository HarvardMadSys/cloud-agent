"""Host-wide settings and the sandbox archive settings."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.sandbox_archive.sandbox_archive_credentials import (
    archive_settings_payload,
    seal_archive_storage,
    stored_archive_policy,
)
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.hosts import CONTINUABLE_GROUP_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import archive_settings, lock_runner_policy
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase, _changed_settings
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

#: The ``error.type`` of a refused bucket change.
ARCHIVE_BUCKET_LOCKED = "archive_bucket_locked"

#: What the current bucket holds that is read back or deleted through it.
#: Checkpoints: those of every group whose deletion has not completed. A
#: ``pending`` or ``archived`` deletion that fails returns the group to
#: service, as a ``failed`` one already has, and it is restored from its
#: checkpoint like any other. Of a lost group only its restore point counts,
#: from which an administrator can have it restored again while one of its chats
#: can go on; deleting the group retires it. Environment snapshots: those being
#: built, offered (``superseded`` ones during their grace period) or being
#: deleted, whose delete is signed for the bucket the policy names then.
_STORED_IN_BUCKET_SQL = f"""
SELECT
    (SELECT count(*) FROM agent_sandbox_checkpoints c
     JOIN agent_sandboxes g ON g.id = c.sandbox_id
     WHERE g.deletion_state <> {DeletionState.DELETED.sql}
       AND (g.state <> {GroupState.LOST.sql}
            OR (g.container_id IS NULL AND c.id = g.restore_checkpoint_id
                AND c.state IN ('reported', 'verified') AND {CONTINUABLE_GROUP_SQL}))
    ) AS checkpoints,
    (SELECT count(*) FROM agent_environment_snapshots
     WHERE state IN ('building', 'ready', 'superseded', 'deleting')) AS snapshots
"""


#: The archive settings as an administrator sees them, which the audit record compares.
_ARCHIVE_FIELDS = (
    "enabled",
    "s3_uri",
    "region",
    "kms_key_arn",
    "expected_bucket_owner",
    "max_archive_bytes",
    "multipart_threshold_bytes",
    "multipart_part_bytes",
    "checkpoints_enabled",
    "aws_access_key_id",
    "aws_secret_access_key",
)


def _counted(count: int, one: str, many: str) -> str:
    return f"1 {one}" if count == 1 else f"{count} {many}"


async def _refuse_bucket_change(conn: Any, *, current: SandboxArchivePolicy) -> None:
    """Refuse a bucket change that would strand what is read back from the bucket.

    The bucket is set once (#1014). Checkpoint and snapshot rows record a key
    and an object version but no bucket, and restores and snapshot loads read
    the bucket in force now, so once one of them exists the bucket stays; a
    new deployment still chooses its own, and a mistyped one can be corrected
    until the first lands. Moving a deployment to another bucket is not
    supported. Hosts play no part: each is sent the policy as it is saved.

    The caller holds the runner policy lock exclusively, and every checkpoint
    receipt is recorded under the shared lock (``lock_compute_entry``), so the
    count sees every receipt recorded before the change, and none is recorded
    until it commits. A snapshot build does not take that lock, but the
    control plane signs each archive request only for the bucket the policy
    names when it signs, so an upload signed after the change goes to the new
    bucket or is refused. An object uploaded with a request signed before the
    change and reported after it is not seen here; see the operations guide.

    Raises:
        Refused: ``conflict`` of type :data:`ARCHIVE_BUCKET_LOCKED`.
    """
    stored = await conn.fetchrow(_STORED_IN_BUCKET_SQL)
    counts = (
        (
            int(stored["checkpoints"]),
            "checkpoint of a sandbox that may still be restored",
            "checkpoints of sandboxes that may still be restored",
        ),
        (int(stored["snapshots"]), "environment snapshot", "environment snapshots"),
    )
    total = sum(count for count, _, _ in counts)
    if total:
        held = " and ".join(_counted(*named) for named in counts if named[0])
        raise Refused(
            "conflict",
            ARCHIVE_BUCKET_LOCKED,
            f"The archive bucket cannot be changed: {held} "
            f"{'is' if total == 1 else 'are'} stored in {current.s3_uri} "
            "and can be read back or deleted only in that bucket. "
            "Moving a deployment to another bucket is not supported.",
        )


class SettingsMixin(HostPoolBase, HostPoolRepository):
    """Read and change host-wide and archive settings."""

    @override
    async def host_settings(self) -> tuple[int, dict[str, Any]]:
        async with self._pool.acquire() as conn:
            policy = await conn.fetchrow(
                "SELECT host_settings, host_settings_revision FROM agent_runner_policy WHERE id"
            )
        if policy is None:
            return 0, {}
        return policy["host_settings_revision"], dict(load_json(policy["host_settings"]) or {})

    @override
    async def set_host_settings(
        self, *, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            stored = await conn.fetchval(
                "SELECT host_settings FROM agent_runner_policy WHERE id FOR UPDATE"
            )
            previous = dict(load_json(stored) or {})
            values = _changed_settings(previous, changes)
            changed = audited_changes(previous, values)
            if not changed:
                return
            # Upsert for the same reason the pin and the version selection are
            # one: against a database whose singleton row is missing, a bare
            # UPDATE touches nothing and still reports success.
            revision = await conn.fetchval(
                """
                INSERT INTO agent_runner_policy
                    (id, host_settings, host_settings_import_excluded, host_settings_revision)
                VALUES (TRUE, $1::jsonb, $2::text[], 1)
                ON CONFLICT (id) DO UPDATE
                SET host_settings = EXCLUDED.host_settings,
                    host_settings_revision = agent_runner_policy.host_settings_revision + 1,
                    host_settings_import_excluded = ARRAY(
                        SELECT DISTINCT key FROM unnest(
                            agent_runner_policy.host_settings_import_excluded ||
                            EXCLUDED.host_settings_import_excluded
                        ) AS touched(key)
                    ),
                    updated_at = NOW()
                RETURNING host_settings_revision
                """,
                json.dumps(values),
                list(changed),
            )
            await insert_audit_row(
                conn,
                action="agent.host_settings.set",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={"revision": revision, "changes": changed},
            )

    @override
    async def sandbox_archive_settings(self) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT sandbox_archive_settings, sandbox_archive_revision,
                       sandbox_archive_updated_at
                FROM agent_runner_policy WHERE id
                """
            )
        return archive_settings(row)

    @override
    async def sandbox_archive_policy(self) -> SandboxArchivePolicy:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT sandbox_archive_settings, sandbox_archive_revision
                FROM agent_runner_policy WHERE id
                """
            )
        return stored_archive_policy(row)

    @override
    async def set_sandbox_archive_settings(
        self,
        *,
        expected_revision: int,
        settings: Mapping[str, Any],
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            await conn.execute(
                "INSERT INTO agent_runner_policy (id) VALUES (TRUE) ON CONFLICT (id) DO NOTHING"
            )
            current = await conn.fetchrow(
                """
                SELECT sandbox_archive_settings, sandbox_archive_revision,
                       sandbox_archive_updated_at
                FROM agent_runner_policy WHERE id FOR UPDATE
                """
            )
            assert current is not None
            current_policy = stored_archive_policy(current)
            requested = SandboxArchivePolicy.from_mapping(
                {**dict(settings), "revision": current_policy.revision}
            )
            current_response = archive_settings_payload(
                current_policy, current["sandbox_archive_updated_at"]
            )
            if expected_revision > current_policy.revision:
                return None
            if requested.as_storage_dict() == current_policy.as_storage_dict():
                # Covers both an ordinary no-op and a retry after a successful
                # response was lost. Neither invents a new rollout revision.
                return current_response
            if current_policy.revision != expected_revision:
                return None
            if requested.bucket != current_policy.bucket:
                await _refuse_bucket_change(conn, current=current_policy)
            policy = SandboxArchivePolicy.from_mapping(
                {**dict(settings), "revision": current_policy.revision + 1}
            )
            updated_at = await conn.fetchval(
                """
                UPDATE agent_runner_policy
                SET sandbox_archive_settings = $1::jsonb,
                    sandbox_archive_revision = $2,
                    sandbox_archive_updated_at = NOW(),
                    updated_at = NOW()
                WHERE id
                RETURNING sandbox_archive_updated_at
                """,
                json.dumps(seal_archive_storage(policy.as_storage_dict())),
                policy.revision,
            )
            await insert_audit_row(
                conn,
                action="agent.sandbox_archive_settings.set",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={
                    "revision": policy.revision,
                    "changes": audited_changes(
                        {field: getattr(current_policy, field) for field in _ARCHIVE_FIELDS},
                        {field: getattr(policy, field) for field in _ARCHIVE_FIELDS},
                        secrets={"aws_secret_access_key"},
                    ),
                },
            )
        return archive_settings_payload(policy, updated_at)
