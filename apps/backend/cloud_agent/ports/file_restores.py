"""Port: the restores of a sandbox's files that its owner asked for."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


class FileRestoreRow(TypedDict):
    """One restore: which turn's start it went back to, and what it did."""

    id: str
    sandbox_id: str
    thread_id: str
    job_id: str
    turn_no: int
    reverses: str | None
    point: str
    #: The state that puts this restore back; none until it is known.
    before_point: str | None
    #: The server's answer; none while it is not known.
    result: dict[str, Any] | None
    requested_at: datetime
    finished_at: datetime | None


class BegunRestore(NamedTuple):
    """The restore a request names, and whether something came after it."""

    restore: FileRestoreRow
    #: It is unfinished, and the sandbox has a later run or restore, which doing it now would undo.
    outdated: bool


class FileRestoreRepository(Protocol):
    """Port: record restores, and let every agent that shares the files know of them."""

    async def begin(
        self,
        *,
        restore_id: str,
        sandbox_id: str,
        thread_id: str,
        job_id: str,
        reverses: str | None,
        point: str,
    ) -> BegunRestore:
        """Record a request before the server is asked, once per ``restore_id``."""
        ...

    async def drop(self, *, restore_id: str) -> None:
        """Forget a request that changed nothing.

        One that ended stays, and so does one that was sent more often than it was forgotten:
        another of those requests may have done it.
        """
        ...

    async def finish(
        self,
        *,
        restore_id: str,
        thread_id: str,
        before_point: str | None,
        result: Mapping[str, Any],
        told: bool,
    ) -> FileRestoreRow | None:
        """Record what a restore of the sandbox that ``thread_id`` uses did.

        ``None`` for one that is not of this sandbox, or was dropped meanwhile.

        A repeat changes nothing. With ``told``, each conversation of the sandbox is told in its
        next prompt. A result with an ``error`` is one that stopped half way.
        """
        ...

    async def get(self, *, restore_id: str, sandbox_id: str) -> FileRestoreRow | None:
        """One restore of this sandbox."""
        ...

    async def newest(self, *, sandbox_id: str, limit: int) -> list[FileRestoreRow]:
        """The sandbox's restores, newest first."""
        ...
