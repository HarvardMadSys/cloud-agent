"""Worker claims, leases, retained sandbox lifecycle, and terminal outcomes."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
)

from cloud_agent.domain.execution_profiles import ExecutionProfile
from cloud_agent.schemas._host_reports import (
    WORKER_ID_MAX_CHARS,
    ReportedText,
    _HostCapability,
    _HostReportKey,
    _HostReportVersion,
    _HostVersionMenu,
)
from cloud_agent.schemas.attachments import (
    AttachmentView,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.file_restores import (
    EndedFileRestore,  # noqa: TC001 — Pydantic resolves annotations at runtime.
    HeardFileRestores,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.host_settings import (
    DEFAULT_RESIDENT_SLOTS,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DISK_MIB,
    DEFAULT_SANDBOX_MEMORY_LIMIT,
    DEFAULT_SANDBOX_STOP_TIMEOUT_S,
    MAX_RESIDENT_SLOTS,
    MAX_SANDBOX_DISK_MIB,
    MIN_RESIDENT_SLOTS,
)
from cloud_agent_shared.kept_logins import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    KeptLogin,
)
from cloud_agent_shared.model_connections import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    ModelConnectionAccess,
)
from cloud_agent_shared.plugins import (
    SandboxPlugin,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.sandbox_mcp import MAX_SANDBOX_MCP_SERVERS, SandboxMcpServer
from cloud_agent_shared.sandbox_restore import CheckpointRestore
from cloud_agent_shared.shared_protocol import ABANDON_DETAIL_MAX_CHARS
from cloud_agent_shared.ssh_access import (
    SshAccess,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.storable_fields import BIGINT_MAX, INTEGER_MAX, DbBigint, StorableName
from cloud_agent_shared.storable_text import storable_json

# Without this cap a worker could pick a lease that never expires, and its token
# would be neither self-revoking nor cancellable. 15 minutes is far above any
# legitimate gap between heartbeats.
MAX_LEASE_TTL_SECONDS = 900.0

#: Longer details are trimmed, not refused: a refused finish leaves the turn on its lease.
WORKER_FINISH_DETAIL_MAX_CHARS = 4000


class WorkerClaimAttestation(BaseModel):
    """Runtime evidence collected by this exact claiming runner replica."""

    sandbox_runtime: ReportedText | None = Field(None, max_length=128)
    sandbox_image_digest: ReportedText | None = Field(None, max_length=512)
    runtime_versions: dict[_HostReportKey, _HostReportVersion] = Field(
        default_factory=dict, max_length=64
    )
    #: Every version this replica's image holds, by runtime id; a stored selection is
    #: checked against it.
    runtime_versions_available: dict[_HostReportKey, _HostVersionMenu] = Field(
        default_factory=dict, max_length=64
    )
    #: Versions of in-image protocol helpers that are not Agent CLIs.
    helper_versions: dict[_HostReportKey, _HostReportVersion] = Field(
        default_factory=dict, max_length=64
    )
    runner_capabilities: list[_HostCapability] = Field(default_factory=list, max_length=64)
    sandbox_archive_settings_applied_revision: StrictInt | None = Field(None, ge=0, le=BIGINT_MAX)
    host_kernel: ReportedText | None = Field(None, max_length=256)
    guest_kernel: ReportedText | None = Field(None, max_length=256)
    #: The writable-layer quota a group this claim creates would get; 0 is none.
    sandbox_disk_limit_mib: StrictInt | None = Field(None, ge=0, le=MAX_SANDBOX_DISK_MIB)
    #: The host's storage or memory is below its reserve: it takes only turns of sandboxes it holds.
    storage_low: bool = False


class WorkerClaimRequest(BaseModel):
    """Worker request to claim the next queued job."""

    # Host identity comes only from the enrolled credential; anything else fails loudly.
    model_config = ConfigDict(extra="forbid")

    worker_id: StorableName = Field(
        ..., max_length=WORKER_ID_MAX_CHARS, description="Stable identifier of the claiming worker."
    )
    lease_ttl_seconds: float = Field(
        120.0,
        gt=0,
        le=MAX_LEASE_TTL_SECONDS,
        description="How long the lease is valid without a heartbeat.",
    )
    attestation: WorkerClaimAttestation = Field(
        ..., description="What this exact runner replica runs; required for every claim."
    )
    writes_records: bool = Field(
        False,
        description="The host tells of the turn in records. One that does not sends events.",
    )


#: The longest an idle host may park a wait.
MAX_WORK_WAIT_SECONDS = 30.0


class WorkerWaitRequest(BaseModel):
    """An idle host asking to be answered when there may be work to claim."""

    model_config = ConfigDict(extra="forbid")

    since: str | None = Field(
        None,
        max_length=64,
        description="The token from this host's previous wait, taken before its last claim.",
    )
    timeout_seconds: float = Field(
        5.0,
        gt=0,
        le=MAX_WORK_WAIT_SECONDS,
        description="How long to wait for a change before answering anyway.",
    )


class WorkerWaitResponse(BaseModel):
    """The token to pass back on the next wait; the host claims either way."""

    token: str
    environment: str | None = Field(
        None,
        max_length=64,
        description="The newest environment run no claim has taken; null when none waits.",
    )


class WorkerSandboxMember(BaseModel):
    """One native chat session inside a shared retained sandbox group."""

    thread_id: str
    native_session_id: str | None = None
    native_state: Literal["new", "ready", "fork_preparing", "lost"] = "new"
    context_status: Literal["new", "live", "restored", "lost"] = "new"
    activation_generation: int = 0
    process_generation: int = 0
    residency_generation: int = 0
    resident_state: Literal["stopped", "starting", "live", "restarting", "lost"] = "stopped"
    resident_slot_id: int | None = None
    active_attempt_id: int | None = None
    last_settled_job_id: str | None = None
    fork_anchor_job_id: str | None = None


class WorkerSandboxRestore(CheckpointRestore):
    """The checkpoint a claimed cold group is recreated from."""


class WorkerThreadSandbox(BaseModel):
    """The durable same-host container mapping carried with a claimed turn."""

    thread_id: str
    sandbox_id: str
    generation: int
    host: str
    container_id: str | None = None
    container_name: str
    runtime_id: str
    runtime_version: str | None = None
    sandbox_image_digest: str | None = None
    execution_profile: str
    memory_limit: str = DEFAULT_SANDBOX_MEMORY_LIMIT
    cpu_limit: str = DEFAULT_SANDBOX_CPU_LIMIT
    disk_limit_mib: int = Field(
        DEFAULT_SANDBOX_DISK_MIB, ge=0, le=MAX_SANDBOX_DISK_MIB, strict=True
    )
    stop_timeout_seconds: int = DEFAULT_SANDBOX_STOP_TIMEOUT_S
    state: Literal[
        "provisioning", "starting", "running", "stopping", "stopped", "lost", "cold", "restoring"
    ]
    context_status: Literal["new", "live", "restored", "lost"]
    activation_generation: int
    process_generation: int
    active_attempt_id: int | None = None
    last_settled_job_id: str | None = None
    native_session_id: str | None = None
    origin_thread_id: str | None = None
    resident_state: Literal["stopped", "starting", "live", "restarting", "lost"] = "stopped"
    residency_generation: int = 0
    resident_slot_id: int | None = None
    resident_slot_capacity: int = Field(8, ge=MIN_RESIDENT_SLOTS, le=MAX_RESIDENT_SLOTS)
    group_members: list[WorkerSandboxMember] = Field(default_factory=list)
    # Starts the control plane has fenced for this group.
    start_seq: int = Field(0, ge=0)
    # The checkpoint to recreate a cold group from, instead of an empty container.
    restore: WorkerSandboxRestore | None = None
    # Restores of the files asked for up to then came before this turn, in microseconds.
    restores_asked_until: int = Field(0, ge=0)
    # The end of one of them is not known.
    restores_unanswered: bool = False


class WorkerAttachmentListResponse(BaseModel):
    """Every upload in the claimed job's conversation, without the bytes."""

    attachments: list[AttachmentView] = Field(default_factory=list)


