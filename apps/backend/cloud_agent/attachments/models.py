"""Bounds and shapes for files a user attaches to one task."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.errors import Refused
from cloud_agent.domain.execution import LeaseLost
from cloud_agent.settings import integer_setting
from cloud_agent_shared.git.source_archive import (
    DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES,
    MAX_UPLOAD_NAME_BYTES,
    upload_archive_size,
    upload_name_too_long,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Bytes live in the control plane's own database, so the ceiling is deliberately small.
MAX_ATTACHMENT_FILE_BYTES = 5 * 1024 * 1024
MAX_ATTACHMENT_PATH_LENGTH = 512
MAX_CONTENT_TYPE_LENGTH = 255

#: What one conversation's ``/uploads`` may hold: the host rebuilds it as one archive and refuses a
#: larger one, failing every later turn. The difference leaves room for headers. Not admin settings,
#: because the host's limit is not one.
MAX_THREAD_ATTACHMENT_BYTES = DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES - 4 * 1024 * 1024
MAX_THREAD_ATTACHMENT_FILES = 200


#: Outside the worktree on purpose: ``git add -A`` would commit an upload into the pull request.
SANDBOX_UPLOAD_DIR = "/uploads"

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:[\\/]")

#: Control characters, line breaks included, which would split one file's prompt line.
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")


class AttachmentError(Refused):
    """An upload the owner can correct."""

    def __init__(self, message: str) -> None:
        super().__init__("invalid", "invalid_upload", message)


class AttachmentLeaseLost(LeaseLost):
    """A worker no longer authorized to read its conversation's uploads."""


class AttachmentLimits(BaseModel):
    """The server's upload bounds."""

    max_files: int = Field(default_factory=lambda: attachment_max_files())
    max_file_bytes: int = Field(default_factory=lambda: attachment_max_file_bytes())
    max_total_bytes: int = Field(default_factory=lambda: attachment_max_total_bytes())
    max_path_length: int = MAX_ATTACHMENT_PATH_LENGTH


def attachment_max_files() -> int:
    """Read how many files one message can carry."""
    return integer_setting("attachments.max_files")


def attachment_max_file_bytes() -> int:
    """Read the per-file upload limit."""
    return integer_setting("attachments.max_file_bytes")


def attachment_max_total_bytes() -> int:
    """Read the bytes that the files of one message can total."""
    return integer_setting("attachments.max_total_bytes")


def attachment_staged_retention_hours() -> int:
    """Read how long an upload that no message took is kept."""
    return integer_setting("attachments.staged_retention_hours")


def attachment_max_user_bytes() -> int:
    """Read the ceiling on everything one owner's uploads keep stored."""
    return integer_setting("attachments.max_user_bytes")


def attachment_size_label(size: int) -> str:
    """Name a size limit, even one below a megabyte."""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):g} MB"
    if size >= 1024:
        return f"{size / 1024:g} KB"
    return f"{size} bytes"


class AttachmentView(BaseModel):
    """One stored upload, without its bytes."""

    model_config = ConfigDict(extra="ignore")

    id: int
    path: str
    size_bytes: int
    content_type: str


class AttachmentRef(BaseModel):
    """What a turn retains about an upload it attached."""

    id: int
    path: str
    size_bytes: int = Field(ge=0)
    content_type: str = ""


def safe_attachment_path(path: str) -> str:
    """Return the path a file may take under ``/uploads``, or refuse it; never rewrite it.

    Surrounding whitespace is part of a name, so it is kept.
    """
    cleaned = (path or "").replace("\\", "/")
    if not cleaned.strip() or len(cleaned) > MAX_ATTACHMENT_PATH_LENGTH:
        raise AttachmentError("An upload path must be 1 to 512 characters.")
    if cleaned.startswith("/") or _DRIVE_PREFIX.match(cleaned):
        raise AttachmentError("An upload path must be relative.")
    for part in cleaned.split("/"):
        if (
            not part
            or part in {".", ".."}
            or part.casefold() == ".git"
            or _CONTROL_CHARACTER.search(part)
        ):
            raise AttachmentError(f"Unusable upload path: {path!r}")
    if upload_name_too_long(cleaned):
        raise AttachmentError(
            f"A file or folder name can be at most {MAX_UPLOAD_NAME_BYTES} bytes long, which is "
            f"{MAX_UPLOAD_NAME_BYTES} English letters or {MAX_UPLOAD_NAME_BYTES // 3} Chinese "
            "characters. Shorten the name and attach the file again."
        )
    return cleaned


def _folders(path: str) -> list[str]:
    """The folders a path sits in under ``/uploads``, outermost first."""
    parts = path.split("/")
    return ["/".join(parts[:depth]) for depth in range(1, len(parts))]


def check_paths(paths: list[str], *, held: Iterable[str] = ()) -> None:
    """Refuse a turn's paths when ``/uploads`` cannot hold them all at once.

    No path may be both a file and a folder, in the turn or against what is already ``held``:

    the import into a retained sandbox refuses it. A held path alone is replaced.
    """
    adding: set[str] = set()
    for path in paths:
        if path in adding:
            raise AttachmentError(f"Two attached files have the same path: {path}")
        adding.add(path)
    files = adding | set(held)
    folders = {folder for path in files for folder in _folders(path)}
    for path in paths:
        clash = (
            path
            if path in folders
            else next((folder for folder in _folders(path) if folder in files), None)
        )
        if clash is not None:
            raise AttachmentError(
                f"{clash} cannot be both a file and a folder under {SANDBOX_UPLOAD_DIR}."
            )


def check_thread_total(rows: list[dict[str, Any]]) -> None:
    """Bound what a conversation's ``/uploads`` holds, every turn's files together.

    ``rows`` are :func:`current_uploads` with the new turn's files in.
    """
    if len(rows) > MAX_THREAD_ATTACHMENT_FILES:
        raise AttachmentError(
            f"A conversation can hold at most {MAX_THREAD_ATTACHMENT_FILES} uploaded "
            "files. Start a new chat to attach more."
        )
    total = sum(int(row["size_bytes"]) for row in rows)
    if total > MAX_THREAD_ATTACHMENT_BYTES:
        raise AttachmentError(
            "A conversation's uploaded files must total no more than "
            f"{attachment_size_label(MAX_THREAD_ATTACHMENT_BYTES)}. "
            "Start a new chat to attach more."
        )
    archive = upload_archive_size((str(row["path"]), int(row["size_bytes"])) for row in rows)
    if archive > DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES:
        raise AttachmentError(
            "A conversation's uploaded files, with every folder they sit in, must fit in "
            f"{attachment_size_label(DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES)}. Deep folders take "
            "the most room. Start a new chat to attach more."
        )


def current_uploads(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a conversation's ``/uploads`` holds: the newest upload at each path.

    ``rows`` are in the order the turns attached them. As on disk, a later upload also

    replaces an earlier one whose path it needs as a folder, or the reverse.
    """
    later_files: set[str] = set()
    later_folders: set[str] = set()
    kept: list[dict[str, Any]] = []
    for row in reversed(rows):
        path = str(row["path"])
        above = _folders(path)
        if path not in later_files and path not in later_folders and later_files.isdisjoint(above):
            kept.append(row)
        later_files.add(path)
        later_folders.update(above)
    kept.reverse()
    return kept
