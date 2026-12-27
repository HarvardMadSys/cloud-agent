"""Group recorded operations into files, then filter, sort and page them.

Files are grouped by the normalized path string. A row counts only what its operations
record: a missing delta raises its unknown counter instead of reading as zero.
"""

from __future__ import annotations

from datetime import UTC, datetime
from math import inf
from typing import TYPE_CHECKING

from cloud_agent.domain.cursors import encode_cursor
from cloud_agent.file_activity.models import (
    FILTERS,
    FileActivityCoverage,
    FileActivityCursor,
    FileActivityRow,
    FileActivityTotals,
    FileActivityView,
    FileOperation,
    FileOperationsPage,
    FilterKey,
    OperationKind,
    OperationsCursor,
    SortKey,
)
from cloud_agent.file_activity.normalize import file_labels

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The column a successful operation of each kind counts in.
_KIND_COLUMN: dict[OperationKind, str] = {
    "read": "reads",
    "write": "writes",
    "edit": "writes",
    "search": "searches",
    "image": "images",
}
_FILTER_COLUMN: dict[FilterKey, str] = {
    "read": "reads",
    "written": "writes",
    "searched": "searches",
    "images": "images",
}
#: The outcomes with a column of their own; a skipped or cancelled call neither failed
#: nor changed the file.
_COUNTED_STATUSES = frozenset({"failed", "pending", "not_recorded"})
_EARLIEST = datetime.min.replace(tzinfo=UTC)


def _matches(row: FileActivityRow, filter_key: FilterKey) -> bool:
    return filter_key == "all" or getattr(row, _FILTER_COLUMN[filter_key]) > 0


def order_key(row: FileActivityRow, sort: SortKey) -> tuple[int, str, str]:
    """The total order one sort defines: number descending, then text, then path."""
    if sort == "name":
        return (0, row.name.casefold(), row.path)
    if sort == "active":
        number = row.operations
    elif sort == "lines":
        number = row.added + row.removed
    elif sort == "latest":
        number = int(row.last_at.timestamp() * 1000) if row.last_at else 0
    else:
        number = 0
    return (-number, "", row.path)


def _bump(row: FileActivityRow, column: str, by: int = 1) -> None:
    setattr(row, column, getattr(row, column) + by)


def _add(row: FileActivityRow, operation: FileOperation) -> None:
    """Fold one operation in, counting only what it proves."""
    row.operations += 1
    if operation.at is not None and (row.last_at is None or operation.at > row.last_at):
        row.last_at = operation.at
    if operation.status in _COUNTED_STATUSES:
        _bump(row, operation.status)
    if operation.status != "succeeded":
        return
    _bump(row, _KIND_COLUMN[operation.kind])
    if operation.kind in {"write", "edit"}:
        for side, lines in (("added", operation.added), ("removed", operation.removed)):
            if lines is None:
                _bump(row, f"{side}_unknown_ops")
            else:
                _bump(row, side, lines)


def group_files(operations: Sequence[FileOperation]) -> list[FileActivityRow]:
    """One row per distinct normalized path."""
    rows: dict[str, FileActivityRow] = {}
    for operation in operations:
        path = operation.path
        if path is None:
            continue
        if path not in rows:
            label, file_kind = file_labels(path)
            rows[path] = FileActivityRow(
                path=path,
                name=path.rsplit("/", 1)[-1] or path,
                type_label=label,
                file_kind=file_kind,
            )
        _add(rows[path], operation)
    return list(rows.values())


def search_files(rows: Sequence[FileActivityRow], q: str) -> list[FileActivityRow]:
    """Rows whose path contains the search, case-insensitively."""
    needle = q.strip().casefold()
    return [row for row in rows if needle in row.path.casefold()]


def filter_counts(rows: Sequence[FileActivityRow]) -> dict[str, int]:
    """How many files each filter would show under the current search."""
    return {key: sum(1 for row in rows if _matches(row, key)) for key in FILTERS}


def totals_for(
    rows: Sequence[FileActivityRow], operations: Sequence[FileOperation]
) -> FileActivityTotals:
    """What the current search's files hold, plus what could not be attributed."""
    unattributed = [operation for operation in operations if operation.path is None]
    searches = sum(1 for operation in unattributed if operation.kind == "search")
    incomplete = sum(1 for operation in unattributed if operation.clipped)
    return FileActivityTotals(
        files=len(rows),
        added=sum(row.added for row in rows),
        removed=sum(row.removed for row in rows),
        added_unknown_files=sum(1 for row in rows if row.added_unknown_ops),
        removed_unknown_files=sum(1 for row in rows if row.removed_unknown_ops),
        unknown_path_operations=len(unattributed) - searches - incomplete,
        incomplete_changes=incomplete,
        search_unknown_scope=searches,
    )


def sort_rows(rows: Sequence[FileActivityRow], sort: SortKey) -> list[FileActivityRow]:
    """Sorted by the chosen key, with the path as the deterministic tie-break."""
    return sorted(rows, key=lambda row: order_key(row, sort))


def build_view(
    *,
    operations: Sequence[FileOperation],
    coverage: FileActivityCoverage,
    sort: SortKey,
    filter_key: FilterKey,
    q: str,
    cursor: FileActivityCursor | None,
    limit: int,
    scope: str,
) -> FileActivityView:
    """One page of files; totals and filter counts cover every scanned operation."""
    searched = search_files(group_files(operations), q)
    remaining = sort_rows([row for row in searched if _matches(row, filter_key)], sort)
    if cursor is not None:
        after = (cursor.sort_number, cursor.key, cursor.path)
        remaining = [row for row in remaining if order_key(row, sort) > after]
    page = remaining[:limit]
    next_cursor = None
    if len(remaining) > len(page):
        number, key, path = order_key(page[-1], sort)
        next_cursor = encode_cursor(
            FileActivityCursor(scope=scope, sort_number=number, key=key, path=path)
        )
    return FileActivityView(
        generated_at=datetime.now(UTC),
        totals=totals_for(searched, operations),
        filter_counts=filter_counts(searched),
        coverage=coverage,
        files=page,
        next_cursor=next_cursor,
    )


def _position(row: FileOperation | OperationsCursor) -> tuple[datetime, int, float]:
    """Where an operation stands, by age; of one patch's sections the first is the newest.

    A cursor that names no section stands after all of its event's.
    """
    if row.patch_index is None and isinstance(row, OperationsCursor):
        section = inf
    else:
        section = row.patch_index or 0
    return (row.at or _EARLIEST, row.event_id, -section)


def build_operations_page(
    *,
    path: str,
    operations: Sequence[FileOperation],
    cursor: OperationsCursor | None,
    limit: int,
    scope: str,
) -> FileOperationsPage:
    """One file's operations, newest first, paged by time, event id and patch section."""
    matching = [operation for operation in operations if operation.path == path]
    remaining = sorted(matching, key=_position, reverse=True)
    if cursor is not None:
        remaining = [row for row in remaining if _position(row) < _position(cursor)]
    page = remaining[:limit]
    next_cursor = None
    if len(remaining) > len(page):
        last = page[-1]
        next_cursor = encode_cursor(
            OperationsCursor(
                scope=scope, at=last.at, event_id=last.event_id, patch_index=last.patch_index
            )
        )
    return FileOperationsPage(total=len(matching), operations=page, next_cursor=next_cursor)
