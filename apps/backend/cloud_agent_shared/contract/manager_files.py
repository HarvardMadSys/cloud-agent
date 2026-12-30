"""What the control plane asks a host's Sandbox Manager about the files of a chat's workspace.

Hosts are updated after the control plane. So a field that an older host does not send has a
default, and so does one that only some of the answers have.
"""

from __future__ import annotations

from typing import Any, Final

from pydantic import BaseModel, Field

from cloud_agent_shared.contract.call import (
    Bytes,
    Call,
    MeasuredFlag,
    MeasuredStages,
    MeasuredText,
    NoFields,
)
from cloud_agent_shared.contract.manager_workspaces import (
    COMMAND_REFUSALS,
    FILE_REFUSALS,
    OWNER_PLACES,
    RESTORE_REFUSALS,
)
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    SANDBOX_MANAGER_SETTING_KEYS,
    default_values,
)

#: The most of an answer with a workspace's content that its caller reads. A host keeps its own
#: answers under 24 MiB, which a misbehaving one need not.
MOST_CONTENT_BYTES: Final = 32 * 1024 * 1024
MAX_FILE_WRITE_BYTES: Final = (
    default_values(SANDBOX_MANAGER_SETTING_KEYS)["workspace_file_write_max_mib"] * 1024 * 1024
)
#: How long a Git read waits: the longest that an administrator may let one run on the host, and a
#: little more for its answer to arrive.
_GIT_READ_S: Final = HOST_SETTINGS_BY_KEY["workspace_command_timeout_s"].maximum + 10.0
#: What the workspace's history names a restore point.
RESTORE_POINT: Final = r"^[0-9a-f]{16}$"


class WorkspaceFileRequest(BaseModel):
    """One file of the workspace."""

    path: str = Field(..., min_length=1, max_length=4096)
    #: The chat's repositories (``repository_folders``) as a JSON list, if any is closed to the
    #: owner now. The host refuses a path that leads into a closed one.
    closed: str | None = Field(None, max_length=8192)


class WorkspacePathRequest(BaseModel):
    """One file or folder. The workspace's own folder is the empty path."""

    path: str = Field("", max_length=4096)
    #: Whether to open any file that a save would accept, and not only a preview's size.
    editing: bool = Field(False, exclude_if=lambda editing: not editing)
    closed: str | None = Field(None, max_length=8192)


class ArtifactImagesRequest(BaseModel):
    """The images of the workspace's artifacts folder."""

    #: Those saved from this Unix time on.
    since: float = Field(0.0, ge=0.0)
    closed: str | None = Field(None, max_length=8192)


class FileWriteRequest(BaseModel):
    """One bounded UTF-8 file replacement."""

    content: str = Field(..., max_length=MAX_FILE_WRITE_BYTES)


class RestoreRequest(BaseModel):
    """One restore of the files, which a repeat of the request must not do again."""

    request_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")
    #: When the control plane first recorded it, in microseconds. The host refuses it once a later
    #: run or restore came first.
    asked_at: int = Field(..., ge=1)


class GitRequest(BaseModel):
    """The state of the workspace's repositories, against the commits that their chat began from."""

    #: Whether a revision and the changed paths are enough.
    metadata: bool = Field(False, exclude_if=lambda metadata: not metadata)
    base_sha: str | None = Field(None, max_length=64)
    #: A project's repositories as a JSON list, each with its folder and its own commit, and why it
    #: is closed to the owner if it is.
    mounts: str | None = Field(None, max_length=8192)
    #: If there are more changes, they are counted and not listed. It applies to ``metadata`` alone.
    changes_limit: int | None = Field(None, ge=0, le=10_000)


class GitFileRequest(BaseModel):
    """One file as the commit has it that the changes are measured from."""

    path: str = Field(..., min_length=1, max_length=4096)
    base_sha: str | None = Field(None, max_length=64)
    mounts: str | None = Field(None, max_length=8192)


class FolderEntry(BaseModel):
    """What a folder's listing says of one name in it."""

    name: str
    path: str
    kind: str
    size: int | None = None
    binary: bool = False
    truncated: bool = False
    status: str | None = None
    omitted_reason: str | None = None


