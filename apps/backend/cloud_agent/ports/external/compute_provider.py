"""Vendor-independent resource acquisition. No pool or scheduling dependencies."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import datetime  # noqa: TC003 - Pydantic resolves this annotation at runtime
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field, SecretStr

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

# One OpenSSH public key: algorithm and base64 body, without a comment.
HOST_KEY_PATTERN = r"^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/]+={0,2}$"

#: The provider calls a stored diagnostic may name: CloudLab's Portal API, then
#: Chameleon's OpenStack services, each with the resource and the HTTP method. A
#: new request needs its name here, or diagnostics drop it.
DiagnosticOperation = Literal[
    "experiments.create",
    "experiments.delete",
    "experiments.list",
    "experiments.manifests.read",
    "experiments.read",
    "experiments.update",
    "profiles.read",
    "compute.flavors.get",
    "compute.servers.get",
    "compute.servers.post",
    "identity.tokens.post",
    "image.images.get",
    "network.floatingips.delete",
    "network.floatingips.get",
    "network.floatingips.post",
    "network.floatingips.put",
    "network.networks.get",
    "network.ports.get",
    "reservation.leases.delete",
    "reservation.leases.get",
    "reservation.leases.post",
    "reservation.leases.put",
]
#: Why a provider call failed or a read was refused. Providers and the
#: orchestrator type the reasons they emit with this, so mypy holds every one
#: of them to this list.
DiagnosticReason = Literal[
    "account_not_found",
    "allocation_exhausted",
    "allocation_expired",
    "authorization_denied",
    "boot_timeout",
    "capacity_unavailable",
    "connect_failed",
    "experiment_failed_no_provider_reason",
    "experiment_ready",
    "floating_ip_unavailable",
    "host_not_answering",
    "http_rejected",
    "incomplete_resource_scope",
    "invalid_expiry_timestamp",
    "invalid_json_response",
    "invalid_manifest",
    "invalid_parameter",
    "invalid_profile_binding",
    "invalid_request",
    "invalid_response_shape",
    "invalid_ssh_manifest",
    "lease_extension_window",
    "lease_too_long",
    "missing_or_invalid_experiment_id",
    "permission_denied",
    "preferred_types_refused",
    "profile_not_found",
    "profile_rejected",
    "project_access_denied",
    "provider_server_error",
    "rate_limited",
    "rate_limited_or_capacity",
    "registration_expired",
    "request_accepted",
    "request_failed",
    "request_outcome_unknown",
    "reservation_conflict",
    "reservation_not_permitted",
    "resource_identity_mismatch",
    "resource_not_found",
    "response_too_large",
    "tls_verification_failed",
    "unsupported_node_count",
]
#: What a stored diagnostic may name; anything else is dropped before it is saved.
DIAGNOSTIC_OPERATIONS: Final[frozenset[str]] = frozenset(get_args(DiagnosticOperation))
DIAGNOSTIC_REASONS: Final[frozenset[str]] = frozenset(get_args(DiagnosticReason))

_SAFE_DIAGNOSTIC_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SENSITIVE_DIAGNOSTIC_LABEL = re.compile(
    r"token|secret|password|credential|bearer|api[_-]?key|jwt", re.IGNORECASE
)


def safe_diagnostic_label(value: str) -> bool:
    """Reject label-shaped values that look like credentials or opaque tokens."""
    return bool(
        _SAFE_DIAGNOSTIC_LABEL.fullmatch(value)
        and not _SENSITIVE_DIAGNOSTIC_LABEL.search(value)
        and not (len(value) >= 32 and re.fullmatch(r"[A-Za-z0-9_-]+", value))
    )


class ComputeValue(BaseModel):
    """Immutable, JSON-serializable value at the provider boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SecretResolver(Protocol):
    """Resolve trusted secret references on the control plane only."""

    async def resolve(self, ref: str, *, address: str | None = None) -> str:
        """Return the secret for an authorized reference without logging it.

        ``address`` is where it will be sent, for a provider whose address is a setting.
        """
        ...

    async def bundle(self, ref: str) -> bytes:
        """Return a trusted Admin-registered release bundle."""
        ...


