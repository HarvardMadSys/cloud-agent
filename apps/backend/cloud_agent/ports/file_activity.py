"""Owner-scoped reads behind a conversation's File Activity."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cloud_agent.file_activity.models import (
        FileActivityView,
        FileOperationsPage,
    )


class FileActivityQueries(Protocol):
    """Read one conversation's recorded file operations, on demand and bounded."""

    async def file_activity(
        self,
        *,
        job_id: str,
        user_id: str,
        sort: str,
        filter_key: str,
        q: str,
        cursor: str | None,
        limit: int,
    ) -> FileActivityView | None:
        """One page of the caller's conversation's File Activity, or None when it is not theirs.

        The cursor is bound to this conversation, sort, filter and search, so a
        page from another list is refused instead of continuing from a
        position that means something else.
        """
        ...

    async def file_operations(
        self,
        *,
        job_id: str,
        user_id: str,
        path: str,
        cursor: str | None,
        limit: int,
    ) -> FileOperationsPage | None:
        """One page of one file's recorded operations, newest first, or None when not theirs."""
        ...
