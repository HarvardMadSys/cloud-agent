"""The files of a conversation, and what was done to each."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Protocol

from cloud_agent.domain.cursors import cursor_scope, page_of
from cloud_agent.file_activity.models import (
    FileActivityCoverage,
    FileActivityRow,
    FileActivityTotals,
    FileActivityView,
    FileKind,
    FileOperation,
    FileOperationsPage,
    FilterKey,
    SortKey,
)
from cloud_agent.file_activity.operations import operations_of

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent.domain.tool_calls import ConversationCalls, FileCall

DEFAULT_FILE_PAGE: Final = 25
MAX_FILE_PAGE: Final = 100
DEFAULT_OPERATION_PAGE: Final = 40
MAX_OPERATION_PAGE: Final = 200
#: The newest calls that one read covers.
MAX_FILE_CALLS: Final = 20_000
MAX_SEARCH_CHARS: Final = 200

_FILE_KINDS: Final[dict[str, FileKind]] = {
    **dict.fromkeys(("ts", "tsx", "js", "jsx", "mjs", "cjs", "py", "rs", "go", "java"), "code"),
    **dict.fromkeys(("kt", "rb", "php", "c", "h", "cc", "cpp", "cs", "swift", "lua"), "code"),
    **dict.fromkeys(("sql", "json", "jsonl", "yaml", "yml", "toml", "ini", "csv", "lock"), "data"),
    **dict.fromkeys(("md", "mdx", "html", "css", "scss", "vue"), "markup"),
    **dict.fromkeys(("svg", "png", "jpg", "jpeg", "gif", "webp", "ico", "bmp"), "image"),
    **dict.fromkeys(("sh", "bash", "zsh", "fish", "ps1"), "shell"),
    **dict.fromkeys(("txt", "log", "rst"), "text"),
}
#: The label of a file whose extension is not its label.
_LABELS: Final = {
    "mjs": "JS",
    "cjs": "JS",
    "cc": "C++",
    "cpp": "C++",
    "cs": "C#",
    "yml": "YAML",
    "jpeg": "JPG",
    "bash": "SH",
    "zsh": "SH",
    "fish": "SH",
    "": "FILE",
}
_LONGEST_LABEL: Final = 6

#: The column that counts an operation: by its kind if it succeeded, and else by how it ended. One
#: that was skipped or cancelled did not fail and changed nothing.
_COLUMNS: Final = {
    "read": "reads",
    "write": "writes",
    "edit": "writes",
    "search": "searches",
    "image": "images",
    "failed": "failed",
    "pending": "pending",
    "not_recorded": "not_recorded",
}
_FILTERS: Final[dict[FilterKey, str]] = {
    "all": "operations",
    "read": "reads",
    "written": "writes",
    "searched": "searches",
    "images": "images",
}


class FileCalls(Protocol):
    """Where the calls that worked on files are read (``storage.repositories.tool_calls``)."""

    async def file_calls(
        self, job_id: str, *, user_id: str, limit: int
    ) -> ConversationCalls[FileCall] | None:
        """The newest ``limit`` calls that may have worked on files."""
        ...


async def read_file_activity(
    calls: FileCalls,
    job_id: str,
    *,
    user_id: str,
    sort: SortKey,
    filter: FilterKey,
    q: str,
    cursor: str | None,
    limit: int,
) -> FileActivityView | None:
    """A page of the files of the owner's conversation, or None if it is not theirs.

    Raises:
        ValueError: the cursor is malformed or belongs to another list.
    """
    read = await calls.file_calls(job_id, user_id=user_id, limit=MAX_FILE_CALLS)
    if read is None:
        return None

    def view() -> FileActivityView:
        operations = [operation for call in read.calls for operation in operations_of(call)]
        words = q.strip().casefold()
        found = [row for row in files_of(operations) if words in row.path.casefold()]
        page, next_cursor = page_of(
            (row for row in found if _is_shown(row, filter)),
            place=lambda row: _place(row, sort),
            cursor=cursor,
            limit=limit,
            scope=cursor_scope(["files", job_id, sort, filter, words]),
        )
        return FileActivityView(
            generated_at=datetime.now(UTC),
            totals=_totals(found, operations),
            filter_counts={key: sum(_is_shown(row, key) for row in found) for key in _FILTERS},
            coverage=_coverage(read),
            files=page,
            next_cursor=next_cursor,
        )

    # Thousands of calls take a while.
    return await asyncio.to_thread(view)


async def read_file_operations(
    calls: FileCalls, job_id: str, *, user_id: str, path: str, cursor: str | None, limit: int
) -> FileOperationsPage | None:
    """A page of what was done to the file at ``path``, or None as above.

    Raises:
        ValueError: the cursor is malformed or belongs to another list.
    """
    read = await calls.file_calls(job_id, user_id=user_id, limit=MAX_FILE_CALLS)
    if read is None:
        return None

    def view() -> FileOperationsPage:
        done = [
            (told.call.place, operation)
            for told in read.calls
            for operation in operations_of(told)
            if operation.path == path
        ]
        page, next_cursor = page_of(
            done,
            place=lambda item: (*item[0], item[1].patch_index or 0),
            cursor=cursor,
            limit=limit,
            scope=cursor_scope(["file-operations", job_id, path]),
        )
        return FileOperationsPage(
            total=len(done), operations=[item[1] for item in page], next_cursor=next_cursor
        )

    return await asyncio.to_thread(view)


def files_of(operations: Iterable[FileOperation]) -> list[FileActivityRow]:
    """A row for each path that the operations name."""
    rows: dict[str, FileActivityRow] = {}
    for operation in operations:
        if operation.path is None:
            continue
        row = rows.get(operation.path)
        if row is None:
            row = rows[operation.path] = _row(operation.path)
        row.operations += 1
        if operation.at is not None and (row.last_at is None or operation.at > row.last_at):
            row.last_at = operation.at
        succeeded = operation.status == "succeeded"
        column = _COLUMNS.get(operation.kind if succeeded else operation.status)
        if column is not None:
            setattr(row, column, getattr(row, column) + 1)
        if succeeded and column == "writes":
            row.added += operation.added or 0
            row.removed += operation.removed or 0
            row.added_unknown_ops += operation.added is None
            row.removed_unknown_ops += operation.removed is None
    return list(rows.values())


def _row(path: str) -> FileActivityRow:
    name = path.rsplit("/", 1)[-1] or path
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return FileActivityRow(
        path=path,
        name=name,
        type_label=_LABELS.get(extension, extension.upper()[:_LONGEST_LABEL]),
        file_kind=_FILE_KINDS.get(extension, "other"),
    )


def _is_shown(row: FileActivityRow, filter: FilterKey) -> bool:
    return getattr(row, _FILTERS[filter]) > 0


def _place(row: FileActivityRow, sort: SortKey) -> tuple[int | str, ...]:
    """Sorts the rows. The path makes it a place of the row's own."""
    if sort == "active":
        return -row.operations, row.path
    if sort == "lines":
        return -row.added - row.removed, row.path
    if sort == "latest":
        return -int(row.last_at.timestamp() * 1000) if row.last_at else 0, row.path
    return (row.name.casefold(), row.path) if sort == "name" else (row.path,)


def _totals(rows: list[FileActivityRow], operations: Iterable[FileOperation]) -> FileActivityTotals:
    nameless = [operation.clipped for operation in operations if operation.path is None]
    return FileActivityTotals(
        files=len(rows),
        added=sum(row.added for row in rows),
        removed=sum(row.removed for row in rows),
        added_unknown_files=sum(row.added_unknown_ops > 0 for row in rows),
        removed_unknown_files=sum(row.removed_unknown_ops > 0 for row in rows),
        unattributed=nameless.count(False),
        incomplete_changes=nameless.count(True),
    )


def _coverage(read: ConversationCalls[FileCall]) -> FileActivityCoverage:
    return FileActivityCoverage(
        turns=read.turns,
        attempts=read.attempts,
        calls=len(read.calls),
        capped=read.total > len(read.calls),
    )
