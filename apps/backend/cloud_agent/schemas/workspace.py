"""Workspace files, Git status, terminals, and operation profiling responses."""

from __future__ import annotations

import base64
import binascii
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AgentWorkspaceEntry(BaseModel):
    """One safe child in an agent job's read-only workspace browser.

    ``omitted_reason`` on a folder is ``no_access`` or ``access_unconfirmed``: it holds a repository
    of the project that is closed to the owner now, and opening it is refused with the details.
    """

    name: str
    path: str
    kind: Literal["file", "directory", "symlink"]
    size: int | None = None
    binary: bool = False
    truncated: bool = False
    status: Literal["added", "modified", "deleted"] | None = None
    omitted_reason: str | None = None


class AgentOperationProfilingFragment(BaseModel):
    """Which selected measurement produced this response, and how complete it is.

    Present only while an experiment has selected this operation. The client carries
    ``interaction_id`` into the next request; clocks are never compared directly.
    """

    #: Shared by every request of one logical interaction.
    interaction_id: str = Field(..., min_length=1, max_length=64)
    #: This request's own record id.
    measurement_id: str = Field(..., min_length=1, max_length=64)
    #: The downstream call this reply answers.
    call_id: str | None = Field(None, min_length=1, max_length=64)
    operation: str = Field("", max_length=128)
    #: Which local request this was.
    request_kind: str = Field("", max_length=128)
    fragment_recorded: bool = False
    #: Whether the sandbox manager's collection was cut short by a deadline.
    fragment_truncated: bool = False
    #: Whether this local record closed every boundary and lost no span.
    collection_complete: bool = False


class AgentWorkspaceResponse(BaseModel):
    """A directory listing or bounded file payload from a job workspace."""

    path: str
    kind: Literal["file", "directory", "symlink"]
    entries: list[AgentWorkspaceEntry] | None = None
    content: str | None = None
    # Preserve directory/text response shapes when there are no binary bytes.
    content_base64: str | None = Field(None, exclude_if=lambda value: value is None)
    media_type: Literal["image/png", "image/jpeg", "image/gif", "image/webp"] | None = Field(
        None, exclude_if=lambda value: value is None
    )
    size: int | None = None
    binary: bool = False
    truncated: bool = False
    status: Literal["added", "modified", "deleted"] | None = None
    omitted_reason: str | None = None
    writable: bool = False
    source: Literal["workspace"] = "workspace"
    profiling: AgentOperationProfilingFragment | None = None


class AgentWorkspaceImage(BaseModel):
    """One image saved under the workspace's artifacts directory."""

    path: str
    size: int
    #: Unix time.
    modified_at: float


class AgentWorkspaceImagesResponse(BaseModel):
    """The artifacts directory's images since a time, newest first."""

    images: list[AgentWorkspaceImage]
    #: Whether some were left out.
    truncated: bool = False


MAX_WORKSPACE_WRITE_CHARACTERS = 2 * 1024 * 1024
#: Saving one file: 2 MiB of text, of which a character can take six bytes in JSON.
MAX_WORKSPACE_WRITE_REQUEST_BYTES = 13 * 1024 * 1024


class AgentWorkspaceWriteRequest(BaseModel):
    """Replace one UTF-8 file in a retained workspace."""

    content: str = Field(..., max_length=MAX_WORKSPACE_WRITE_CHARACTERS)


_MAX_TERMINAL_INPUT_BYTES = 64 * 1024
_MAX_TERMINAL_INPUT_BASE64_CHARS = 4 * ((_MAX_TERMINAL_INPUT_BYTES + 2) // 3)


class AgentTerminalSessionCreateRequest(BaseModel):
    """Open one interactive PTY after an agent run has settled."""

    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)
    sign_in: bool = Field(
        False,
        description="Run the agent CLI's own login command instead of a shell, on a subscription chat.",
    )


class AgentTerminalSessionInputRequest(BaseModel):
    """Base64-encoded bytes to write to an interactive PTY."""

    data: str = Field(..., min_length=1, max_length=_MAX_TERMINAL_INPUT_BASE64_CHARS)

    @field_validator("data")
    @classmethod
    def valid_bounded_base64(cls, value: str) -> str:
        """Reject malformed or oversized input before it reaches the sandbox manager."""
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("data must be valid base64") from exc
        if len(decoded) > _MAX_TERMINAL_INPUT_BYTES:
            raise ValueError("decoded terminal input must be at most 65536 bytes")
        return value


class AgentTerminalSessionResizeRequest(BaseModel):
    """Resize an interactive PTY."""

    rows: int = Field(..., ge=2, le=200)
    cols: int = Field(..., ge=20, le=500)


