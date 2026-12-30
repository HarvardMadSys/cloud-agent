"""The restores of a sandbox's files that its owner asked for."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple, TypedDict

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
#: The ``error`` of a restore that its host never did, and of one of which it cannot tell.
NOT_DONE = "not_done"
UNKNOWN = "unknown"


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


def asked_at(restore: FileRestoreRow) -> int:
    """When a restore was first asked for, in microseconds, as its host is told it."""
    return (restore["requested_at"] - _EPOCH) // timedelta(microseconds=1)


def was_given_up(restore: FileRestoreRow) -> bool:
    """Whether its host never answered it, and does not do it any more."""
    return (restore["result"] or {}).get("error") in (NOT_DONE, UNKNOWN)


class AskedRestores(NamedTuple):
    """The restores asked for up to ``until``, in microseconds."""

    until: int
    #: Whether one of them has no end.
    unanswered: bool


class BegunRestore(NamedTuple):
    """The restore a request names, and whether something came after it."""

    restore: FileRestoreRow
    #: It is unfinished, and the sandbox has a later run or restore, which doing it now would undo.
    outdated: bool
