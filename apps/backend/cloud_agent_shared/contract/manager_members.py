"""What a host's runner asks its Sandbox Manager to do for one member of a shared sandbox."""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, Field, model_validator

from cloud_agent_shared.contract.call import (
    INVALID,
    UNAVAILABLE,
    Call,
    Done,
    Facts,
    Refusal,
)
from cloud_agent_shared.kept_logins import DIGEST_PATTERN
from cloud_agent_shared.sandbox_manager_wire import (  # noqa: TC001 — Pydantic resolves the types.
    ContextStatus,
    ResidentState,
)


class ContainerChange(Facts):
    """What a refused acquire had done to the group's container by then; no other call says it.

    A repeat finds that container, and would report only ``reuse``.
    """

    container_action: Literal["create", "start", "reuse", "none"] | None = Field(
        None, alias="X-Sandbox-Container-Action"
    )


#: An operation in progress holds the group, and ends by itself: ask again.
TRANSITION: Final = Refusal("transition", 409, ContainerChange)
#: Another owner uses the member, or the group. It lasts until someone acts.
BUSY: Final = Refusal("busy", 409, ContainerChange)
#: The group changed while the request worked: ask again.
CHANGED: Final = Refusal("changed", 409, ContainerChange)
#: The request carries a stale lease or fence.
LEASE_LOST: Final = Refusal("lease_lost", 409, ContainerChange)
#: The manager restarted since it gave out the lease, and did nothing for the request.
ACTIVATION_UNKNOWN: Final = Refusal("activation_unknown", 409, ContainerChange)
#: The group's final archive waits for the disk to have room.
DISK_FULL: Final = Refusal("disk_full", 409, ContainerChange)
CONFLICTS: Final = (TRANSITION, BUSY, CHANGED, LEASE_LOST, ACTIVATION_UNKNOWN, DISK_FULL)
#: The chat's sandbox or its agent's session does not exist any more.
GONE: Final = Refusal("gone", 410)
#: The host holds no sandbox of the chat, at least until the control plane registers its group.
WORKSPACE_MISSING: Final = Refusal("workspace_missing", 404)
#: The host has a container of the sandbox, or may still make one.
SANDBOX_MADE: Final = Refusal("sandbox_made", 409)

_STEP_REFUSALS: Final = (*CONFLICTS, GONE, UNAVAILABLE)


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


class SharedResidencyLostRequest(BaseModel):
    """Control-plane rejection of one exact member residency generation."""

    generation: int = Field(..., ge=1)


class SharedAbandonRequest(SharedLeaseRequest):
    """Release a failed local admission without claiming a settled context."""

    lost: bool = False
    #: The run that was cut short in a chat that goes on: the sandbox's checkpoints hold it.
    interrupted_job_id: str | None = None


class SharedSuspensionRequest(SharedLeaseRequest):
    """The turn whose workspace is being prepared, and the lease it is prepared under."""

    job_id: str = Field(..., min_length=1, max_length=256)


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


class SharedKeptLoginRequest(SharedLeaseRequest):
    """Copy a member's changed login out, or make ``mark`` its marker in place of ``over``."""

    mark: str | None = Field(None, pattern=DIGEST_PATTERN)
    over: str = Field("", pattern=r"^((new)?[0-9a-f]{64})?$")


class SharedNativeMemoriesRequest(SharedLeaseRequest):
    """Read the notes a leased member's CLI keeps in the sandbox, between its turns."""


class SharedSettleRequest(SharedLeaseRequest):
    """One member's successful native turn boundary."""

    job_id: str = Field(..., min_length=1, max_length=256)
    context_status: Literal["new", "live", "restored"]


class SharedUnusedRequest(BaseModel):
    """The sandbox that a new chat's turn could not get."""

    sandbox_id: str = Field(..., min_length=1, max_length=256)


class MemberState(BaseModel):
    """One member and its group, as the manager holds them (its ``SharedSessionDescriptor``).

    Every field may be required, since the runner and the manager of a host are always one build:
    ``deploy/host/sandbox_host.sh`` stops the runner and every turn before it replaces the manager.
    """

    thread_id: str
    origin_thread_id: str
    sandbox_id: str
    generation: int
    container_id: str
    container_name: str
    docker_status: str
    running: bool
    group_busy: bool
    busy: bool
    terminal_count: int
    operation_count: int
    snapshotting: bool
    activation_generation: int
    process_generation: int
    residency_generation: int
    resident_state: ResidentState
    resident_slot_id: int
    last_settled_job_id: str | None
    native_session_id: str | None
    idle_deadline_monotonic: float | None
    context_status: ContextStatus
    resident_action: str
    stages: list[dict[str, Any]]
    profiling_call_id: str | None
    profiling_recorded: bool
    profiling_truncated: bool
    lifecycle_pending: bool
    archive_request_id: str | None