class ProviderCapabilities(ComputeValue):
    """Declare supported acquisition and lifecycle actions."""

    acquisition_modes: tuple[Literal["attach", "provision"], ...]
    can_extend: bool = False
    #: An extension is granted only this long before the lease ends; None for at any time. One asked
    #: for earlier is asked for again until then.
    extends_within_seconds: int | None = None
    can_release: bool = False
    #: A provision takes further steps after ``acquire``; see ``advance``.
    can_advance: bool = False
    #: ``recover_acquire`` can tell a create that never happened from one in
    #: flight without the resource ID: the provider refuses a second resource
    #: with the name, so an unanswered create is checked again and, once it
    #: is known absent, sent again instead of waiting for an administrator.
    recovers_unanswered_create: bool = False
    #: The provider accepts a create before it places the resource on hardware, so a
    #: create that leaves the node type to a preference list is placed, or not, later;
    #: the orchestrator then tries the next type. Others refuse a type they cannot place.
    places_after_accepting: bool = False
    #: ``still_lists`` reads the provider's own list of resources, so a resource taken as gone
    #: without proof can be looked for afterwards.
    lists_resources: bool = False


class NodeRegistration(ComputeValue):
    """Where a new node registers its SSH host keys, and its one-time token.

    Delivered to the node through the provider's own channel when it is
    created. It is never part of the persisted configuration: only the
    control plane's hash of the token is stored.
    """

    url: str = Field(min_length=1, max_length=2048, pattern=r"^https://[^\s'\"]+$")
    token: SecretStr


class AcquireRequest(ComputeValue):
    """An explicit attach or provision intent and validated vendor parameters."""

    mode: Literal["attach", "provision"]
    config: dict[str, Any]
    registration: NodeRegistration | None = None
    #: Preferred node types the provider could not place earlier in this
    #: acquisition. A provider that picks one from a preference list skips them.
    skip_node_types: tuple[str, ...] = ()


class OperationIntent(ComputeValue):
    """Persisted operation identity for retries and uncertain-result recovery."""

    operation_id: str
    allocation_id: str
    requested_at: datetime
    request_fingerprint: str
    acquisition: AcquireRequest | None = None
    known_external_id: str | None = None
    #: When the newest create of this acquisition was sent, and how many of
    #: its creates were sent but neither identified nor refused, the newest
    #: included: one is sent again only after an unanswered one is known
    #: never to have happened, so more than one means an older one may still
    #: land.
    submitted_at: datetime | None = None
    unresolved_creates: int = 0
    #: Whether an unresolved create was sent after a node type was skipped,
    #: when its name depends on the skip list and a create sent again might
    #: carry another.
    unresolved_names_vary: bool = False


class ResourceRef(ComputeValue):
    """Immutable external identity plus validated connection references."""

    external_id: str
    config: dict[str, Any]


class SshConnection(ComputeValue):
    """SSH destination with references rather than credential values.

    Host trust comes from an administrator-verified known_hosts reference, or
    from ``host_key``: one public key the node registered with a one-time
    token at its first boot.
    """

    address: str = Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.:-]*$")
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]*$")
    credential_ref: str = Field(min_length=1)
    known_hosts_ref: str | None = Field(default=None, min_length=1)
    host_key: str | None = Field(default=None, max_length=8192, pattern=HOST_KEY_PATTERN)


class NodeObservation(ComputeValue):
    """One node identity within an allocation and its access description."""

    provider_node_id: str
    instance_identity: str
    machine_identity: str | None = None
    display_name: str
    connection: SshConnection | None = None


#: The raw state of a server whose lease failed in the provider. Its machine may run on.
LEASE_ERROR = "lease_error"


class ResourceObservation(ComputeValue):
    """Provider facts, with independent lease and complete-scope evidence."""

    ref: ResourceRef
    state: Literal["pending", "ready", "failed", "terminated", "unknown"]
    raw_state: str
    observed_at: datetime
    provider_http_status: int | None = Field(default=None, ge=100, le=599)
    provider_request_id: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    expires_at: datetime | None = None
    lease_known: bool = False
    nodes: tuple[NodeObservation, ...] = ()
    scope_complete: bool = False


class ProviderReceipt(ComputeValue):
    """An acknowledgement that does not imply the requested state is ready."""

    outcome: Literal["confirmed", "pending", "unknown"]
    resource: ResourceRef | None = None
    observation: ResourceObservation | None = None
    diagnostics: dict[str, str | int | bool] = Field(default_factory=dict)


class AcquisitionResolution(ComputeValue):
    """Recovery evidence; unknown must not trigger another create."""

    outcome: Literal["confirmed", "pending", "not_created", "unknown"]
    receipt: ProviderReceipt | None = None


class ExtendRequest(ComputeValue):
    """A fixed absolute lease target, reused unchanged on retries."""

    target_expires_at: datetime
    reason: str = Field(min_length=1, max_length=2048)

    def granted_by(self, expires_at: datetime) -> bool:
        """Whether an observed expiration is the full requested extension.

        A provider may keep an expiration to the second or the minute, more
        coarsely than it was requested. One that reaches the requested minute
        grants the request; anything earlier is a partial extension.
        """
        return expires_at >= self.target_expires_at.replace(second=0, microsecond=0)


