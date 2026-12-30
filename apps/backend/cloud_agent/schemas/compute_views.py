"""What the compute routes answer, as the OpenAPI document publishes it.

The routes still send the dictionaries their commands build: these models describe them, field
for field, without re-serializing them. A field with a default is one a response may leave out;
one typed ``X | Omitted`` is left out rather than sent as null.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from cloud_agent.domain.compute import (
    LastCopyReason,  # noqa: TC001 — Pydantic resolves annotations at runtime.
    ReleaseBlock,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.domain.compute_values import (
    ChameleonDefaults,  # noqa: TC001 — Pydantic resolves annotations at runtime.
    CloudLabDefaults,  # noqa: TC001 — Pydantic resolves annotations at runtime.
    RenewalPolicy,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.audit import (
    AuditActorType,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)

AcquisitionMode = Literal["attach", "provision"]
ComputeOperationState = Literal[
    "pending", "running", "waiting", "blocked", "succeeded", "failed", "unknown", "cancelled"
]
#: Left out of a response, never sent as null.
Omitted = SkipJsonSchema[None]
ComputeDefaultsRevision = Annotated[
    int,
    Field(
        description="Raised by one with each change of a provider's defaults, the SSH key or the "
        "Server setup values."
    ),
]


class ComputeBlockedReason(BaseModel):
    """Why an action is unavailable, in words an administrator can act on."""

    code: str
    message: str


class ComputeFieldOption(BaseModel):
    """One choice of a select field."""

    value: str
    label: str


class ComputeField(BaseModel):
    """One input of a provider's server or account form; only the options it sets are sent."""

    key: str
    label: str
    type: Literal["text", "number", "select", "json", "textarea", "string_list"]
    required: bool | Omitted = None
    advanced: bool | Omitted = None
    section: Literal["template", "access"] | Omitted = None
    deployment_only: bool | Omitted = None
    setting: bool | Omitted = None
    default: Any = None
    description: str | Omitted = None
    options: list[ComputeFieldOption] | Omitted = None
    modes: list[AcquisitionMode] | Omitted = None
    min: int | Omitted = None
    max: int | Omitted = None
    max_length: int | Omitted = None


class ComputeProvider(BaseModel):
    """A provider this control plane can manage servers with, and its forms."""

    id: str
    label: str
    modes: list[AcquisitionMode]
    capabilities: dict[str, bool]
    fields: list[ComputeField]
    connection_fields: list[ComputeField]
    secret_label: str
    requires_ssh_connection: bool
    provision_storage_path: str | None


class ComputeProfileName(BaseModel):
    """A server setup, by id and label only."""

    id: str
    label: str


class ComputeCatalog(BaseModel):
    """The providers, ready server setups and the SSH key every server signs in with."""

    revision: ComputeDefaultsRevision
    providers: list[ComputeProvider]
    deployment_profiles: list[ComputeProfileName]
    secret_store_configured: bool
    ssh_connection_id: str | None


class ComputeHostKey(BaseModel):
    """One readable line of an SSH key's verified host keys."""

    hosts: list[str]
    type: str
    fingerprint: str
    marker: Literal["@cert-authority", "@revoked"] | None


class ComputeConnectionActor(BaseModel):
    """The administrator who added an account or SSH key, as the audit trail names them."""

    actor_id: str | None
    actor_type: AuditActorType
    actor_account_id: str | None
    actor_label: str | None
    actor_deleted: bool
    actor_erased: bool


class ComputeConnection(BaseModel):
    """A provider account or SSH key, without its credential.

    Only an SSH key sends ``public_key_fingerprint``, ``host_keys`` and ``unreadable_host_keys``.
    """

    id: str
    name: str
    provider_id: str
    configuration: dict[str, Any]
    status: str
    masked_summary: str
    revision: int
    observed_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    public_key_fingerprint: str | None = None
    host_keys: list[ComputeHostKey] | Omitted = None
    unreadable_host_keys: int | Omitted = None
    blocked_reasons: list[ComputeBlockedReason]
    added_by: ComputeConnectionActor | None


class ComputeConnectionList(BaseModel):
    """Every saved account and SSH key."""

    connections: list[ComputeConnection]


class ComputeConnectionResponse(BaseModel):
    """One account or SSH key, as saved or checked."""

    connection: ComputeConnection


class ComputeRemoved(BaseModel):
    """The records are gone."""

    removed: Literal[True]