class WorkerAttachmentContentResponse(BaseModel):
    """One upload's bytes, base64 for the same reason the upload API is JSON."""

    id: int
    path: str
    content_type: str
    content_base64: str


class WorkerClaimRepository(BaseModel):
    """One bound repository in a Named Project conversation's frozen workspace snapshot."""

    repo: str
    mount_path: str
    base_sha: str | None = None
    clone_token: str | None = Field(
        None,
        repr=False,
        description="Read-only credential for this one repository. Never enters the sandbox.",
    )


class WorkerClaimResponse(BaseModel):
    """A claimed job plus the capability token scoped to this attempt."""

    #: The frozen ``BoundEnvironment``, without fields the runner refuses (``environment_payload``).
    environment: dict[str, Any] | None = Field(None, repr=False)
    #: An installation snapshot (``EnvironmentSnapshotRef``) a new workspace may start from.
    environment_snapshot: dict[str, Any] | None = None
    #: The sandbox group's whole SSH state, keys included.
    ssh_access: SshAccess | None = Field(None, repr=False)
    #: The model connection this turn runs on, key included.
    model_connection: ModelConnectionAccess | None = Field(None, repr=False)
    #: The owner's kept subscription sign-in, login file included, where there is one.
    kept_login: KeptLogin | None = Field(None, repr=False)

    #: Whether the turn's settlement imports the notes its CLI keeps in the sandbox.
    native_memory_import: bool = False
    #: Whether this control plane shows its owner a turn that waits for their sign-in. A host
    #: fails the turn at once without it, as the control plane of an earlier release expects.
    waits_for_sign_in: bool = False
    #: Whether this control plane reads the ``stage`` events of a turn's startup. A host sends none
    #: without it, since they would be kept as events that nobody can place.
    reads_stages: bool = False
    #: Uploads of the whole conversation, which a rebuilt sandbox restores; zero skips the fetch.
    thread_attachment_count: int = 0
    #: Uploads this turn added; a retained container already holds the earlier ones.
    turn_attachment_count: int = 0
    job_id: str
    thread_id: str
    parent_job_id: str | None = None
    turn_no: int = 1
    attempt_id: int
    attempt_no: int
    #: This and the next only for a host of the release before, which decides by them whether the
    #: turn is tried again.
    unserved_attempts: int = Field(
        0, description="Earlier attempts handed back because their sandbox manager was away."
    )
    unserved_seconds: float = Field(0.0, description="How long ago the first of them was.")
    #: Null for a temporary workspace: an empty one, with no clone or credential.
    repo: str | None
    base_sha: str | None = None
    #: Non-empty for a Named Project conversation: each bound repository under ``/workspace/<mount_path>``.
    repositories: list[WorkerClaimRepository] = Field(default_factory=list)
    task_prompt: str
    #: What the platform wrapped ``task_prompt`` in, by size and never by text.
    context_injections: list[dict[str, Any]] = Field(default_factory=list)
    #: Always null: the script is in ``environment``. A host still on an earlier commit gives
    #: back a turn whose claim lacks this key; remove it with the column of the same name.
    setup_script: str | None = None
    plugins: list[SandboxPlugin] = Field(default_factory=list)
    runtime: str
    model: str
    execution_profile: ExecutionProfile = ExecutionProfile.TRUSTED_V1
    #: Null is Auto.
    reasoning_effort: str | None = None
    #: The CLI version to put on the sandbox's PATH; null means the image default.
    runtime_version: str | None = Field(None, max_length=128)
    thread_sandbox: WorkerThreadSandbox | None = Field(
        None,
        description="The chat group's container; null only until its first claim reserves one.",
    )
    worker_token: str
    clone_token: str | None = Field(
        None, description="Read-only credential for this one repository. Never enters the sandbox."
    )
    mcp_bindings: list[str] = Field(
        default_factory=list,
        description="Aliases of the MCP connections this job may reach through the relay.",
    )
    sandbox_mcp_servers: list[SandboxMcpServer] = Field(
        default_factory=list,
        max_length=MAX_SANDBOX_MCP_SERVERS,
        description="MCP servers the owner chose to run inside the sandbox. They carry no secret.",
    )
    metadata: dict[str, Any] | None = None