class SignInWait(BaseModel):
    """What a turn that waits for its owner's sign-in looks for."""

    #: The sign-ins that the member's terminals finished.
    sign_ins: int
    #: Whether the owner stopped the turn.
    stopped: bool


class PointBeforeRun(BaseModel):
    """The state that puts the files back to before a run, or why there is none."""

    point: str | None
    reason: str | None
    #: The restores that ended, and the time that they cover, for a run that asked for them.
    restores: list[dict[str, Any]] = Field(default_factory=list)
    heard: dict[str, int] | None = None


class ChangedLogin(BaseModel):
    """A member's login if it changed since its marker: the owner's credential."""

    changed: bool
    #: The file, in base64.
    content: str | None = Field(None, repr=False)
    digest: str | None = None
    #: The digest of the copy it changed from.
    base: str | None = None
    signed_in_at: int | None = None
    #: The marker that the chat holds now.
    marker: str | None = None


class NativeNote(BaseModel):
    """One note that a CLI keeps, by its file's name."""

    name: str
    content: str = Field(..., repr=False)


class NativeNotes(BaseModel):
    """The notes that a member's CLI keeps in the sandbox."""

    notes: list[NativeNote]


class SettledSession(BaseModel):
    """The part of :class:`MemberState` that the runner needs once a turn is settled."""

    native_session_id: str | None


SETTLE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/settle",
    request=SharedSettleRequest,
    answer=MemberState,
    refusals=(*_STEP_REFUSALS, INVALID),
    timeout_s=10,
    # The manager keeps the receipt of a member's last settlement, and gives it again.
    repeatable=True,
)
ABANDON: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/abandon",
    request=SharedAbandonRequest,
    answer=MemberState,
    refusals=_STEP_REFUSALS,
    timeout_s=180,
    # The first one ends the lease, so a second is refused.
    repeatable=False,
)
#: Freezes the terminals of the member's whole group, until the turn resumes them or is over.
SUSPEND_UNDER_LEASE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/suspend-terminals",
    request=SharedSuspensionRequest,
    answer=Done,
    refusals=_STEP_REFUSALS,
    timeout_s=60,
    repeatable=False,
)
#: Ends that turn's suspension. The terminals go on once no other turn of the group holds them.
RESUME_UNDER_LEASE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/resume-terminals",
    request=SharedSuspensionRequest,
    answer=Done,
    refusals=_STEP_REFUSALS,
    timeout_s=60,
    repeatable=False,
)
INTERRUPT: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/interrupt",
    request=SharedLeaseRequest,
    answer=Done,
    refusals=_STEP_REFUSALS,
    timeout_s=180,
    repeatable=True,
)
SIGN_IN_WAIT: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/sign-in-wait",
    request=SharedLeaseRequest,
    answer=SignInWait,
    refusals=_STEP_REFUSALS,
    timeout_s=10,
    repeatable=True,
)
FORGET_INSTALLATION: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/forget-installation",
    request=SharedLeaseRequest,
    answer=Done,
    refusals=_STEP_REFUSALS,
    timeout_s=180,
    repeatable=False,
)
POINT_BEFORE_RUN: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/restore-point",
    request=SharedRestorePointRequest,
    answer=PointBeforeRun,
    refusals=_STEP_REFUSALS,
    # The first capture of a large project, after one that was already running.
    timeout_s=120,
    # From the first answer on, the workspace counts as changed by the run.
    repeatable=False,
)
KEPT_LOGIN: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/kept-login",
    request=SharedKeptLoginRequest,
    answer=ChangedLogin,
    refusals=(*_STEP_REFUSALS, INVALID),
    timeout_s=30,
    repeatable=False,
)
NATIVE_MEMORIES: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/native-memories",
    request=SharedNativeMemoriesRequest,
    answer=NativeNotes,
    refusals=(*_STEP_REFUSALS, INVALID),
    timeout_s=10,
    repeatable=False,
)
RESIDENCY_LOST: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/residency-lost",
    request=SharedResidencyLostRequest,
    answer=MemberState,
    refusals=(*_STEP_REFUSALS, WORKSPACE_MISSING),
    # On the heartbeat's thread.
    timeout_s=10,
    # Each beat names the residency until it is gone.
    repeatable=True,
)
STOP_IDLE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/stop-idle",
    request=SharedIdleStopRequest,
    answer=MemberState,
    refusals=(*_STEP_REFUSALS, INVALID),
    # A stop that finds an archive still owed uploads it before it answers.
    timeout_s=1800,
    # The generations are its fence, and each beat's answer names the stop until it is seen.
    repeatable=True,
)
#: Succeeds only if the host has no container of the sandbox and makes none.
REQUIRE_UNMADE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/unused",
    request=SharedUnusedRequest,
    answer=Done,
    refusals=(*_STEP_REFUSALS, SANDBOX_MADE),
    timeout_s=60,
    # It changes nothing, and the chat's next turn asks again if it gets no sandbox either.
    repeatable=True,
)