class FileView(BaseModel):
    """A folder's entries, or a file with as much of its content as its request allows."""

    path: str
    kind: str
    entries: list[FolderEntry] | None = None
    content: str | None = None
    content_base64: str | None = None
    media_type: str | None = None
    size: int | None = None
    binary: bool = False
    truncated: bool = False
    writable: bool = False
    source: str = "workspace"
    #: Why there is no content.
    omitted_reason: str | None = None
    #: What the host measured, for a request whose measurement selects it.
    profiling_call_id: MeasuredText = None
    profiling_recorded: MeasuredFlag = False
    profiling_operation: MeasuredText = None
    profiling_truncated: MeasuredFlag = False
    stages: MeasuredStages = Field(default_factory=list)


class BaseFile(BaseModel):
    """One file as a commit has it; without content if it is over the host's limit."""

    path: str
    kind: str
    size: int
    omitted_reason: str | None = None
    content_base64: str | None = None


class ArtifactImage(BaseModel):
    """One image under the workspace's artifacts folder."""

    path: str
    size: int
    #: Unix time.
    modified_at: float


class ArtifactImages(BaseModel):
    """The images of the artifacts folder, the newest first."""

    images: list[ArtifactImage]
    #: Whether some were left out.
    truncated: bool = False


class ChangedFiles(BaseModel):
    """How many files something happens to, and the names of the first of them."""

    count: int = 0
    paths: list[str] = Field(default_factory=list)


class RestoreComparison(BaseModel):
    """What a restore would change now, or the ``error`` that prevents it."""

    error: str | None = None
    #: The file or folder that the error is about.
    path: str | None = None
    #: The state from before an earlier restore, if the error is that this one stopped half way.
    before: str | None = None
    returns: ChangedFiles = Field(default_factory=ChangedFiles)
    changes: ChangedFiles = Field(default_factory=ChangedFiles)
    goes: ChangedFiles = Field(default_factory=ChangedFiles)
    left_alone: ChangedFiles = Field(default_factory=ChangedFiles)
    #: What the program on the host says of its own run, here and below. No caller reads it.
    finished_restore: dict[str, Any] | None = None
    interrupted_restore: str | None = None
    restarted: bool = False


class EndedRestore(BaseModel):
    """What became of one of the last restores."""

    id: str
    #: The state that it replaced, while that is still saved.
    before: str | None = None
    #: Why it stopped half way.
    error: str | None = None
    returns: ChangedFiles = Field(default_factory=ChangedFiles)
    changes: ChangedFiles = Field(default_factory=ChangedFiles)
    goes: ChangedFiles = Field(default_factory=ChangedFiles)
    left_alone: ChangedFiles = Field(default_factory=ChangedFiles)
    #: The files that something went on writing to.
    unequal: list[str] = Field(default_factory=list)


class HeardRestores(BaseModel):
    """The time that a host's list of ended restores covers, in microseconds of ``asked_at``."""

    since: int
    until: int


class RestoreOutcome(BaseModel):
    """What a restore did. With an ``error`` and no ``before`` it did nothing."""

    error: str | None = None
    path: str | None = None
    #: The state that it replaced. A restore of that one reverses it.
    before: str | None = None
    #: The state that it left.
    now: str | None = None
    #: The request had been done before, and this is what it did then.
    repeated: bool = False
    unequal: list[str] = Field(default_factory=list)
    #: The files whose earlier content could not be saved.
    unkept: list[str] = Field(default_factory=list)
    returns: ChangedFiles = Field(default_factory=ChangedFiles)
    changes: ChangedFiles = Field(default_factory=ChangedFiles)
    goes: ChangedFiles = Field(default_factory=ChangedFiles)
    left_alone: ChangedFiles = Field(default_factory=ChangedFiles)
    #: The ones before it, whose requests may never have been answered.
    ended_restores: list[EndedRestore] = Field(default_factory=list)
    heard: HeardRestores | None = None
    finished_restore: dict[str, Any] | None = None
    interrupted_restore: str | None = None
    restarted: bool = False


class GitChange(BaseModel):
    """One line of a worktree's status."""

    code: str
    path: str
    #: Here and below, only in the view of a project's repositories.
    repo: str | None = None
    mount_path: str | None = None


class GitLeftOut(BaseModel):
    """A path whose changes the patch cannot hold, and why."""

    reason: str
    path: str
    repo: str | None = None
    mount_path: str | None = None


class GitCommit(BaseModel):
    """One of the latest commits."""

    sha: str
    short_sha: str
    subject: str
    author: str
    authored_at: str
    repo: str | None = None
    mount_path: str | None = None