class WorkerHeartbeatRequest(BaseModel):
    """Worker lease renewal."""

    lease_ttl_seconds: float = Field(120.0, gt=0, le=MAX_LEASE_TTL_SECONDS)


class WorkerHeartbeatResponse(BaseModel):
    """Lease renewal result, carrying any pending cancellation."""

    ok: bool
    state: str
    cancel_requested: bool


class WorkerTerminalSuspendRequest(BaseModel):
    """Protected workspace phase that requires every owner PTY to pause."""

    phase: Literal["workspace_preparing"]


class WorkerContinuityRequest(BaseModel):
    """How the native session continued: in its live process, or resumed in a new one."""

    # The schema CHECK admits exactly these.
    mode: Literal["hot", "warm_native"] | None = None
    context_status: Literal["new", "live", "restored", "lost"] | None = None


class WorkerEnvironmentSnapshotReport(BaseModel):
    """What a new workspace did with the installation snapshot it was handed."""

    snapshot_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    outcome: Literal[
        "used", "absent", "lockfiles_changed", "image_changed", "unavailable", "invalid"
    ]
    base_sha: str | None = Field(None, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class WorkerSandboxReserveRequest(BaseModel):
    """Reserve immutable Docker identity before a runner asks its host to create."""

    sandbox_id: StorableName = Field(..., min_length=1, max_length=256)
    container_name: StorableName = Field(..., min_length=1, max_length=253)
    runtime_id: StorableName = Field(..., min_length=1, max_length=128)
    runtime_version: StorableName | None = Field(None, max_length=128)
    sandbox_image_digest: StorableName | None = Field(None, max_length=512)
    execution_profile: ExecutionProfile
    host: StorableName = Field(..., min_length=1, max_length=253)
    resident_slot_capacity: int = Field(
        DEFAULT_RESIDENT_SLOTS, ge=MIN_RESIDENT_SLOTS, le=MAX_RESIDENT_SLOTS
    )
    memory_limit: StorableName = Field(DEFAULT_SANDBOX_MEMORY_LIMIT, min_length=1, max_length=32)
    cpu_limit: StorableName = Field(DEFAULT_SANDBOX_CPU_LIMIT, min_length=1, max_length=32)
    disk_limit_mib: int = Field(
        DEFAULT_SANDBOX_DISK_MIB, ge=0, le=MAX_SANDBOX_DISK_MIB, strict=True
    )
    stop_timeout_seconds: int = Field(DEFAULT_SANDBOX_STOP_TIMEOUT_S, ge=1, le=300)
    #: The image's claude-session-fork helper version, which native Fork asks of the group.
    fork_helper_version: StorableName | None = Field(None, max_length=32)


class WorkerSandboxRunningRequest(BaseModel):
    """Docker start result fenced by sandbox and activation generations."""

    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)
    container_id: StorableName = Field(..., min_length=1, max_length=256)
    context_status: Literal["new", "live", "restored"]


