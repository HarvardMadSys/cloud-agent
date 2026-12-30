"""Who changed the configuration, from the audit trail.

What a document's records are and how an earlier release named its settings says the
:class:`~cloud_agent.storage._sql.configuration.Document`. A new one is read here as soon as it is
in ``DOCUMENTS``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.audit import ACTIONS
from cloud_agent.domain.audited_changes import recorded_changes
from cloud_agent.domain.configuration import RecordedSave
from cloud_agent.storage._sql.admin_audit import newest_audit_rows
from cloud_agent.storage._sql.documents import DOCUMENTS
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent.domain.audited_changes import RecordedChange
    from cloud_agent.domain.configuration import DocumentName

#: The document each action saves. ``idx_agent_admin_audit_configuration`` holds the records of
#: these; its migration has to name a new one.
DOCUMENT_OF: dict[str, DocumentName] = {
    action: name for name, document in DOCUMENTS.items() for action in document.actions
}


def _is(*actions: str) -> str:
    """The records of ``actions``. As a parameter they would keep a plan off the partial index."""
    return f"l.action IN ({', '.join(f"'{action}'" for action in actions)})"


def changes_of(action: str, details: Mapping[str, Any]) -> list[RecordedChange]:
    """What a record says was changed: of the configuration, by the keys of this release."""
    document = DOCUMENT_OF.get(action)
    if document is None:
        return recorded_changes(details)
    return DOCUMENTS[document].recorded(action, details)


def _filed(
    document: DocumentName, target: str | None, key: str | None, bind: Callable[[Any], str]
) -> str:
    """Where the records of a document or a setting are, as the indexes find them."""
    stored, places = DOCUMENTS[document], []
    of_it = "" if target is None else f" AND {stored.of_target_sql.format(target=bind(target))}"
    for action in stored.actions:
        if key is not None and stored.alone.get(action, key) != key:
            continue
        declared = ACTIONS[action]
        place = f"l.target_type = {bind(declared.target_type)} AND {_is(action)}"
        # The choice of a server for new sandboxes is filed under the chosen one.
        if target is None and not declared.target_key:
            place += f" AND l.target_id = {bind(declared.fixed_target)}"
        places.append(f"({place}{of_it})")
    return f"({' OR '.join(places)})"


def _names(document: DocumentName, key: str, bind: Callable[[Any], str]) -> str:
    """The records that can name a setting; those without ``changes`` are looked through."""
    former = DOCUMENTS[document].former_names.items()
    names = [key, *(name for (_, name), now in former if now == key)]
    return f"(l.details -> 'changes' ?| {bind(names)}::text[] OR NOT l.details ? 'changes')"


def records_of_setting(
    place: tuple[DocumentName, str | None], key: str, bind: Callable[[Any], str]
) -> list[str]:
    """The conditions on a row ``l`` to be a record of a setting.

    Among them are records of earlier releases that changed another one: :func:`changes_of` tells.
    """
    document, target = place
    return ["l.success", _filed(document, target, key, bind), _names(document, key, bind)]


def _saved(row: Any, key: str | None) -> RecordedSave | None:
    """The save a row records, or ``None`` when it changed nothing that is asked for."""
    document, details = DOCUMENT_OF[row["action"]], load_json(row["details"]) or {}
    changes = [change for change in changes_of(row["action"], details) if key in (None, change.key)]
    if not changes:
        return None
    return RecordedSave(
        id=row["id"],
        document=document,
        host=DOCUMENTS[document].recorded_host(row["target_id"], details),
        allocation_id=row["target_id"] if document == "lease" else None,
        revision=details.get("revision", details.get("new_revision")),
        actor=row,
        at=row["created_at"],
        note=row["reason"],
        changes=changes,
    )


async def read_history(
    conn: Any,
    *,
    place: tuple[DocumentName, str | None] | None,
    key: str | None,
    actor_types: Sequence[str] = (),
    before_id: int | None,
    limit: int,
) -> list[RecordedSave]:
    """The records that changed a setting of a document, the setting ``key`` of it, or any.

    Newest first, of ``actor_types`` or of everyone. A record of an earlier release may tell of no
    change.
    """
    args: list[Any] = []

    def bind(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    if place is None:
        conditions = ["l.success", _is(*DOCUMENT_OF)]
    elif key is None:
        conditions = ["l.success", _filed(*place, None, bind)]
    else:
        conditions = records_of_setting(place, key, bind)
    if actor_types:
        conditions.append(f"l.actor_type = ANY({bind(list(actor_types))}::text[])")
    return await newest_audit_rows(
        conn, conditions, args, lambda row: _saved(row, key), before_id=before_id, limit=limit
    )
