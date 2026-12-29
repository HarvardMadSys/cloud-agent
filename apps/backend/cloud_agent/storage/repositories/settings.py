"""Postgres persistence for deployment-wide administrator settings."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

from cloud_agent import settings
from cloud_agent.ports.settings import SettingsRepository
from cloud_agent.storage._sql.admin_audit import insert_audit_row

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg


def _snapshot(row: Any) -> tuple[int, dict[str, Any]]:
    if row is None:
        return -1, {}
    values = row["values"]
    if isinstance(values, str):
        values = json.loads(values)
    return int(row["revision"]), dict(values)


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
        return _snapshot(row)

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
        return _snapshot(row)

    @override
    async def update_settings(
        self,
        changes: Mapping[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                'SELECT revision, "values" FROM agent_settings WHERE id = TRUE FOR UPDATE'
            )
            if row is None:
                raise RuntimeError("Agent settings have not been initialized.")
            revision, previous = _snapshot(row)
            if expected_revision is not None and revision != expected_revision:
                raise settings.SettingsRevisionConflict()
            values = {**previous, **changes}
            settings.validate_settings_update(previous, values)
            values = settings.with_stored_secrets(previous, values)
            changed = settings.recorded_changes(previous, values)
            if not changed:
                return revision, previous
            updated = await conn.fetchrow(
                """
                UPDATE agent_settings
                SET revision = revision + 1, "values" = $1::jsonb, updated_at = NOW()
                WHERE id = TRUE
                RETURNING revision, "values"
                """,
                json.dumps(values),
            )
            revision, values = _snapshot(updated)
            await insert_audit_row(
                conn,
                action="agent.settings.update",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={"revision": revision, "changes": changed},
            )
        return revision, values
