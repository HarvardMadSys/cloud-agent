"""The wire shapes of a conversation's file activity. Null is not known, and never zero."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic resolves the model fields.
from typing import Literal

from pydantic import BaseModel, ConfigDict

from cloud_agent.domain.tool_calls import FileUse  # noqa: TC001 - as above.

#: ``skipped``: an edit with nothing to change. ``cancelled``: the call was stopped on purpose.
#: ``pending``: it has not returned yet. ``not_recorded``: the attempt was over before it returned.
OperationStatus = Literal["succeeded", "failed", "skipped", "cancelled", "pending", "not_recorded"]
FileKind = Literal["code", "data", "markup", "image", "shell", "text", "other"]
SortKey = Literal["active", "lines", "latest", "path", "name"]
FilterKey = Literal["all", "read", "written", "searched", "images"]


class _Sent(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FileOperation(_Sent):
    """What one call did to one file, or a call that names no file."""

    span_id: str
    job_id: str
    turn_no: int
    attempt_no: int
    at: datetime | None
    tool: str
    action: str
    kind: FileUse
    status: OperationStatus
    path: str | None
    added: int | None = None
    removed: int | None = None
    #: Which file of a patch it is, and how many the patch has if that is known.
    patch_index: int | None = None
    patch_files: int | None = None
    renamed_to: str | None = None
    #: A subagent did it.
    subagent: bool
    #: A retry replaced the attempt it ran in.
    superseded: bool
    #: The call was too long to be recorded whole, so it can have changed more than is known.
    clipped: bool


class FileActivityRow(_Sent):
    """One file, and what the calls that were read did to it."""

    path: str
    name: str
    #: From the file's extension alone.
    type_label: str
    file_kind: FileKind
    #: How often each succeeded.
    reads: int = 0
    writes: int = 0
    searches: int = 0
    images: int = 0
    failed: int = 0
    pending: int = 0
    not_recorded: int = 0
    #: The lines of all writes and edits together, not the file's current Git diff.
    added: int = 0
    removed: int = 0
    #: The writes and edits whose lines are not known.
    added_unknown_ops: int = 0
    removed_unknown_ops: int = 0
    operations: int = 0
    last_at: datetime | None = None


class FileActivityTotals(_Sent):
    """What the files that the search finds add up to, and what no file could be named for."""

    files: int
    added: int
    removed: int
    added_unknown_files: int
    removed_unknown_files: int
    #: Calls that name no file, such as a search of a directory.
    unattributed: int
    #: Changes that were too long to be recorded whole: there are more files than listed.
    incomplete_changes: int


class FileActivityCoverage(_Sent):
    """Which calls were read."""

    turns: int
    attempts: int
    calls: int
    #: The conversation has older calls, which were not read.
    capped: bool


class FileActivityView(_Sent):
    """One page of a conversation's files."""

    generated_at: datetime
    totals: FileActivityTotals
    #: How many files each filter shows under the search.
    filter_counts: dict[FilterKey, int]
    coverage: FileActivityCoverage
    files: list[FileActivityRow]
    next_cursor: str | None


class FileOperationsPage(_Sent):
    """One page of what was done to one file, the newest first."""

    total: int
    operations: list[FileOperation]
    next_cursor: str | None
