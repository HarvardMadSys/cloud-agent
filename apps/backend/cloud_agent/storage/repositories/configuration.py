"""Postgres persistence for the documents of the configuration, their save and their history."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.configuration import NAMED_BY, CurrentDocument, Edit, ServerReport
from cloud_agent.domain.host_pool import HOST_DRAINING, HOST_ONLINE
from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.configuration_history import read_history
from cloud_agent.storage._sql.documents import DOCUMENTS
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.host_settings import admin_values, reported_values

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import asyncpg

    from cloud_agent.domain.configuration import (
        DocumentName,
        RecordedSave,
        SavedDocument,
        SettingRefusal,
    )
    from cloud_agent.storage._sql.configuration import Document


def _current(read: Document, fixed: Mapping[str, str] | None = None) -> CurrentDocument:
    return CurrentDocument(
        read.edit.document, read.revision, read.before, fixed or {}, read.problems
    )


class PostgresConfigurationRepository:
    """The documents of the configuration, each in the row it always had."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def read(self) -> tuple[list[CurrentDocument], list[ServerReport]]:
        """The deployment-wide documents, and what each connected server uses, by name."""
        current = []
        async with self._pool.acquire() as conn:
            # Before the documents: a value saved in between then shows as not yet used.
            rows = await conn.fetch(
                """
                SELECT host, settings_desired, settings_applied,
                       sandbox_archive_settings_applied_revision
                FROM agent_runner_hosts
                WHERE status = ANY($1::text[])
                  AND last_heartbeat_at >= NOW() - INTERVAL '90 seconds'
                ORDER BY host
                """,
                [HOST_ONLINE, HOST_DRAINING],
            )
            for name, document in DOCUMENTS.items():
                if name in NAMED_BY:
                    continue
                read = document(Edit(name, {}))
                await read.load(conn)
                current.append(_current(read, await read.fixed(conn)))
        return current, [
            ServerReport(
                row["host"],
                admin_values(load_json(row["settings_desired"])),
                reported_values(load_json(row["settings_applied"])),
                row["sandbox_archive_settings_applied_revision"],
            )
            for row in rows
        ]

    async def history(
        self,
        *,
        place: tuple[DocumentName, str | None] | None = None,
        key: str | None = None,
        actor_types: Sequence[str] = (),
        before_id: int | None = None,
        limit: int,
    ) -> tuple[CurrentDocument | None, list[RecordedSave]]:
        """The records of saves, newest first, before the record ``before_id``.

        Of one document, or of one setting of it, with the document as it is now; ``None`` for a
        server or an allocation that is not there. Without ``place`` of every document. ``actor_types`` are the kinds
        of actor whose saves are read; empty reads all. A server that was added again starts anew.
        """
        # One snapshot, or a save in between would look like a value without a record.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            current = None
            if place is not None:
                read = DOCUMENTS[place[0]](Edit(place[0], {}, place[1]))
                await read.load(conn)
                current = None if read.missing else _current(read)
            return current, await read_history(
                conn,
                place=place,
                key=key,
                actor_types=actor_types,
                before_id=before_id,
                limit=limit,
            )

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
                edit, [one for one in refused if (one.document, one.target) == edit.place]
            )
            for edit in edits
        ]
        async with self._pool.acquire() as conn, conn.transaction():
            return await save_documents(
                conn, documents, actor_id=actor_id, admin_ip=admin_ip, note=note
            )