class WorkerSandboxResidencyRequest(BaseModel):
    """Establish or rotate the residency of a supervisor-owned member process."""

    sandbox_id: StorableName = Field(..., min_length=1, max_length=256)


class WorkerSandboxProcessRequest(BaseModel):
    """The latest CLI process generation proven by the host supervisor."""

    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)
    residency_generation: DbBigint = Field(..., ge=1)
    process_generation: DbBigint = Field(..., ge=1)


class WorkerSandboxAdmissionRequest(BaseModel):
    """Durably reserve this job before its prompt can reach Agent CLI stdin."""

    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)
    residency_generation: DbBigint = Field(..., ge=1)
    #: The restore point of the files before this turn, or why there is none. Neither is sent
    #: where an admin has restore points off.
    files_point: str | None = Field(None, pattern=r"^[0-9a-f]{16}$")
    files_point_reason: str | None = Field(None, pattern=r"^[a-z_]{1,64}$")
    #: Restores of these files that ended, in case their own answers were lost. Oldest first.
    files_restores: list[EndedFileRestore] = Field(default_factory=list, max_length=32)
    files_restores_heard: HeardFileRestores | None = None


def _trim_detail(value: str) -> str:
    if len(value) <= WORKER_FINISH_DETAIL_MAX_CHARS:
        return value
    return value[: WORKER_FINISH_DETAIL_MAX_CHARS - 1] + "\u2026"


#: What a turn ended with, for its owner to read.
_EndingDetail = Annotated[ReportedText, AfterValidator(_trim_detail)]


class WorkerSettledOutcome(BaseModel):
    """How the worker has decided that a turn ends, before its finish says the same."""

    state: Literal["succeeded", "failed", "cancelled"]
    detail: _EndingDetail | None = None


def _none_if_invalid(value: Any, read: ValidatorFunctionWrapHandler) -> Any:
    """Read an outcome, or leave it out: a refused settlement loses the chat its context."""
    try:
        return read(value)
    except ValidationError:
        return None


