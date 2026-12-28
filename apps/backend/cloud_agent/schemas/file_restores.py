"""Putting a chat's files back to how they were before one of its turns."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves the field types at runtime.

from pydantic import BaseModel, Field

from cloud_agent_shared.storable_fields import DbBigint


class ChangedFiles(BaseModel):
    """Some files, by path from ``/workspace``. The count covers those not listed too."""

    count: DbBigint = Field(default=0, ge=0)
    paths: list[str] = Field(default_factory=list)


class FileChanges(BaseModel):
    """What a restore does to the files."""

    returns: ChangedFiles = Field(
        default_factory=ChangedFiles, description="Files that were deleted since, and come back."
    )
    changes: ChangedFiles = Field(
        default_factory=ChangedFiles, description="Files that go back to their earlier contents."
    )
    goes: ChangedFiles = Field(
        default_factory=ChangedFiles, description="Files that were made since, and are deleted."
    )
    left_alone: ChangedFiles = Field(
        default_factory=ChangedFiles,
        description="Files that stay as they are, because they could not be saved or replaced.",
    )


class EndedFileRestore(FileChanges):
    """A restore as the host that did it reports it."""

    id: str = Field(..., max_length=64)
    before: str | None = Field(
        None, pattern=r"^[0-9a-f]{16}$", description="The state it replaced, while that is saved."
    )
    error: str | None = Field(
        None, pattern=r"^[a-z_]{1,64}$", description="Why it stopped half way."
    )
    unequal: list[str] = Field(
        default_factory=list, description="Files that something kept writing to."
    )


class HeardFileRestores(BaseModel):
    """The time that the restores a host names cover, in microseconds.

    It does no other that was asked for up to ``until``, and did none asked for after ``since``.
    """

    since: DbBigint = Field(..., ge=0)
    until: DbBigint = Field(..., ge=0)


class FileRestoreRequest(BaseModel):
    """Put the files back. A request sent again under the same id is not done again."""

    request_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{16,64}$")
    reverses: str | None = Field(
        None,
        max_length=64,
        description="A restore to undo, in place of going back to before the turn.",
    )


class FileRestore(BaseModel):
    """One restore of the files of a chat's workspace."""

    id: str
    #: The turn whose start the files went back to, or, for one that undoes another restore, that
    #: restore's turn.
    job_id: str
    thread_id: str
    turn_no: int
    reverses: str | None = None
    requested_at: datetime
    finished_at: datetime | None = Field(
        None, description="Null while it goes on, and when its answer never came."
    )
    unknown: bool = Field(
        False, description="Whether it ended without anyone knowing what it did to the files."
    )
    complete: bool = Field(
        False, description="Whether every file is as it was then, but for those left alone."
    )
    reversible: bool = Field(False, description="Whether it can be undone.")
    changes: FileChanges = Field(default_factory=FileChanges)


class FileRestoreList(BaseModel):
    """The restores of a chat's files, newest first."""

    restores: list[FileRestore]
