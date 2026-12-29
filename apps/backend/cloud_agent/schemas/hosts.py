"""Host enrollment, registration, heartbeat, and residency protocols."""

from __future__ import annotations

import logging
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, Field, StrictInt, ValidationError, model_validator

from cloud_agent.schemas._host_reports import (
    HOST_LABELS_MAX_ITEMS,
    ReportedText,
    _HostCapability,
    _HostLabelValue,
    _HostReportKey,
    _HostReportVersion,
    _HostVersionMenu,
    _PhysicalHost,
)
from cloud_agent.schemas.archive_settings import (
    HostSandboxArchiveSettings,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.capacity_protocol import HostCapacityReport, parse_capacity_block
from cloud_agent_shared.host_settings import MAX_SETTINGS_KEYS

HOST_CONFIG_REPORT_NAMES = frozenset({"runtime_registry_url"})
from cloud_agent_shared.host_loops import read_loop_report
from cloud_agent_shared.runtime_catalog import downloadable_runtimes
from cloud_agent_shared.runtime_downloads import read_reports
from cloud_agent_shared.sandbox_incidents import SandboxIncident, parse_incidents
from cloud_agent_shared.sandbox_manager_wire import (
    HeartbeatMember,
)
from cloud_agent_shared.sandbox_resources import (
    SandboxResourceSample,
    parse_sandbox_resource_sample,
)
from cloud_agent_shared.sandbox_restore import (
    SandboxCheckpointMember as SandboxCheckpointMember,
    SandboxCheckpointReceipt,
)
from cloud_agent_shared.shared_protocol import (
    HEARTBEAT_RETAINED_MAX_ITEMS,
    HOST_LAUNCH_ERROR_MAX_CHARS,
)
from cloud_agent_shared.storable_fields import BIGINT_MAX, DbBigint, DbInteger, StorableName

logger = logging.getLogger(__name__)

_LoopAge = Annotated[DbInteger, Field(ge=0)]

#: Restricted so a machine cannot write arbitrary bytes into the admin's pool list.
HOST_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"


class IssueHostEnrollTokenRequest(BaseModel):
    """Admin request for a one-time host enrollment token."""

    host: str = Field(
        ...,
        max_length=253,
        pattern=HOST_NAME_PATTERN,
        description="The name this token may register. Naming a live host revokes its credential.",
    )


class IssueHostEnrollTokenResponse(BaseModel):
    """The enrollment token, shown exactly once."""

    enroll_token: str = Field(..., description="Single-use; only its hash is stored.")
    host: str
    expires_at: datetime


class HostRegisterRequest(BaseModel):
    """A machine presenting an enrollment token to join the pool."""

    enroll_token: str = Field(..., min_length=1, max_length=512)
    name: str = Field(
        ...,
        max_length=253,
        pattern=HOST_NAME_PATTERN,
        description="Must be the name the token was issued for.",
    )
    capabilities: list[_HostCapability] = Field(
        default_factory=list,
        max_length=64,
        description="What this machine can run; a job goes only to a host with all it requires.",
    )
    slots_total: int = Field(..., gt=0, le=1024)
    sandbox_manager_url: str = Field(
        ...,
        max_length=2048,
        description="Where this host's sandbox manager listens, as the control plane reaches it.",
    )
    runner_version: ReportedText | None = Field(None, max_length=128)
    labels: dict[_HostReportKey, _HostLabelValue] = Field(
        default_factory=dict, max_length=HOST_LABELS_MAX_ITEMS
    )


class HostRegisterResponse(BaseModel):
    """The host's identity and the credential it authenticates with."""

    host: str
    credential: str = Field(
        ..., description="Long-lived credential, shown once; revoking the host kills it."
    )
    status: str
    sandbox_manager_error: str | None = Field(
        None,
        description="Why the reported sandbox_manager_url could not be used; enrolment succeeds.",
    )


class ResidencyBeat(BaseModel):
    """One hot sandbox a host reports alive."""

    thread_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)


class SandboxCheckpointBeat(SandboxCheckpointReceipt):
    """The latest restorable checkpoint a host stored for one retained group."""


