"""Who changed the configuration, from the audit trail."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.configuration import RecordedChange, RecordedSave
from cloud_agent.sandbox_archive.archive_values import stored_bucket
from cloud_agent.storage._sql.documents import ACTIVE_HOST, DOCUMENTS, SLOTS

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.domain.configuration import DocumentName

#: The document each action saved.
_DOCUMENT_OF: dict[str, DocumentName] = {
    action: name for name, document in DOCUMENTS.items() for action in document.actions
}
#: What the release before wrote in place of a secret.
_REDACTED = "[redacted]"
_SECRET = "aws_secret_access_key"
#: Archive settings by their names in the records of an earlier release.
_OLD_NAMES = {"bucket": "s3_uri", _SECRET: "aws_secret_access_key_configured"}
_NEW_NAMES = {old: new for new, old in _OLD_NAMES.items()}
#: Not the records an earlier release wrote of a save that changed nothing.
_CHANGED_SQL = """
    NOT (details ? 'old_values' AND details -> 'old_values' = details -> 'changes')
    AND NOT (details ? 'old_slots' AND details -> 'old_slots' = details -> 'new_slots')
    AND NOT (details ? 'old_host' AND details -> 'old_host' = details -> 'new_host')"""


def _change(document: DocumentName, key: str, change: Any) -> RecordedChange:
    pair = isinstance(change, dict) and "previous" in change
    previous, value = (change["previous"], change.get("value")) if pair else (None, change)
    secret = key in DOCUMENTS[document].secrets or (pair and "secret" in change)
    if secret or _REDACTED in (previous, value):
        return RecordedChange(key, pair, bool(previous), bool(value), secret=True)
    return RecordedChange(key, pair, previous, value, secret=False)


def _pair(previous: Any, value: Any) -> dict[str, Any]:
    return {"previous": previous, "value": value}


def _changes(details: dict[str, Any]) -> dict[str, Any]:
    """What a record says each setting became.

    A release before ``changes`` was in pairs wrote ``old_values`` beside it, or ``old_<name>`` and
    ``new_<name>`` of the archive's whole policy, the turns at once and the chosen server.
    """
    changes = details.get("changes")
    if "new_settings" in details:
        old, new = details["old_settings"], details["new_settings"]
        changed = {key: _pair(old.get(key), new[key]) for key in new if old.get(key) != new[key]}
        # It was recorded because something changed, and only the secret is not in it.
        return changed or {_OLD_NAMES[_SECRET]: _pair(True, True)}
    if "old_values" in details:
        old = details["old_values"]
        return {
            key: _pair(old.get(key), new)
            for key, new in (changes or {}).items()
            if old.get(key) != new
        }
    if "new_slots" in details and changes is None:
        return {SLOTS: _pair(details.get("old_slots"), details["new_slots"])}
    if "new_host" in details and changes is None:
        return {ACTIVE_HOST: _pair(details.get("old_host"), details["new_host"])}
    return changes or {}


def _saved(row: Any) -> RecordedSave:
    document = _DOCUMENT_OF[row["action"]]
    details = json.loads(row["details"])
    changes = _changes(details)
    if document == "sandbox-archive":
        changes = {_NEW_NAMES.get(key, key): change for key, change in changes.items()}
        if isinstance(changes.get("bucket"), dict):
            changes["bucket"] = {name: stored_bucket(at) for name, at in changes["bucket"].items()}
    return RecordedSave(
        id=row["id"],
        document=document,
        host=row["target_id"] if document == "server" else None,
        revision=details.get("revision", details.get("new_revision")),
        by=row["by"],
        at=row["at"],
        note=row["reason"],
        changes=[_change(document, key, change) for key, change in changes.items()],
    )


def _names(key: str, bind: Callable[[Any], str]) -> str:
    """The condition that a record changed ``key``, in any of the forms :func:`_changes` reads."""
    named, old = bind(key), bind(_OLD_NAMES.get(key, key))
    ways = [
        f"details -> 'changes' ?| ARRAY[{named}, {old}]::text[] AND details -> 'changes' -> {named}"
        f" IS DISTINCT FROM details -> 'old_values' -> {named}",
        f"details -> 'new_settings' -> {old} IS DISTINCT FROM details -> 'old_settings' -> {old}",
    ]
    if key == _SECRET:
        ways.append("details -> 'new_settings' = details -> 'old_settings'")
    if key == SLOTS:
        ways.append("details ? 'new_slots' AND NOT details ? 'changes'")
    if key == ACTIVE_HOST:
        ways.append("details ? 'new_host' AND NOT details ? 'changes'")
    return f"({' OR '.join(ways)})"


async def read_history(
    conn: Any,
    *,
    place: tuple[DocumentName, str | None] | None,
    key: str | None,
    before_id: int | None,
    limit: int,
) -> list[RecordedSave]:
    """The records of a document or of all, newest first."""
    args: list[Any] = []

    def bind(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    if place is None:
        conditions = [f"action = ANY({bind(list(_DOCUMENT_OF))}::text[])"]
    else:
        document, host = place
        stored = DOCUMENTS[document]
        conditions = [f"action = ANY({bind(list(stored.actions))}::text[])"]
        if document != "servers":
            # A choice of the server for new sandboxes is filed under that server.
            target = bind(host or stored.target_id)
            conditions.append(f"target_type = {bind(stored.target_type)} AND target_id = {target}")
        if host is not None:
            conditions += [
                "created_at >= COALESCE((SELECT first_seen_at FROM agent_runner_hosts "
                f"WHERE host = {target}), '-infinity')",
            ]
    if key is not None:
        conditions.append(_names(key, bind))
    if before_id is not None:
        conditions.append(f"id < {bind(before_id)}")
    rows = await conn.fetch(
        f"""
        SELECT id, action, target_id, details::text AS details, reason, created_at AS at,
               COALESCE(actor_label, actor_id) AS by
        FROM agent_admin_audit_log
        WHERE success AND {_CHANGED_SQL} AND {" AND ".join(conditions)}
        ORDER BY id DESC LIMIT {bind(limit)}
        """,
        *args,
    )
    return [_saved(row) for row in rows]