class ComputeDeploymentProfileResponse(BaseModel):
    """The server setup saved by hand."""

    profile: ComputeProfileName


class ComputeSetupMachineAddress(BaseModel):
    """Where a machine answers SSH; empty when nothing says so."""

    address: str
    port: int | Omitted = None
    username: str | Omitted = None


class ComputeAutomaticSetupMachineDefaults(BaseModel):
    """What the first setup starts from: the values saved for it, and where the control plane is.

    The address is the saved one, or else what this deployment says.
    """

    control: ComputeSetupMachineAddress
    slots: int | Omitted = None
    chat_network_pool: str | Omitted = None
    dns_server: str | Omitted = None
    protected_cidrs: list[str] | Omitted = None


class ComputeAutomaticSetupStatus(BaseModel):
    """Whether automatic server setup can run, and the inputs of one already asked for.

    ``machine_defaults`` is sent before any setup was asked for; ``defaults``,
    ``pending_request_id``, ``finished_request_ids`` and ``values_changed``, whether a value was
    saved since, after.
    """

    revision: ComputeDefaultsRevision
    #: A run may name this revision as ``reviewed_revision``. An earlier release refuses the field, and
    #: does not say this.
    compares_revision: Literal[True] = True
    available: bool
    deployment_sha: str | None
    blocked_reasons: list[ComputeBlockedReason]
    machine_defaults: ComputeAutomaticSetupMachineDefaults | Omitted = None
    defaults: dict[str, Any] | Omitted = None
    pending_request_id: str | None = None
    #: The runs known to have finished: the last one, and every one that still has a setup.
    finished_request_ids: list[str] | Omitted = None
    values_changed: bool | Omitted = None


class ComputeAutomaticSetupResponse(BaseModel):
    """The server setups automatic setup made, in slot order."""

    profiles: list[ComputeProfileName]


class ComputeSignInKey(BaseModel):
    """The SSH key every server and Server setup's machine sign in with."""

    revision: ComputeDefaultsRevision
    ssh_connection_id: str


class CloudLabDefaultsResponse(BaseModel):
    """Every saved CloudLab default."""

    revision: ComputeDefaultsRevision
    defaults: CloudLabDefaults


class ChameleonDefaultsResponse(BaseModel):
    """Every saved Chameleon default."""

    revision: ComputeDefaultsRevision
    defaults: ChameleonDefaults


class CloudLabPreferredNode(BaseModel):
    """A CloudLab node type worth asking for, and how many are free now."""

    node_type: str
    site: str
    available: int
    total: int
    introduced_year: int
    physical_cores: int
    logical_threads: int
    memory_gib: int


class CloudLabPreferredNodeFilters(BaseModel):
    """What a node type needs to be listed."""

    total_greater_than: int
    minimum_introduced_year: int
    minimum_physical_cores: int
    minimum_memory_gib: int
    general_purpose_only: bool


class CloudLabPreferredNodes(BaseModel):
    """CloudLab's public availability of the preferred node types, in preference order."""

    nodes: list[CloudLabPreferredNode]
    observed_at: datetime
    source: str
    filters: CloudLabPreferredNodeFilters


class ComputeNode(BaseModel):
    """A machine of a server, and the Hosts running on it."""

    id: str
    name: str
    address: str | None
    port: int | None
    username: str | None
    hosts: list[str]


class ComputeRotationLast(BaseModel):
    """The server's latest node replacement."""

    id: str
    state: str
    step: str
    message: str | None
    updated_at: datetime
    completed_at: datetime | None


class ComputeRotation(BaseModel):
    """When the server's node is next renewed or replaced, and how the last move went."""

    enabled: bool
    decide_at: datetime | None
    replace_after: datetime | None
    last: ComputeRotationLast | None


class ComputeCreation(BaseModel):
    """The operation that adds a server, until it succeeds or the server's release is asked for."""

    id: str
    kind: Literal["acquire", "import"]
    state: ComputeOperationState
    message: str
    blocked_reasons: list[ComputeBlockedReason]
    can_retry: bool