#: How many of the incidents dropped with their sandboxes one log line names.
_LOGGED_INCIDENTS: Final = 20


def _usable_rows[T: BaseModel](model: type[T], rows: Any) -> Any:
    """The ``rows`` of a beat that ``model`` takes; the others are logged and left out.

    An omitted row changes nothing stored, while a refused beat costs every chat on the
    host its lease.

    The incidents of a row left out are logged, and lost: the answer confirms a beat's
    incidents all together, and a row unusable in one beat is usually so in the next, so
    withholding the answer would hold back every other sandbox's incidents for good.
    """
    if not isinstance(rows, list):
        return rows
    kept: list[T] = []
    refusal: ValidationError | None = None
    incidents: list[str] = []
    for row in rows:
        try:
            kept.append(model.model_validate(row))
        except ValidationError as exc:
            refusal = refusal or exc
            if isinstance(row, dict):
                sandbox = str(row.get("sandbox_id"))[:128]
                incidents += [
                    f"{sandbox!r} {incident.kind} {incident.incident_id}"
                    for incident in parse_incidents(row.get("incidents"))
                ]
    if refusal is not None:
        first = refusal.errors(include_input=False, include_url=False)[0]
        logger.warning(
            "agent_host_beat_rows_dropped",
            extra={
                "event": "agent_host_beat_rows_dropped",
                "row": model.__name__,
                "dropped": len(rows) - len(kept),
                "first_refusal": f"{'.'.join(map(str, first['loc']))}:{first['type']}",
                "incidents_dropped": len(incidents),
                "incidents": incidents[:_LOGGED_INCIDENTS],
            },
        )
    return kept


class RetainedSandboxBeat(BaseModel):
    """Docker-observed lifecycle of one retained chat sandbox on this host."""

    thread_id: StorableName = Field(..., min_length=1, max_length=128)
    sandbox_id: StorableName = Field(..., min_length=1, max_length=128)
    container_id: StorableName = Field(..., min_length=12, max_length=128)
    generation: DbBigint = Field(..., ge=1)
    activation_generation: DbBigint = Field(..., ge=0)
    running: bool
    activity_active: bool | None = Field(
        None,
        description="Whether a turn, terminal or workspace operation is open; null means unproven.",
    )
    idle_remaining_seconds: float | None = Field(
        None,
        ge=0,
        le=7 * 24 * 60 * 60,
        description="Settled-idle delay left; null is unknown or active, not an immediate deadline.",
    )
    members: list[HeartbeatMember] = Field(default_factory=list, max_length=128)
    resource_usage: SandboxResourceSample | None = None
    terminal_count: StrictInt | None = Field(None, ge=0, le=4096)
    checkpoint: SandboxCheckpointBeat | None = Field(
        None,
        description="The latest checkpoint receipt; null is never read as the receipt being gone.",
    )
    incidents: list[SandboxIncident] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _drop_unusable_resources(cls, data: Any) -> Any:
        """Optional diagnostics must never refuse a valid lifecycle heartbeat."""
        if not isinstance(data, dict):
            return data
        result = dict(data)
        if "members" in result:
            result["members"] = _usable_rows(HeartbeatMember, result["members"])
        if "incidents" in result:
            result["incidents"] = parse_incidents(result["incidents"])
        if result.get("resource_usage") is not None:
            result["resource_usage"] = parse_sandbox_resource_sample(result["resource_usage"])
        if result.get("checkpoint") is not None:
            try:
                result["checkpoint"] = SandboxCheckpointBeat.model_validate(result["checkpoint"])
            except ValidationError:
                result["checkpoint"] = None
        count = result.get("terminal_count")
        if count is not None and (
            isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 4096
        ):
            result["terminal_count"] = None
        return result


class RetainedSandboxStop(BaseModel):
    """Exact durable fence authorizing a host to stop one retained container."""

    thread_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)
    # Zero is reserved for explicit group-level orphan/lost stops.
    activation_generation: int = Field(..., ge=0)
    reason: Literal["idle", "orphaned_attempt", "lost"] = "idle"
    member_activation_generations: (
        dict[Annotated[str, Field(min_length=1, max_length=256)], Annotated[int, Field(ge=0)]]
        | None
    ) = Field(None, max_length=128)

    @model_validator(mode="after")
    def zero_activation_requires_group_stop_scope(self) -> RetainedSandboxStop:
        """Require a group-level scope for generation-zero stop fences."""
        if self.activation_generation == 0 and (
            self.reason not in {"orphaned_attempt", "lost"}
            or self.member_activation_generations is None
        ):
            raise ValueError("generation zero requires a fenced group-level orphan/lost stop")
        return self


