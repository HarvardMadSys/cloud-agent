"""Reduce a conversation's recorded scan rows to operations.

An operation is keyed by its attempt, its call's recorded id and, for a multi-file
patch, its section: a re-sent call counts once, two calls on one file are two. A relative
path resolves against the cwd its own attempt recorded, never a guessed one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent.file_activity.normalize import CodexNotification, tool_operations

if TYPE_CHECKING:
    from cloud_agent.file_activity.models import FileActivityCoverage, FileOperation


class Scan(NamedTuple):
    """One bounded read's operations, and what it covered."""

    operations: list[FileOperation]
    coverage: FileActivityCoverage


def _cwd_rows(rows: Sequence[Mapping[str, Any]]) -> dict[int, str]:
    """The cwd each attempt recorded, from its ``started``/``init`` lifecycle row."""
    found: dict[int, str] = {}
    for row in rows:
        if row.get("event_type") != "lifecycle":
            continue
        cwd = row.get("payload", {}).get("cwd") if isinstance(row.get("payload"), Mapping) else None
        if isinstance(cwd, str) and cwd.startswith("/") and "\x00" not in cwd and len(cwd) <= 4096:
            found.setdefault(int(row["attempt_id"]), cwd)
    return found


def _ledger_order(payload: Mapping[str, Any]) -> tuple[int, int]:
    return int(payload.get("seq") or 0), int(payload["id"])


def scan_operations(rows: Iterable[Mapping[str, Any]]) -> list[FileOperation]:
    """Every operation the scan rows, in ledger order, prove, each once."""
    materialized = list(rows)
    cwds = _cwd_rows(materialized)
    operations: list[FileOperation] = []
    seen: set[tuple[Any, ...]] = set()
    #: Each native Codex item's newest notification, by attempt and item id: one item is
    #: announced across several rows, and the last says how it ended.
    newest: dict[tuple[int, str], CodexNotification] = {}
    for row in materialized:
        attempt_id = int(row["attempt_id"])
        payload = row.get("payload")
        if not isinstance(payload, Mapping) or row.get("event_type") == "lifecycle":
            continue
        payload = {
            **payload,
            "created_at": row.get("created_at"),
            "result_id": row.get("result_id"),
            "result_error": row.get("result_error"),
            "result_status": row.get("result_status"),
            "result_skeleton": row.get("result_skeleton"),
        }
        if row.get("event_type") == "raw":
            native = CodexNotification.read(payload)
            if native is None:
                continue
            key = (attempt_id, native.item_id)
            known = newest.get(key)
            if known is None or _ledger_order(payload) > _ledger_order(known.payload):
                newest[key] = native
            continue
        for index, operation in enumerate(tool_operations(payload, cwds.get(attempt_id))):
            identity = (attempt_id, operation.call_id or f"event:{operation.event_id}", index)
            if identity not in seen:
                seen.add(identity)
                operations.append(operation)
    for native in newest.values():
        operations.extend(native.operations(cwds.get(int(native.payload["attempt_id"]))))
    return operations
