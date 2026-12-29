"""Request bodies the Sandbox Manager validates, shared with the runner's client."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator

from cloud_agent_host.archive.sandbox_archive_presigned import (
    MAX_SIGNED_EXPIRES_S,
    MAX_SIGNED_OPERATIONS,
)
from cloud_agent_host.member_setup.history_program import RESTORE_POINT

# Pydantic resolves the field types at runtime.
from cloud_agent_host.resident_launch_config import SharedResidentLaunchConfig  # noqa: TC001
from cloud_agent_shared.environment import BoundEnvironment  # noqa: TC001
from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef  # noqa: TC001
from cloud_agent_shared.host_settings import SANDBOX_MANAGER_SETTING_KEYS, default_values
from cloud_agent_shared.kept_logins import DIGEST_PATTERN
from cloud_agent_shared.sandbox_archive_settings import (
    MAX_DELETION_ARCHIVE_BYTES,
    MAX_MULTIPART_PARTS,
)
from cloud_agent_shared.sandbox_manager_wire import SharedGroupIdentity
from cloud_agent_shared.sandbox_restore import CheckpointRestore
from cloud_agent_shared.ssh_access import SshAccess  # noqa: TC001

MAX_FILE_WRITE_BYTES = (
    default_values(SANDBOX_MANAGER_SETTING_KEYS)["workspace_file_write_max_mib"] * 1024 * 1024
)


class SshAccessRequest(BaseModel):
    """A group's whole SSH state, sent by the runner or the control plane."""

    model_config = ConfigDict(extra="forbid")
    access: SshAccess = Field(repr=False)
    #: The workspace's own turn starts with this state, so its member's keys are written. Only
    #: the runner, which masks exactly those keys, says so; a push can only take access away.
    starting: bool = False


class EnvironmentPrepareRequest(BaseModel):
    """Immutable binding supplied only by an authenticated control plane."""

    model_config = ConfigDict(extra="forbid")
    environment: BoundEnvironment = Field(repr=False)
    activation_owner: str | None = Field(None, max_length=128)


class FileWriteRequest(BaseModel):
    """One bounded UTF-8 file replacement."""

    content: str = Field(..., max_length=MAX_FILE_WRITE_BYTES)


class RestoreRequest(BaseModel):
    """One restore of the files, which a repeat of the request must not do again."""

    request_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")
    #: When the control plane first recorded it, in microseconds.
    asked_at: int = Field(..., ge=1)


class TerminalSignIn(BaseModel):
    """The member whose own agent CLI a sign-in terminal runs its login command for.

    The terminal runs nothing else: no shell, no environment, no credential.
    """

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    runtime_version: str | None = Field(None, max_length=128)
    slot_id: int = Field(..., ge=0, le=127)
    thread_id: str = Field(..., min_length=1, max_length=128)
    #: Whether the deployment keeps this agent's sign-ins across the owner's chats.
    keep: bool = False


class EphemeralSignInCreateRequest(BaseModel):
    """Start one disposable pre-task sign-in container for a kept-login agent."""

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    runtime_version: str | None = Field(None, max_length=128)
    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)


class TerminalCreateRequest(BaseModel):
    """Dimensions and fixed environment for one interactive terminal."""

    model_config = ConfigDict(extra="forbid")
    environment: BoundEnvironment | None = Field(None, repr=False)
    action_id: str | None = Field(None, max_length=80)
    run_id: str | None = Field(None, max_length=80)
    #: A member's sign-in, instead of a shell or an action.
    sign_in: TerminalSignIn | None = None

    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)


class TerminalInputRequest(BaseModel):
    """One bounded base64-encoded terminal input chunk."""

    data: str = Field(..., min_length=1, max_length=88_000)


class TerminalResizeRequest(BaseModel):
    """A validated PTY window size."""

    rows: int = Field(..., ge=2, le=200)
    cols: int = Field(..., ge=20, le=500)


class TerminalCoordinationRequest(BaseModel):
    """The turn owning one suspension token, so fork siblings never thaw each other's."""

    job_id: str = Field(..., min_length=1, max_length=128)


class SharedLeaseRequest(BaseModel):
    """Receipt for one shared member activation mutation."""

    token: str = Field(..., min_length=1, max_length=512)


class SharedRestorePointRequest(SharedLeaseRequest):
    """A run about to send its prompt asks for the state its files are in."""

    #: The run itself wrote to the workspace while it prepared.
    changed: bool = False
    most_points: int = Field(..., ge=1, le=100)
    #: Restores asked for up to then came before this run, in microseconds of the control plane's
    #: clock.
    asked_until: int = Field(0, ge=0)
    #: The control plane still waits for the end of one of them.
    unanswered: bool = False


class SharedStopTurnRequest(BaseModel):
    """The control plane's Stop for the turn of the attempt ``owner`` (``attempt:<id>``)."""

    owner: str = Field(..., min_length=1, max_length=128)


class SharedInputRequest(BaseModel):
    """The control plane's message for one member's running turn.

    A member now leased to anyone but ``owner`` (``attempt:<id>``) does not take it.
    """

    owner: str = Field(..., min_length=1, max_length=128)
    message_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=100_000)


