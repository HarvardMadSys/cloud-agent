"""Postgres persistence for deployment-wide administrator settings."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.ports.settings import SettingsRepository
from cloud_agent.setting_definition import InvalidSetting, SettingsRevisionConflict
from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.documents import ApplicationDocument, settings_snapshot

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg


class PostgresSettingsRepository(SettingsRepository):
    """The singleton settings document, with row locking for partial updates."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the control plane's existing connection pool."""
        self._pool = pool

    @override
    async def read_settings(self, *, after_revision: int = -1) -> tuple[int, dict[str, Any]]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                'SELECT revision, "values" FROM agent_settings WHERE id = TRUE AND revision > $1',
                after_revision,
            )
        return settings_snapshot(row)

    @override
    async def seed_settings(self, values: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        async with self._pool.acquire() as conn, conn.transaction():
            imported = dict(values)
            await conn.execute(
                """
                INSERT INTO agent_settings (id, revision, "values")
                VALUES (TRUE, 1, $1::jsonb)
                ON CONFLICT (id) DO UPDATE
                SET "values" = EXCLUDED."values" || agent_settings."values",
                    revision = agent_settings.revision + 1, updated_at = NOW()
                WHERE agent_settings."values" IS DISTINCT FROM
                    (EXCLUDED."values" || agent_settings."values")
                """,
                json.dumps(imported),
            )
            row = await conn.fetchrow(
                'SELECT revision, "values" FROM agent_settings WHERE id = TRUE'
            )
        return settings_snapshot(row)

    @override
    async def update_settings(
        self,
        changes: Mapping[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        document = ApplicationDocument(
            Edit("application", changes, reviewed_revision=expected_revision)
        )
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                [saved] = await save_documents(
                    conn, [document], actor_id=actor_id, admin_ip=admin_ip
                )
        except ConfigurationChanged:
            raise SettingsRevisionConflict from None
        except SettingsRefused as exc:
            first = exc.refusals[0]
            raise InvalidSetting(first.key, first.message) from None
        return saved.revision, dict(saved.values)
