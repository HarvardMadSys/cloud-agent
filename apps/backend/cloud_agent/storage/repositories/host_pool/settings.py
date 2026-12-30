"""Host-wide settings and the sandbox archive settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.domain.errors import Refused
from cloud_agent.sandbox_archive.archive_values import ARCHIVE_SETTINGS
from cloud_agent.sandbox_archive.sandbox_archive_credentials import (
    seal_archive_storage,
    stored_archive_policy,
)
from cloud_agent.storage._sql.archive_document import ArchiveDocument
from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.documents import ServersDocument
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import archive_settings
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

#: The ``error.type`` of a refused bucket change.
ARCHIVE_BUCKET_LOCKED = "archive_bucket_locked"


_POLICY_SQL = """
SELECT sandbox_archive_settings, sandbox_archive_revision, sandbox_archive_updated_at
FROM agent_runner_policy WHERE id
"""


class SettingsMixin(HostPoolBase):
    """Read and change host-wide and archive settings."""

    async def host_settings(self) -> tuple[int, dict[str, Any]]:
        """The runtime settings set for every server, as stored, and their revision.

        The revision counts every change of a value here or of the server for
        new sandboxes, whoever makes it. The record of each change holds it. A
        change whose record could not be written stands and is counted too, so
        its number is then missing among the records.
        A server's own values win over these, and a setting set nowhere falls
        back to the built-in default. Read through
        ``cloud_agent_shared.host_settings.admin_values``, which drops anything
        a release can no longer apply.
        """
        async with self._pool.acquire() as conn:
            policy = await conn.fetchrow(
                "SELECT host_settings, host_settings_revision FROM agent_runner_policy WHERE id"
            )
        if policy is None:
            return 0, {}
        return policy["host_settings_revision"], dict(load_json(policy["host_settings"]) or {})

    async def set_host_settings(
        self, *, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> None:
        """Set or clear runtime settings for every server.

        ``changes`` names only the settings to change, and ``None`` clears one.
        Every host applies the result from its next heartbeat answer, except
        where a value set for that server wins. The policy row is locked for
        the read-modify-write, the same first lock every other policy writer
        takes, so this serializes with them and with a concurrent change to
        another setting. A change is recorded in the same transaction, with the
        values it replaced.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await save_documents(
                conn,
                [ServersDocument(Edit("servers", changes))],
                actor_id=actor_id,
                admin_ip=admin_ip,
            )

    async def sandbox_archive_settings(self) -> dict[str, Any]:
        """Return the normalized deployment-wide archive policy and its timestamp."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT sandbox_archive_settings, sandbox_archive_revision,
                       sandbox_archive_updated_at
                FROM agent_runner_policy WHERE id
                """
            )
        return archive_settings(row)

    async def sandbox_archive_policy(self) -> SandboxArchivePolicy:
        """The stored archive policy, its access key opened.

        Raises:
            SandboxArchivePolicyError: The stored policy does not parse, or its
                key does not open.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT sandbox_archive_settings, sandbox_archive_revision
                FROM agent_runner_policy WHERE id
                """
            )
        return stored_archive_policy(row)

    async def set_sandbox_archive_settings(
        self,
        *,
        expected_revision: int,
        settings: Mapping[str, Any],
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any] | None:
        """Atomically replace the archive policy, or return ``None`` on a stale revision.

        A change is recorded in the same transaction, without the access key's
        secret.

        The bucket is set once. A change raises ``Refused`` (``conflict``,
        ``archive_bucket_locked``) while the bucket holds a checkpoint of a
        group that is not lost and whose deletion has not completed, or an
        environment snapshot that is being built, offered or being deleted.
        """
        requested = SandboxArchivePolicy.from_mapping(settings)
        changes = {key: getattr(requested, key) for key in ARCHIVE_SETTINGS}
        changes.update(seal_archive_storage(changes))
        if not requested.aws_secret_access_key:
            changes["aws_secret_access_key"] = None
        if not requested.enabled:
            # The policy calls checkpoints off while archives are; nobody chose that.
            del changes["checkpoints_enabled"]
        document = ArchiveDocument(
            Edit("sandbox-archive", changes, reviewed_revision=expected_revision)
        )
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                # A form that was filled from a policy nobody can read must not replace it.
                stored_archive_policy(await conn.fetchrow(_POLICY_SQL))
                await save_documents(conn, [document], actor_id=actor_id, admin_ip=admin_ip)
                row = await conn.fetchrow(_POLICY_SQL)
        except ConfigurationChanged:
            return None
        except SettingsRefused as exc:
            for refusal in exc.refusals:
                if refusal.reason == "bucket_in_use":
                    raise Refused("conflict", ARCHIVE_BUCKET_LOCKED, refusal.message) from None
            raise SandboxArchivePolicyError(str(exc)) from None
        return archive_settings(row)
