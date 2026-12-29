"""Host-wide settings and the sandbox archive settings."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.domain.errors import Refused
from cloud_agent.ports.host_pool import HostPoolRepository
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
            await save_documents(
                conn,
                [ServersDocument(Edit("servers", changes))],
                actor_id=actor_id,
                admin_ip=admin_ip,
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
