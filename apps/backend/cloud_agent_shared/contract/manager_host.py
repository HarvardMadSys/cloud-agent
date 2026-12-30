"""What a host's runner tells its Sandbox Manager about the host, and reads back from it."""

from __future__ import annotations

from typing import Annotated, Any, Final

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from cloud_agent_shared.contract.call import (
    CONFLICT,
    INVALID,
    UNAVAILABLE,
    Call,
    ProvedCount,
    ProvedFlag,
    ProvedText,
)
from cloud_agent_shared.contract.manager_members import CONFLICTS, GONE, MemberState
from cloud_agent_shared.host_loops import HostLoopReport, read_loop_report
from cloud_agent_shared.sandbox_manager_wire import (  # noqa: TC001 — Pydantic resolves the types.
    ContextStatus,
    ResidentState,
)


class ProfilingPolicyPush(BaseModel):
    """The deployment's profiling policy, as this host's runner applied it."""

    mode: str
    revision: int
    #: The run to measure, in the control plane's own words.
    run: dict[str, Any] | None = None


class AppliedProfilingPolicy(BaseModel):
    """The policy that the manager has in force."""

    revision: int
    run_id: str | None
    applied_at: str | None
    accepted: bool
    #: ``False`` for a policy that it had already.
    changed: bool


class HostSettingsPush(BaseModel):
    """The admin's settings. The manager gives a setting that is absent its default."""

    settings: dict[str, Any] = Field(default_factory=dict)


class AppliedHostSettings(BaseModel):
    """What the manager runs with, and what its own values would be."""

    applied: dict[str, int | float]
    local: dict[str, int | float]


class ArchiveSettingsPush(BaseModel):
    """One complete archive policy, without an access key: the control plane signs the requests."""

    model_config = ConfigDict(extra="forbid")
    settings: dict[str, Any]


class ArchiveStatus(BaseModel):
    """The archive policy in force. The counts are there while archives are enabled."""

    configured: bool
    enabled: bool
    running: bool
    applied_revision: int | None
    pending: int = 0
    uploaded: int = 0
    failed: int = 0
    phases: dict[str, dict[str, int]] = Field(default_factory=dict)


class IncidentsStored(BaseModel):
    """The incidents that the control plane stored, by sandbox."""

    confirmed: dict[str, list[str]]


class IncidentsForgotten(BaseModel):
    """The manager holds the confirmed incidents no longer."""

    confirmed: bool


class InventoryRequest(BaseModel):
    """What to list: every sandbox of the host, or only that of one member."""

    #: Only the control plane asks for one.
    thread_id: str | None = Field(None, min_length=1, max_length=256)


class ListedMember(BaseModel):
    """One member of a listed sandbox: the fields of a ``SharedMember``, as the manager has them."""

    thread_id: str
    native_session_id: str | None
    context_status: ContextStatus
    activation_generation: int
    process_generation: int
    residency_generation: int
    resident_state: ResidentState
    resident_slot_id: int
    last_settled_job_id: str | None


class ListedSandbox(MemberState):
    """One sandbox: the state of the member it was made for, and what the group has."""

    members: list[ListedMember]
    incidents: list[dict[str, Any]]
    resource_usage: dict[str, Any] | None
    checkpoint: dict[str, Any] | None


class UnreadableContainer(BaseModel):
    """A container that the manager could not read or must not use, as Docker names it."""

    container_id: str
    name: str
    sandbox_id: str
    generation: str
    reason: str


class AsideContainer(BaseModel):
    """A container that Docker does not have, whose files a move set aside."""

    sandbox_id: str
    origin_thread_id: str
    generation: int
    container_id: str
    running: bool


class Inventory(BaseModel):
    """The sandboxes on the host, and how the manager's own loops do."""

    sandboxes: list[ListedSandbox]
    unreadable: list[UnreadableContainer] = Field(default_factory=list)
    aside: list[AsideContainer] = Field(default_factory=list)
    #: The manager and its caller can be a release apart: an earlier manager sends none, and a
    #: caller drops a loop that it does not know.
    loops: Annotated[HostLoopReport, BeforeValidator(read_loop_report)] = Field(
        default_factory=dict
    )


class HeldSandbox(BaseModel):
    """The part of :class:`ListedSandbox`, or :class:`AsideContainer`, that says what a host holds.

    It is held whatever else is wrong with it, so only its name has to be readable.
    """

    sandbox_id: str = Field(..., min_length=1)
    origin_thread_id: ProvedText = None
    generation: ProvedCount = None
    container_id: ProvedText = None
    running: ProvedFlag = None
    terminal_count: ProvedCount = None


class HeldSandboxes(BaseModel):
    """The part of :class:`Inventory` that the control plane reads."""

    sandboxes: list[HeldSandbox]
    unreadable: list[Any] = Field(default_factory=list)
    aside: list[HeldSandbox] = Field(default_factory=list)


APPLY_PROFILING_POLICY: Final = Call(
    "POST",
    "/profiling-policy",
    request=ProfilingPolicyPush,
    answer=AppliedProfilingPolicy,
    refusals=(CONFLICT, INVALID),
    timeout_s=180,
    # A revision is applied once.
    repeatable=True,
)
APPLY_HOST_SETTINGS: Final = Call(
    "POST",
    "/host-settings",
    request=HostSettingsPush,
    answer=AppliedHostSettings,
    # Well under the heartbeat interval, because it runs on the heartbeat's thread.
    timeout_s=5,
    repeatable=True,
)
APPLY_ARCHIVE_SETTINGS: Final = Call(
    "POST",
    "/sandbox-archive-settings",
    request=ArchiveSettingsPush,
    answer=ArchiveStatus,
    refusals=(CONFLICT, INVALID),
    timeout_s=5,
    # An equal revision again repairs a manager that restarted.
    repeatable=True,
)
CONFIRM_INCIDENTS: Final = Call(
    "POST",
    "/sandbox-incidents/confirm",
    request=IncidentsStored,
    answer=IncidentsForgotten,
    # On the heartbeat's thread, as the inventory.
    timeout_s=10,
    repeatable=True,
)
READ_INVENTORY: Final = Call(
    "GET",
    "/sandboxes",
    request=InventoryRequest,
    answer=Inventory,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=10,
    repeatable=True,
)
