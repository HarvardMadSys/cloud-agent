"""Who changed the configuration, from the audit trail.

What a document's records are and how an earlier release named its settings says the
:class:`~cloud_agent.storage._sql.configuration.Document`. A new one is read here as soon as it is
in ``DOCUMENTS``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.audit import ACTIONS
from cloud_agent.domain.configuration import RecordedSave
from cloud_agent.storage._sql.admin_audit import AUDIT_ROW_SQL
from cloud_agent.storage._sql.documents import DOCUMENTS
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.domain.configuration import DocumentName

#: The document each action saves.
_DOCUMENT_OF: dict[str, DocumentName] = {
    action: name for name, document in DOCUMENTS.items() for action in document.actions
}


def _filed(
    document: DocumentName, host: str | None, key: str | None, bind: Callable[[Any], str]
) -> str:
    """Where the records of a document or a setting are, as the index on the target finds them."""
    stored, places = DOCUMENTS[document], []
    of_host = "" if host is None else f" AND {stored.of_host_sql.format(host=bind(host))}"
    for action in stored.actions:
        if key is not None and stored.alone.get(action, key) != key:
            continue
        declared = ACTIONS[action]
        place = f"l.target_type = {bind(declared.target_type)} AND l.action = {bind(action)}"
        # The choice of a server for new sandboxes is filed under the chosen one.
        if host is None and not declared.target_key:
            place += f" AND l.target_id = {bind(declared.fixed_target)}"
        places.append(f"({place}{of_host})")
    return f"({' OR '.join(places)})"


def _names(document: DocumentName, key: str, bind: Callable[[Any], str]) -> str:
    """The records that can name a setting; those without ``changes`` are looked through."""
    former = DOCUMENTS[document].former_names.items()
    names = [key, *(name for (_, name), now in former if now == key)]
    return f"(l.details -> 'changes' ?| {bind(names)}::text[] OR NOT l.details ? 'changes')"


def _saved(row: Any, key: str | None) -> RecordedSave:
    document, details = _DOCUMENT_OF[row["action"]], load_json(row["details"]) or {}
    stored = DOCUMENTS[document]
    return RecordedSave(
        id=row["id"],
        document=document,
        host=stored.recorded_host(row["target_id"], details),
        revision=details.get("revision", details.get("new_revision")),
        actor=row,
        at=row["created_at"],
        note=row["reason"],
        changes=[
            change
            for change in stored.recorded(row["action"], details)
            if key in (None, change.key)
        ],
    )


async def read_history(
    conn: Any,
    *,
    place: tuple[DocumentName, str | None] | None,
    key: str | None,
    before_id: int | None,
    limit: int,
) -> list[RecordedSave]:
    """The records that changed a setting of a document, the setting ``key`` of it, or any.

    Newest first. A record of an earlier release may tell of no change.
    """
    args: list[Any] = []

    def bind(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    conditions = ["l.success"]
    if place is None:
        conditions.append(f"l.action = ANY({bind(list(_DOCUMENT_OF))}::text[])")
    else:
        document, host = place
        conditions.append(_filed(document, host, key, bind))
        if key is not None:
            conditions.append(_names(document, key, bind))
    statement = f"{AUDIT_ROW_SQL} WHERE {' AND '.join(conditions)}"
    count = bind(limit)
    found: list[RecordedSave] = []
    while len(found) < limit:
        older, page = "", list(args)
        if before_id is not None:
            page.append(before_id)
            older = f"AND l.id < ${len(page)}"
        rows = await conn.fetch(f"{statement} {older} ORDER BY l.id DESC LIMIT {count}", *page)
        found += [save for row in rows if (save := _saved(row, key)).changes]
        if len(rows) < limit:
            break
        before_id = rows[-1]["id"]
    return found[:limit]