class SharedResidencyLostRequest(BaseModel):
    """Control-plane rejection of one exact member residency generation."""

    generation: int = Field(..., ge=1)


class SharedQuestionAnswerRequest(BaseModel):
    """A bounded native-question reply for one exact activation owner."""

    owner: str = Field(..., min_length=1, max_length=128)
    request_id: str = Field(..., min_length=1, max_length=128)
    answers: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[list[Annotated[str, Field(max_length=10_000)]], Field(max_length=20)],
    ] = Field(default_factory=dict, max_length=10)
    reject: bool = False


class SharedAbandonRequest(SharedLeaseRequest):
    """Release a failed local admission without claiming a settled context."""

    lost: bool = False
    #: The run that was cut short in a chat that goes on: the sandbox's checkpoints hold it.
    interrupted_job_id: str | None = None


class SharedIdleStopRequest(BaseModel):
    """Durable control-plane fence authorizing one shared-container stop."""

    generation: int = Field(..., ge=1)
    # Zero names a container that only a file or terminal wake has started.
    activation_generation: int = Field(..., ge=0)
    reason: Literal["idle", "full", "orphaned_attempt", "lost"] = "idle"
    member_activation_generations: (
        dict[Annotated[str, Field(min_length=1, max_length=256)], Annotated[int, Field(ge=0)]]
        | None
    ) = Field(None, max_length=128)

    @model_validator(mode="after")
    def zero_activation_requires_group_stop_scope(self) -> SharedIdleStopRequest:
        """Refuse a generation-zero stop unless it is a fenced group-level orphan/lost stop."""
        if self.activation_generation == 0 and (
            self.reason not in {"orphaned_attempt", "lost"}
            or self.member_activation_generations is None
        ):
            raise ValueError("generation zero requires a fenced group-level orphan/lost stop")
        return self


class SandboxArchivePrepareRequest(BaseModel):
    """Exact stopped identity and immutable S3 object for one admin deletion."""

    request_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)
    expected_container_id: str = Field(..., min_length=1, max_length=256)
    archive_key: str = Field(..., min_length=1, max_length=1024)


class SandboxArchiveDiscardRequest(BaseModel):
    """Exact stopped identity for a deletion that does not upload an archive."""

    request_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)
    # Lets the sandbox manager prove an already-absent target.
    sandbox_id: str = Field(..., min_length=1, max_length=256)
    expected_container_id: str = Field(..., min_length=1, max_length=256)


class SandboxAbsentDiscardRequest(BaseModel):
    """A deletion of a sandbox that never recorded a container."""

    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(..., min_length=1, max_length=128)
    sandbox_id: str = Field(..., min_length=1, max_length=256)
    generation: int = Field(..., ge=1)


class SandboxArchiveCommitRequest(SandboxArchivePrepareRequest):
    """Prepared receipt independently verified by the trusted control plane."""

    sha256: str = Field(..., pattern="^[0-9a-f]{64}$")
    size_bytes: int = Field(..., gt=0, le=MAX_DELETION_ARCHIVE_BYTES)


class SandboxArchivePartRequest(BaseModel):
    """One part's presigned request, bound to the part's length and SHA-256."""

    number: int = Field(..., ge=1, le=MAX_MULTIPART_PARTS)
    url: str = Field(..., min_length=1, max_length=16384)
    headers: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[str, Field(max_length=2048)],
    ] = Field(..., min_length=2, max_length=2)
    expires_in: int = Field(..., ge=1, le=MAX_SIGNED_EXPIRES_S)


class SandboxArchiveUploadRequest(SandboxArchiveCommitRequest):
    """Some of an archive's parts to send, with no S3 credential on the host."""

    upload_id: str = Field(..., min_length=1, max_length=1024)
    parts: list[SandboxArchivePartRequest] = Field(
        ..., min_length=1, max_length=MAX_SIGNED_OPERATIONS
    )


class SharedSandboxRestoreRequest(CheckpointRestore):
    """The control plane's record of a moved group's checkpoint."""


class SharedSandboxIdentityRequest(SharedGroupIdentity):
    """Immutable group identity plus its current member manifest."""

    #: The checkpoint a moved group is recreated from, only while it is restoring.
    restore: SharedSandboxRestoreRequest | None = None


class SharedSandboxAcquireRequest(SharedSandboxIdentityRequest):
    """Lease one member while preserving sibling concurrency."""

    owner: str = Field(..., min_length=1, max_length=256)
    activation_generation: int = Field(..., ge=1)
    has_settled_context: bool = False
    #: An installation snapshot a new group may start from.
    environment_snapshot: EnvironmentSnapshotRef | None = None
    #: The most this request may wait at conflicts, across every wait it meets: what is left of
    #: the caller's own budget. Absent, each wait keeps its own 30 seconds.
    conflict_wait_s: float | None = Field(None, ge=0, allow_inf_nan=False)
    #: The caller's measurement selection. Deliberately unvalidated: a malformed one must never
    #: reject the business call with 422.
    profiling: Any = None