class HostHeartbeatRequest(BaseModel):
    """A host reporting that it is still there, and what it looks like.

    A field left out keeps the stored value, unless its description says otherwise.
    """

    physical_host: _PhysicalHost | None = Field(
        None, description="Physical server name for admin grouping only, never an identity."
    )
    slots_total: int | None = Field(None, gt=0, le=1024)
    launch_error: ReportedText | None = Field(
        None,
        max_length=HOST_LAUNCH_ERROR_MAX_CHARS,
        description="Why this host claims nothing despite having room; an empty string clears it.",
    )
    new_sandbox_error: ReportedText | None = Field(
        None,
        max_length=HOST_LAUNCH_ERROR_MAX_CHARS,
        description=(
            "Why this host takes only turns of sandboxes it holds, such as low storage or memory. Left "
            "out or empty, it takes new sandboxes too."
        ),
    )
    runner_version: ReportedText | None = Field(None, max_length=128)
    sandbox_manager_url: str | None = Field(None, max_length=2048)
    capabilities: list[_HostCapability] | None = Field(None, max_length=64)
    sandbox_runtime: ReportedText | None = Field(
        None,
        max_length=128,
        description="The container runtime jobs actually run under; empty is shared-kernel runc.",
    )
    sandbox_image_digest: ReportedText | None = Field(
        None, max_length=512, description="Content digest of the sandbox image this host launches."
    )
    runtime_versions: dict[_HostReportKey, _HostReportVersion] | None = Field(
        None, max_length=64, description="The default CLI version per runtime id."
    )
    runtime_versions_available: dict[_HostReportKey, _HostVersionMenu] | None = Field(
        None,
        max_length=64,
        description="Every CLI version this image holds per runtime id, default first.",
    )
    capacity: HostCapacityReport | None = Field(
        None,
        description="Host CPU, memory, storage and container observation; an unusable block is dropped.",
    )
    retained_sandboxes: list[RetainedSandboxBeat] | None = Field(
        None,
        max_length=HEARTBEAT_RETAINED_MAX_ITEMS,
        description="Observed retained containers. An omitted row is never a deletion; an unusable one is dropped.",
    )
    settings_applied: dict[str, int | float] | None = Field(
        None,
        max_length=MAX_SETTINGS_KEYS,
        description="The runtime settings this host applies now.",
    )
    settings_local: dict[str, int | float] | None = Field(
        None, max_length=MAX_SETTINGS_KEYS, description="The host's bootstrap environment values."
    )
    sandbox_archive_settings_applied_revision: StrictInt | None = Field(
        None,
        ge=0,
        le=BIGINT_MAX,
        description="The archive policy revision its sandbox manager confirmed; null clears the stored one.",
    )
    config_reports: dict[str, str] | None = Field(
        None,
        max_length=8,
        description="Non-numeric configuration in use, by name; unknown names are dropped.",
    )
    runtime_downloads: list[dict[str, Any]] | None = Field(
        None,
        description="Progress on each agent version asked for; unreadable entries are dropped.",
    )
    host_loops: dict[str, _LoopAge | None] | None = Field(
        None,
        description=(
            "Whole seconds since the last success of each loop of the host's processes, or null for "
            "none since the process started. Unknown names and other values are dropped."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _keep_known_config_reports(cls, data: Any) -> Any:
        if not isinstance(data, dict) or not isinstance(data.get("config_reports"), dict):
            return data
        kept = {
            name: value
            for name, value in data["config_reports"].items()
            if name in HOST_CONFIG_REPORT_NAMES
            and isinstance(value, str)
            and len(value) <= 2048
            and "\x00" not in value
        }
        return {**data, "config_reports": kept}

    @model_validator(mode="before")
    @classmethod
    def _keep_usable_loop_ages(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("host_loops") is None:
            return data
        return {**data, "host_loops": read_loop_report(data["host_loops"])}

    @model_validator(mode="before")
    @classmethod
    def _drop_unusable_runtime_downloads(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("runtime_downloads") is None:
            return data
        kept = [
            report.to_wire()
            for report in read_reports(data["runtime_downloads"])
            if report.runtime in downloadable_runtimes()
        ]
        return {**data, "runtime_downloads": kept}

    @model_validator(mode="before")
    @classmethod
    def _drop_unusable_sandboxes(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "retained_sandboxes" not in data:
            return data
        rows = _usable_rows(RetainedSandboxBeat, data["retained_sandboxes"])
        return {**data, "retained_sandboxes": rows}

    @model_validator(mode="before")
    @classmethod
    def _drop_unusable_capacity(cls, data: Any) -> Any:
        """Drop an unusable block: refusing the heartbeat would make a live host read as dead."""
        if (
            isinstance(data, dict)
            and data.get("capacity") is not None
            and parse_capacity_block(data["capacity"]) is None
        ):
            return {**data, "capacity": None}
        return data


class HostResidencyEstablishResponse(BaseModel):
    """Attempt-fenced residency granted to a supervisor-owned member process."""

    thread_id: str
    generation: int
    #: The owner model connection's own long-lived key: never in a repr.
    credential: str | None = Field(None, repr=False)
    model: str | None = None
    #: The key's credential revision; the host refuses one that differs from its claim's.
    model_connection_revision: int | None = None
    #: The plan it was resolved with (``ProtocolPlan.identity``), refused in the same way.
    model_connection_plan: str | None = None
    mcp_credential: str = Field(
        "", description="The MCP relay credential; it names the residency, so later turns keep it."
    )
    github_credential: str = Field(
        "",
        repr=False,
        description="The placeholder only the GitHub relay accepts; it names the residency.",
    )
    git_author_name: str = Field(
        "", description="The owner's GitHub login; empty when GitHub is not connected."
    )
    git_author_email: str = Field("", description="The owner's GitHub noreply address.")
    git_coauthor: str = Field("", description="`Name <email>` of the commits' co-author, or empty.")


class HostHeartbeatResponse(BaseModel):
    """What the control plane thinks of this host after the heartbeat."""

    host: str
    status: str
    slots_total: int | None = None
    slots_used: int = 0
    slots_desired: int | None = Field(
        None,
        description="Turns at once an operator asked this host to run; null is the host's default.",
    )
    settings: dict[str, int] = Field(
        default_factory=dict,
        description="The complete runtime settings: per-host overrides, global values, then defaults.",
    )
    sandbox_archive_settings: HostSandboxArchiveSettings = Field(
        ..., description="The archive policy this host should apply."
    )
    runtime_registry_url: str = Field(
        ...,
        max_length=2048,
        description="The npm registry for agent downloads; empty is the public one.",
    )
    runtime_downloads: list[dict[str, str]] = Field(
        default_factory=list,
        description="Agent CLI versions this host should hold, at most two per runtime.",
    )
    residencies_lost: list[ResidencyBeat] = Field(
        default_factory=list,
        description="Reported residencies that no longer hold, with the generation the host must fence.",
    )
    retained_sandboxes_stop: list[RetainedSandboxStop] = Field(
        default_factory=list,
        description="Containers to stop, fenced to the generations this host reported.",
    )
    sandbox_manager_error: str | None = Field(
        None, description="Why the control plane could not use the reported sandbox_manager_url."
    )
    heartbeat_interval_seconds: float = Field(
        ..., description="How often to report in; three missed intervals make a host offline."
    )
    incidents: Literal["accepted"] | None = Field(
        None,
        description="`accepted` when every incident of this beat is stored, so the host may forget them.",
    )
    checkpoints_held: list[str] = Field(
        default_factory=list,
        max_length=HEARTBEAT_RETAINED_MAX_ITEMS,
        description="Checkpoint receipts already recorded, which later beats may leave out.",
    )
    control_plane_instance: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="The control-plane process that answered; when it changes, the next beat is full.",
    )
