"""Postgres persistence for deployment-wide administrator settings."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.setting_definition import InvalidSetting, SettingsRevisionConflict
from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.documents import ApplicationDocument, settings_snapshot

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg


class PostgresSettingsRepository:
    """Read, initialize and atomically patch the one settings document, locking its row."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the control plane's existing connection pool."""
        self._pool = pool

    async def read_settings(self, *, after_revision: int = -1) -> tuple[int, dict[str, Any]]:
        """Read a newer snapshot, or ``(-1, {})`` when none is available."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                'SELECT revision, "values" FROM agent_settings WHERE id = TRUE AND revision > $1',
                after_revision,
            )
        return settings_snapshot(row)

    async def seed_settings(self, values: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """Create the settings once; a racing listener's values never replace saved ones."""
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

    async def update_settings(
        self,
        changes: Mapping[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Merge encoded changes and record them, in one transaction; the revision and values.

        The record says who changed what (``agent.settings.update``). An update
        that changes nothing keeps the revision and records nothing, and a
        first save of a default records nothing either.

        ``None`` returns a setting to its default and removes the stored value.

        With ``expected_revision``, raise ``SettingsRevisionConflict`` where
        somebody else changed one of these settings since that revision, as
        ``Storage.configuration`` tells it. The check holds the row lock, so
        of two updates of one setting reviewed against one revision only the
        first applies.

        Raises ``InvalidSetting`` for a value the others refuse.
        """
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