class EnvironmentSnapshotCaptureRequest(BaseModel):
    """Save one stopped environment run's container as an installation snapshot."""

    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(..., min_length=1, max_length=128)
    lease_generation: int = Field(..., ge=1)
    container_id: str = Field(..., min_length=1, max_length=256)
    sandbox_image_digest: str | None = Field(None, max_length=512)
    owner: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    snapshot_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")


class EnvironmentSnapshotDeletion(BaseModel):
    """One snapshot the control plane retired: its object, if stored, and local image."""

    model_config = ConfigDict(extra="forbid")
    snapshot_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")
    owner: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    object_key: str | None = Field(None, max_length=1024)
    version_id: str | None = Field(None, max_length=1024)


class EnvironmentSnapshotDeleteRequest(BaseModel):
    """Snapshots to delete from the bucket and from this host's images."""

    model_config = ConfigDict(extra="forbid")
    snapshots: list[EnvironmentSnapshotDeletion] = Field(..., max_length=100)


class SharedResidentLaunchRequest(SharedLeaseRequest):
    """Lease fence plus resident launch configuration."""

    launch: SharedResidentLaunchConfig
    #: A runner's probe: reuse the live process or refuse, never open one.
    borrow_only: bool = False
    #: Unvalidated, as ``SharedSandboxAcquireRequest.profiling`` is.
    profiling: Any = None


class SharedTurnRequest(SharedLeaseRequest):
    """One prompt delivered to an already-owned resident process."""

    prompt: str = Field(..., min_length=1, max_length=2_000_000)
    #: ``ClaimedJob.prompt_lead``.
    prompt_lead: tuple[NonNegativeInt, NonNegativeInt] = (0, 0)
    model: str = Field(..., min_length=1, max_length=256)
    reasoning_effort: str | None = Field(None, max_length=64)


class SharedKeptLoginRequest(SharedLeaseRequest):
    """Copy a member's changed login out, or make ``mark`` its marker in place of ``over``."""

    mark: str | None = Field(None, pattern=DIGEST_PATTERN)
    over: str = Field("", pattern=r"^((new)?[0-9a-f]{64})?$")


class SharedNewSignInRequest(BaseModel):
    """Take the sign-in the owner just made in a chat's Terminal."""

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    slot_id: int = Field(..., ge=0, le=127)


class SharedNativeMemoriesRequest(SharedLeaseRequest):
    """Read the notes a leased member's CLI keeps in the sandbox, between its turns."""


class SharedSettleRequest(SharedLeaseRequest):
    """One member's successful native turn boundary."""

    job_id: str = Field(..., min_length=1, max_length=256)
    context_status: Literal["new", "live", "restored"]


class SharedForkCopy(BaseModel):
    """The sandbox of its own that a Fork gives the new chat (``workspace_copy.CopyRequest``)."""

    sandbox_id: str = Field(..., min_length=1, max_length=256)
    start_seq: int = Field(..., ge=0)
    point: str | None = Field(None, pattern=RESTORE_POINT)


class SharedForkPrompt(BaseModel):
    """The prompt of the turn to fork at (``cloud_agent_shared.fork_prompt.ForkPrompt``)."""

    length: int = Field(..., ge=1)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    nth: int = Field(..., ge=1)
    of: int = Field(..., ge=1)
    interrupted_to: int = Field(..., ge=0)
    interrupted_after: int = Field(..., ge=0)


class SharedForkRequest(SharedSandboxIdentityRequest):
    """Prompt-free fork-only request for one member of a shared sandbox."""

    operation_id: str = Field(..., min_length=1, max_length=256)
    source_native_session_id: str = Field(..., min_length=1, max_length=512)
    source_native_turn_no: int = Field(..., ge=1, le=100_000)
    #: The highest number of a turn of the source. Absent from an older control plane.
    latest_native_turn_no: int | None = Field(None, ge=1)
    #: How many interrupted turns have a number up to the source turn's, and how many a higher one.
    interrupted_to: int = Field(0, ge=0)
    interrupted_after: int = Field(0, ge=0)
    #: Sent for Claude Code alone, whose history is searched for it.
    prompt: SharedForkPrompt | None = None
    target_thread_id: str = Field(..., min_length=1, max_length=256)
    target_slot_id: int = Field(..., ge=0, le=127)
    source_launch: SharedResidentLaunchConfig
    target_launch: SharedResidentLaunchConfig
    #: Absent for a new chat in the source's own sandbox.
    copy_to: SharedForkCopy | None = None


class SharedForkEndRequest(BaseModel):
    """One failed Fork of a member, and the child it was to make."""

    operation_id: str = Field(..., min_length=1, max_length=256)
    target_thread_id: str = Field(..., min_length=1, max_length=256)


class SharedInitialArchiveRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation whose prepared workspace becomes the baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
    base_sha: str = Field(..., min_length=7, max_length=64)


class SharedInitialArchiveStatusRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation checking for a crash-committed baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