class WorkerSandboxSettleRequest(BaseModel):
    """A native context boundary that may safely begin the idle timeout."""

    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)
    residency_generation: DbBigint = Field(..., ge=1)
    context_status: Literal["new", "live", "restored"]
    native_session_id: StorableName | None = Field(None, max_length=512)
    base_sha: StorableName | None = Field(None, min_length=7, max_length=64)
    repository_bases: dict[StorableName, StorableName] | None = Field(None, max_length=10)
    idle_timeout_seconds: float = Field(1800.0, gt=0, le=7 * 24 * 60 * 60)
    #: The CLI kept no record of the turn's prompt, so the turn gets no native number.
    prompt_lost: bool = False
    outcome: Annotated[WorkerSettledOutcome | None, WrapValidator(_none_if_invalid)] = Field(
        None,
        description="How the turn ends if the lease expires before the finish. One that cannot be read is left out; without it, an expired lease fails the turn.",
    )

    @field_validator("repository_bases")
    @classmethod
    def _validate_repository_bases(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return None
        import re

        for repo, sha in value.items():
            if not repo or len(repo) > 200 or not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
                raise ValueError("invalid repository base SHA entry")
        return value

    @field_validator("native_session_id")
    @classmethod
    def normalize_native_session_id(cls, value: str | None) -> str | None:
        """Repeat the host's canonicalization at the API trust boundary."""
        if value is None:
            return None
        return value.strip() or None


class WorkerSandboxAbandonRequest(BaseModel):
    """Release a failed activation, explicitly marking ambiguous context LOST."""

    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)
    lost: bool
    interrupted: bool = Field(
        False,
        description="The agent can go on from its saved session, so the chat of an admitted turn is kept if that session is known. Without lost, the turn may not have been admitted.",
    )
    native_session_id: StorableName | None = Field(
        None,
        max_length=512,
        description="With interrupted, for a chat no turn of which has settled: the session its agent saved the prompt in.",
    )
    checkpoint_valid: bool | None = Field(
        None,
        description="Whether the stored checkpoint is what its record says, as far as a failed restore got.",
    )
    unused_start_seq: DbBigint | None = Field(
        None,
        ge=1,
        description="The reservation's start_seq when the sandbox manager was never asked to start anything under it.",
    )
    detail: ReportedText | None = Field(None, max_length=ABANDON_DETAIL_MAX_CHARS)
    idle_timeout_seconds: float = Field(1800.0, gt=0, le=7 * 24 * 60 * 60)


class WorkerSandboxForgetRequest(BaseModel):
    """The sandbox of a new chat for which its host never made a container."""

    sandbox_id: StorableName = Field(..., min_length=1, max_length=256)
    sandbox_generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=1)


class WorkerSandboxForgetResponse(BaseModel):
    """Whether the sandbox is off the record, so that any host may take the chat."""

    forgotten: bool


class WorkerStartFailedRequest(BaseModel):
    """A claimed turn that its host could not start."""

    reason: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Why the turn never started, as its release would say.",
    )


class WorkerStartFailedResponse(BaseModel):
    """What the host does with a turn that it could not start."""

    goes_back: bool = Field(
        ...,
        description="Whether it releases the turn to the queue. Otherwise it finishes it as failed.",
    )


class WorkerReleaseRequest(BaseModel):
    """A claimed turn handed back because it provably never began."""

    reason: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Why the turn never started. An admitted turn's release is refused.",
    )
    retry_after_seconds: float | None = Field(
        None,
        ge=30,
        le=600,
        allow_inf_nan=False,
        description="How long no host claims the turn again, from a host of the release before; null leaves it to the control plane.",
    )


class WorkerFinishRequest(BaseModel):
    """Terminal transition reported by a worker."""

    state: str = Field(..., description="succeeded|failed|cancelled")
    detail: _EndingDetail | None = Field(None)
    base_sha: str | None = Field(
        None,
        pattern=r"^[0-9a-fA-F]{7,64}$",
        description="The commit the agent worked from; recorded only if the job carries none.",
    )
    repository_bases: dict[StorableName, str] | None = Field(
        None,
        max_length=10,
        description="Per-repository starting commits resolved for a Named Project conversation.",
    )
    uploads: int | None = Field(
        None,
        ge=0,
        le=INTEGER_MAX,
        description="The number of the host's last upload of records, whether or not it arrived.",
    )

    @field_validator("repository_bases")
    @classmethod
    def _validate_finish_repository_bases(
        cls, value: dict[str, str] | None
    ) -> dict[str, str] | None:
        if value is None:
            return None
        import re

        for repo, sha in value.items():
            if not repo or len(repo) > 200 or not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
                raise ValueError("invalid repository base SHA entry")
        return value


class WorkerAckResponse(BaseModel):
    """Generic worker acknowledgement."""

    ok: bool
    state: str | None = None


class WorkerMeasurementRequest(BaseModel):
    """One finished measurement, opaque here: the route validates the record."""

    record: dict[str, Any]
    #: The experiment manifest the record is checked against.
    run: dict[str, Any] | None = None

    @field_validator("record", "run", mode="before")
    @classmethod
    def _storable(cls, value: Any) -> Any:
        """Replace the characters Postgres cannot store, as in a host's other reports."""
        return storable_json(value)


class WorkerMeasurementResponse(BaseModel):
    """What became of one measurement; a refused one must not be retried."""

    result: Literal["stored", "duplicate", "conflict", "run_conflict", "rejected"]
    measurement_id: str | None = None
    reason: str | None = None