class GitRepository(BaseModel):
    """One of a project's repositories."""

    repo: str
    mount_path: str
    base_sha: str | None = None
    revision: str
    branch: str = ""
    changes: list[GitChange] = Field(default_factory=list)
    change_count: int = 0
    patch: str = ""
    left_out: list[GitLeftOut] = Field(default_factory=list)
    commits: list[GitCommit] = Field(default_factory=list)


class GitView(BaseModel):
    """The changes of a workspace since the commit that its chat began from."""

    available: bool
    revision: str | None = None
    branch: str = ""
    changes: list[GitChange] = Field(default_factory=list)
    change_count: int = 0
    #: These three are not in the answer to a request for ``metadata``.
    patch: str = ""
    left_out: list[GitLeftOut] = Field(default_factory=list)
    commits: list[GitCommit] = Field(default_factory=list)
    #: Of a project's workspace: what each of them has.
    repositories: list[GitRepository] | None = None
    #: These two are in the answer to a request with ``changes_limit``: whether there are more
    #: changes than that, and whether the full view is known to pass its size limit.
    changes_omitted: bool = False
    too_large: bool = False


OPEN_PATH: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/files",
    request=WorkspacePathRequest,
    answer=FileView,
    refusals=FILE_REFUSALS,
    timeout_s=30,
    may_start=True,
    places=OWNER_PLACES,
    largest_answer=MOST_CONTENT_BYTES,
    repeatable=True,
)
OPEN_IMAGE: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/files/image",
    request=WorkspaceFileRequest,
    answer=FileView,
    refusals=FILE_REFUSALS,
    timeout_s=30,
    may_start=True,
    places=OWNER_PLACES,
    largest_answer=MOST_CONTENT_BYTES,
    repeatable=True,
)
READ_BYTES: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/files/bytes",
    request=WorkspaceFileRequest,
    answer=FileView,
    refusals=FILE_REFUSALS,
    timeout_s=30,
    may_start=True,
    places=OWNER_PLACES,
    largest_answer=MOST_CONTENT_BYTES,
    repeatable=True,
)
LIST_IMAGES: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/artifacts/images",
    request=ArtifactImagesRequest,
    answer=ArtifactImages,
    refusals=FILE_REFUSALS,
    timeout_s=30,
    may_start=True,
    places=OWNER_PLACES,
    repeatable=True,
)
SAVE_FILE: Final = Call(
    "PUT",
    "/workspaces/{workspace_id}/files",
    request=FileWriteRequest,
    in_query=WorkspaceFileRequest,
    answer=FileView,
    refusals=FILE_REFUSALS,
    timeout_s=30,
    may_start=True,
    places=OWNER_PLACES,
    largest_answer=MOST_CONTENT_BYTES,
    # The file can have changed again since.
    repeatable=False,
)
COMPARE_FILES: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/history/{point}",
    request=NoFields,
    answer=RestoreComparison,
    refusals=RESTORE_REFUSALS,
    # It waits for one that runs already, up to 50 s, and may itself take 45.
    timeout_s=110,
    may_start=True,
    places=OWNER_PLACES,
    repeatable=True,
)
RESTORE_FILES: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/history/{point}/restore",
    request=RestoreRequest,
    answer=RestoreOutcome,
    refusals=RESTORE_REFUSALS,
    # It waits for requests and a capture to end, and then replaces files however large.
    timeout_s=1200,
    may_start=True,
    places=OWNER_PLACES,
    # The host knows the request by its id, and answers with what the first one did.
    repeatable=True,
)
READ_GIT: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/git",
    request=GitRequest,
    answer=GitView,
    refusals=COMMAND_REFUSALS,
    timeout_s=_GIT_READ_S,
    may_start=True,
    largest_answer=MOST_CONTENT_BYTES,
    repeatable=True,
)
READ_BASE_FILE: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/git/file",
    request=GitFileRequest,
    answer=BaseFile,
    refusals=COMMAND_REFUSALS,
    timeout_s=_GIT_READ_S,
    may_start=True,
    largest_answer=MOST_CONTENT_BYTES,
    repeatable=True,
)
DOWNLOAD_WORKSPACE: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/archive",
    request=NoFields,
    # A gzipped tar, sent once it is complete.
    answer=Bytes,
    refusals=COMMAND_REFUSALS,
    # The host has a deadline of its own.
    timeout_s=None,
    may_start=True,
    repeatable=True,
)