class ComputeAllocation(BaseModel):
    """A server: its provider resource, lifecycle policy and what an administrator may do.

    ``extendable_from`` is sent where the provider extends a lease only near its end. An extension
    asked for earlier waits until then.
    """

    id: str
    name: str
    provider_id: str
    connection_id: str | None
    ssh_connection_id: str | None
    sandbox_storage_path: str | None
    ssh_host_key_policy: Literal["known_hosts", "registration"] | None
    state: str
    external_id: str | None
    expires_at: datetime | None
    expiration_known: bool
    extendable_from: datetime | Omitted = None
    observed_at: datetime | None
    check_interval_seconds: int | None
    policy: RenewalPolicy
    created_at: datetime | None
    predecessor_id: str | None
    rotation: ComputeRotation
    creation: ComputeCreation | None
    revision: int
    policy_revision: int = Field(
        ..., description="Of the document lease: it counts the changes of policy and mode alone."
    )
    management_mode: Literal["observe", "manage"]
    desired_state: Literal["present", "absent"]
    allowed_actions: list[Literal["remove", "policy", "extend", "retire", "rotate"]]
    blocked_reasons: list[ComputeBlockedReason]
    nodes: list[ComputeNode]


class ComputeAllocationResponse(BaseModel):
    """One server, after its renewal policy was saved."""

    allocation: ComputeAllocation


class ComputeServerHost(BaseModel):
    """A runner Host, and whether it takes new work.

    ``running_sandboxes`` and ``stopped_sandboxes`` count what the Sandboxes page lists under each.
    ``retained_groups`` counts every sandbox that a release has to settle, also one that never
    started.
    """

    host: str
    status: str
    drain_fence_active: bool
    removal_pending: bool
    compute_node_id: str | None
    allocation_id: str | None
    slots_used: int
    slots_total: int | None
    slots_desired: int | None
    last_heartbeat_at: datetime | None
    physical_host: str | None
    sandbox_manager_url: str | None
    retained_groups: int
    running_sandboxes: int
    stopped_sandboxes: int
    allows_new_groups: bool
    allows_claims: bool


class ComputeServerSnapshot(BaseModel):
    """Every server and Host, read from one database snapshot."""

    allocations: list[ComputeAllocation]
    hosts: list[ComputeServerHost]
    active_host: str | None
    observed_at: datetime


class ComputeOperationActor(BaseModel):
    """The administrator who asked for an operation."""

    actor_id: str
    actor_type: AuditActorType
    actor_account_id: str | None


class ComputeExtension(BaseModel):
    """The lease end that an extension asks for; ``asked_by`` is null for an automatic renewal."""

    target_expires_at: datetime
    asked_by: ComputeOperationActor | None


class ComputeOperation(BaseModel):
    """The progress of one resource operation, without its private inputs.

    Only an extension of a lease sends ``extension``.
    """

    id: str
    request_id: str
    kind: str
    allocation_id: str | None
    state: ComputeOperationState
    step: str
    message: str
    created_at: datetime
    updated_at: datetime
    result: dict[str, Any]
    blocked_reasons: list[ComputeBlockedReason]
    allowed_actions: list[Literal["retry", "cancel", "resolve", "confirm_absent"]]
    cancel_acknowledgement: LastCopyReason | None
    extension: ComputeExtension | Omitted = None


class ComputeOperationResponse(BaseModel):
    """One operation, as queued or changed."""

    operation: ComputeOperation


class ComputeOperationList(BaseModel):
    """Recent operations, or the ones of one request."""

    operations: list[ComputeOperation]


class ComputeServerCheck(BaseModel):
    """Whether a machine passed server setup's checks; ``reachable`` is false if none ran."""

    ready: bool
    reachable: bool
    operating_system: str | None
    architecture: str | None
    blocked_reasons: list[ComputeBlockedReason]


class ComputeServerCheckResponse(BaseModel):
    """The result of checking a machine before it is added."""

    check: ComputeServerCheck


class ComputeRetirementNode(BaseModel):
    """A machine a release ends, and its Hosts."""

    id: str
    name: str
    hosts: list[str]


class ComputeReleaseBlock(BaseModel):
    """What the release of a server waits for, or first reads anew."""

    code: ReleaseBlock
    message: str


class ComputeRetirementImpact(BaseModel):
    """Everything releasing a server ends, and what still stops it."""

    allocation_id: str
    revision: int
    nodes: list[ComputeRetirementNode]
    hosts: list[str]
    active_attempts: int
    retained_groups: int
    global_active_host: str | None
    allowed_actions: list[Literal["retire"]]
    blocked_reasons: list[ComputeReleaseBlock]