class AgentTerminalSessionResponse(BaseModel):
    """Owner-safe metadata for one interactive terminal session."""

    id: str = Field(..., pattern=r"^term_[A-Za-z0-9_-]{1,80}$")
    shell: str = Field(..., min_length=1, max_length=4096)
    state: str = Field(..., min_length=1, max_length=32)
    cwd: str = Field(..., min_length=1, max_length=4096)
    rows: int = Field(..., ge=2, le=200)
    cols: int = Field(..., ge=20, le=500)
    last_seq: int = Field(..., ge=0)


# No profiling field: this model is also a nested list item and the reply of unmeasured
# routes. The measured routes add their block to the serialized body.


class AgentKeptSignInResponse(BaseModel):
    """Whether the sign-in just made in a chat's Terminal is now kept for the owner's chats."""

    kept: bool


class AgentTerminalSessionListResponse(BaseModel):
    """Interactive terminal sessions retained by one live workspace."""

    terminals: list[AgentTerminalSessionResponse] = Field(default_factory=list)
    #: The owning sandbox manager's per-workspace terminal limit.
    max_sessions: int
    max_input_bytes: int
    #: Added after serializing, on a measured list request only.
    profiling: AgentOperationProfilingFragment | None = None


class AgentGitChange(BaseModel):
    """One worktree status row."""

    code: str
    path: str
    repo: str | None = Field(None, exclude_if=lambda value: value is None)
    mount_path: str | None = Field(None, exclude_if=lambda value: value is None)


class AgentGitCommit(BaseModel):
    """One recent commit visible from the worktree."""

    sha: str
    short_sha: str
    subject: str
    author: str
    authored_at: str
    repo: str | None = Field(None, exclude_if=lambda value: value is None)
    mount_path: str | None = Field(None, exclude_if=lambda value: value is None)


class AgentGitLeftOut(BaseModel):
    """A path whose changes the patch cannot hold."""

    path: str = Field(description="A directory's ends with a slash.")
    reason: Literal[
        "unreadable", "no_commit", "no_repository", "too_slow", "no_access", "access_unconfirmed"
    ] = Field(
        description="unreadable: only the user that owns it may read it. no_commit: it is a "
        "repository of its own without a commit. no_repository: Git cannot compare the "
        "project's repository there, or its folder is gone. too_slow: the time to read the "
        "project's repositories ran out. no_access: GitHub no longer lets the owner work on the "
        "project's repository there. access_unconfirmed: GitHub could not say whether it does."
    )
    repo: str | None = Field(None, exclude_if=lambda value: value is None)
    mount_path: str | None = Field(None, exclude_if=lambda value: value is None)


class AgentGitRepositoryMetadata(BaseModel):
    """Per-repository metadata summary in a multi-repository Named Project workspace."""

    repo: str
    mount_path: str
    base_sha: str | None = None
    revision: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    branch: str = ""
    changes: list[AgentGitChange] = Field(default_factory=list)
    change_count: int = Field(0, ge=0)


class AgentGitRepositoryWorkspace(AgentGitRepositoryMetadata):
    """Per-repository status, unified diff and commits in a Named Project workspace."""

    patch: str = ""
    left_out: list[AgentGitLeftOut] = Field(default_factory=list)
    commits: list[AgentGitCommit] = Field(default_factory=list)


class _AgentGitWorkspaceState(BaseModel):
    """What both Git reads say about the live workspace."""

    available: bool
    revision: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    branch: str = ""
    changes: list[AgentGitChange] = Field(default_factory=list)
    change_count: int = Field(0, ge=0)


class AgentGitWorkspaceMetadataResponse(_AgentGitWorkspaceState):
    """Cheap status and revision data for invalidating an on-demand Git view."""

    changes_omitted: bool = Field(
        False,
        description="There are more changes than changes_limit: change_count counts them and "
        "changes is empty.",
    )
    too_large: bool = Field(
        False,
        description="The full Git view is known to pass its size limit. Answered only with "
        "changes_limit; false when that is not known.",
    )
    repositories: list[AgentGitRepositoryMetadata] | None = Field(
        None, exclude_if=lambda value: value is None
    )


class AgentGitWorkspaceResponse(_AgentGitWorkspaceState):
    """Live diff, status, and commit data from the retained workspace."""

    patch: str = ""
    left_out: list[AgentGitLeftOut] = Field(default_factory=list)
    commits: list[AgentGitCommit] = Field(default_factory=list)
    repositories: list[AgentGitRepositoryWorkspace] | None = Field(
        None, exclude_if=lambda value: value is None
    )
