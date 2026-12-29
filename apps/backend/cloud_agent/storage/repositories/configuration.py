"""Postgres persistence for one save of several documents of the configuration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.documents import DOCUMENTS

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg

    from cloud_agent.domain.configuration import Edit, SavedDocument, SettingRefusal


class PostgresConfigurationRepository:
    """The documents of the configuration, each in the row it always had."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def save(
        self,
        edits: Sequence[Edit],
        *,
        refused: Sequence[SettingRefusal] = (),
        actor_id: str,
        admin_ip: str,
        note: str | None = None,
    ) -> list[SavedDocument]:
        """Save every edit, or nothing of any; each document after it, in the order given.

        The values are checked alone and in the form they are stored in. ``refused`` are the
        settings the caller refused: they are reported together with those that the other values or
        the database refuse.

        A document with a change gets the next revision, and one record with ``note`` as its reason,
        in the same transaction.

        An edit with a reviewed revision conflicts at each setting somebody else changed since,
        unless it is again what it was, or already what the edit makes it. What the audit trail
        cannot tell counts as changed.

        Raises:
            ConfigurationChanged: At a conflict. Refusals are not reported then.
            SettingsRefused: With every refusal of every edit.
        """
        documents = [
            DOCUMENTS[edit.document](
                edit, [one for one in refused if (one.document, one.host) == edit.place]
            )
            for edit in edits
        ]
        async with self._pool.acquire() as conn, conn.transaction():
            return await save_documents(
                conn, documents, actor_id=actor_id, admin_ip=admin_ip, note=note
            )