class ProviderError(Exception):
    """A deliberately safe diagnostic; never include HTTP/SSH output or secrets."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        diagnostics: dict[str, str | int | bool] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        # Optional, provider-owned safe metadata. Existing exception consumers
        # continue to receive the same code, message, and retryability fields.
        self.diagnostics = dict(diagnostics or {})


class UnsupportedCapability(ProviderError):
    """Reject unsupported actions explicitly instead of pretending success."""

    def __init__(self, capability: str) -> None:
        super().__init__("unsupported_capability", f"Provider does not support {capability}")


class ComputeProvider(ABC):
    """Acquire and observe resources without deploying or scheduling workloads."""

    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """Return the actions this adapter implements."""
        ...

    @abstractmethod
    def validate_config(self, mode: str, config: dict[str, Any]) -> dict[str, Any]:
        """Validate a specific acquisition mode and return persistable parameters."""
        ...

    @abstractmethod
    async def acquire(self, request: AcquireRequest, intent: OperationIntent) -> ProviderReceipt:
        """Execute the persisted acquisition intent and return its acknowledgement."""
        ...

    @abstractmethod
    async def recover_acquire(self, intent: OperationIntent) -> AcquisitionResolution:
        """Resolve a previous acquisition without blindly creating another resource."""
        ...

    @abstractmethod
    async def inspect(self, ref: ResourceRef) -> ResourceObservation:
        """Observe the exact resource identity and its full known node scope."""
        ...

    async def still_lists(self, ref: ResourceRef) -> bool:
        """Whether the provider's own list shows this exact resource, and not as ended.

        Raises a ProviderError when the list cannot be read. Only adapters that declare
        ``lists_resources`` are called.
        """
        raise UnsupportedCapability("still_lists")

    @staticmethod
    def observation_diagnostics(
        observation: ResourceObservation, *, reason_code: DiagnosticReason
    ) -> dict[str, str | int | bool]:
        """What a successful read adds when the orchestrator refuses what it shows.

        Only labels that pass ``safe_diagnostic_label`` and fixed values; never
        provider text. Most providers add nothing.
        """
        return {}

    async def advance(
        self,
        ref: ResourceRef,
        *,
        registration: Callable[[], Awaitable[NodeRegistration]] | None = None,
        unconfirmed_since: datetime | None = None,
        before_create: Callable[[], Awaitable[None]] | None = None,
    ) -> bool:
        """Take the next step of a pending provision that only the provider can take.

        Some clouds create a machine in several requests, each allowed only
        once the previous resource is ready: a reservation, then the server on
        it, then its public address. ``acquire`` sends the first; the
        orchestrator calls this, after a checkpoint, on each poll that finds
        the resource still pending. Every step must be idempotent: it looks
        for what an earlier, possibly unanswered request created before
        sending another. ``registration`` mints the node's one-time
        registration token; call it only immediately before the request that
        hands the token to a new machine. Await ``before_create`` immediately
        before a request that creates a machine, and send nothing if it raises:
        it saves when the create was sent. ``unconfirmed_since`` is that time
        on a later poll: the provider must not send a create again merely
        because its result is not yet visible. Return
        whether a request was sent. Only adapters that declare ``can_advance``
        are called.
        """
        return False

    async def release_unacquired(self, intent: OperationIntent) -> None:
        """Free what an acquisition set aside before its resource existed.

        A provider may allocate something for a server ahead of the resource
        that will name it, as Chameleon allocates a public IP on demand before
        the lease. Release of a server with no resource calls this: it frees
        only what carries the allocation's own mark, and raises a retryable
        ProviderError when that cannot be confirmed yet. Most providers set
        nothing aside.
        """
        return

    async def extend(self, ref: ResourceRef, request: ExtendRequest) -> ProviderReceipt:
        """Request the fixed expiration target and preserve its actual observed result."""
        raise UnsupportedCapability("extend")

    async def release(self, ref: ResourceRef, intent: OperationIntent) -> ProviderReceipt:
        """Release the exact resource after orchestration commits its safety checks.

        Replaying the same ResourceRef and OperationIntent must never target a
        replacement resource, widen scope, or add a second destructive effect.
        Adapters must support query-before-replay of this immutable identity;
        absence is success only with authenticated evidence in that scope.
        """
        raise UnsupportedCapability("release")
