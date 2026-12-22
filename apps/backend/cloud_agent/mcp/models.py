"""The records a generic MCP connection is made of.

A connection is what its owner configured, a capability snapshot what the server
said it offers under one ``config_revision``, and a thread binding one
conversation's use of one connection. Labels never resolve anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


class Transport(StrEnum):
    """How the platform speaks to one MCP server."""

    STREAMABLE_HTTP = "streamable-http"
    STDIO = "stdio"


class ExecutionLocation(StrEnum):
    """Where a server runs, decided by what was added: a URL, or a program for the task's sandbox."""

    REMOTE = "remote"
    SANDBOX = "sandbox"


class AuthKind(StrEnum):
    """How a connection authenticates to its server."""

    NONE = "none"
    #: A secret the user pasted, injected as one header.
    STATIC = "static"
    #: An authorization-code flow with PKCE, refreshed by the platform.
    OAUTH = "oauth"


class ConnectionStatus(StrEnum):
    """The lifecycle state of a connection, in the owner's terms."""

    #: Saved but never successfully tested.
    DRAFT = "draft"
    #: Tested and usable. Capabilities may still be undiscovered.
    ACTIVE = "active"
    #: The last test or discovery failed. Kept, with its diagnosis.
    ERROR = "error"
    #: Turned off by the owner. Nothing resolves through it.
    DISABLED = "disabled"


class ConnectionErrorKind(StrEnum):
    """Why a connection is not usable, one value per thing its owner can do about it."""

    NONE = "none"
    #: The address did not answer, or the name did not resolve.
    UNREACHABLE = "unreachable"
    #: The address resolved to something the egress policy refuses.
    BLOCKED_TARGET = "blocked_target"
    #: The server answered but rejected the credential.
    NEEDS_AUTHORIZATION = "needs_authorization"
    #: OAuth discovery found no way for us to register a client.
    CLIENT_REGISTRATION_REQUIRED = "client_registration_required"
    #: The process would not start.
    LAUNCH_FAILED = "launch_failed"
    #: The server does not speak a protocol version we implement.
    PROTOCOL_INCOMPATIBLE = "protocol_incompatible"
    #: Handshake and authorization worked; some optional capabilities do not.
    PARTIAL_CAPABILITIES = "partial_capabilities"


class ToolPolicy(StrEnum):
    """What happens when an agent calls one tool on one connection."""

    DENY = "deny"
    #: Stored before calls stopped waiting for approval; runs as ``allow``.
    CONFIRM = "confirm"
    ALLOW = "allow"


class InvocationStatus(StrEnum):
    """The persisted state of one tool call that may need a decision."""

    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    DISPATCHING = "dispatching"
    COMPLETED = "completed"
    FAILED = "failed"
    #: Dispatch began and the outcome is unknown. Never retried: it may have landed.
    OUTCOME_UNKNOWN = "outcome_unknown"


class CapabilityKind(StrEnum):
    """Which of the protocol's three top-level surfaces a capability is on."""

    TOOL = "tool"
    RESOURCE = "resource"
    RESOURCE_TEMPLATE = "resource_template"
    PROMPT = "prompt"


#: It becomes a URL path segment on the relay and a prefix on every tool name.
ALIAS_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$"

MAX_LABEL_CHARS = 120

#: The protocol revisions this platform implements, newest first. ``2026-07-28`` has no
#: ``initialize`` handshake and no session: each request carries the version and the client's
#: capabilities.
SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2026-07-28",
    "2025-11-25",
    "2025-06-18",
)

PREFERRED_PROTOCOL_VERSION = "2026-07-28"


@dataclass(frozen=True)
class HeaderAuth:
    """A static credential injected as one HTTP header; the secret itself is never here."""

    header_name: str = "Authorization"
    #: Empty when the secret is the whole header value.
    scheme: str = "Bearer"

    def render(self, secret: str) -> dict[str, str]:
        """Build the outbound header for ``secret``."""
        from cloud_agent.mcp.net_policy import credential_headers

        value = f"{self.scheme} {secret}".strip() if self.scheme else secret
        return credential_headers({self.header_name: value})


@dataclass(frozen=True)
class OAuthProfile:
    """The OAuth facts of a stored credential."""

    issuer: str | None = None
    #: The protected resource the token is bound to.
    resource: str | None = None
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuthProfile:
    """One connection's authentication, whichever kind it is."""

    kind: AuthKind = AuthKind.NONE
    header: HeaderAuth = field(default_factory=HeaderAuth)
    oauth: OAuthProfile | None = None

    def __post_init__(self) -> None:
        """Refuse a profile that cannot authenticate anything."""
        if self.kind is AuthKind.OAUTH and self.oauth is None:
            raise ValueError("an oauth auth profile must carry its OAuth settings")
        if self.kind is not AuthKind.OAUTH and self.oauth is not None:
            raise ValueError("OAuth settings are only valid on an oauth auth profile")


class InvalidEnvironmentName(ValueError):
    """An environment variable name no process can be started with; ``name`` carries it."""

    def __init__(self, name: str) -> None:
        super().__init__(f"invalid environment variable name: {name!r}")
        self.name = name


@dataclass(frozen=True)
class LaunchSpec:
    """How to start a stdio server, as an argument vector; ``env`` holds ``secret://NAME`` references."""

    command: str
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    #: The sandbox refuses a launch that names one.
    cwd: str | None = None
    #: ``secret://NAME`` values, sealed: ciphertext by name, opened only for a claim.
    sealed_env: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Refuse a launch spec that would be ambiguous or unsafe to run."""
        if not self.command.strip():
            raise ValueError("a stdio launch spec needs a command")
        for name in self.env:
            if not name or "=" in name:
                raise InvalidEnvironmentName(name)

    def argv(self) -> tuple[str, ...]:
        """The full argument vector, command first."""
        return (self.command, *self.args)


@dataclass(frozen=True)
class ConnectionConfig:
    """What is being reached; editing any of it bumps the ``config_revision``."""

    transport: Transport
    location: ExecutionLocation
    url: str | None = None
    launch: LaunchSpec | None = None

    def __post_init__(self) -> None:
        """Refuse configs whose transport and location contradict each other."""
        if self.location is ExecutionLocation.REMOTE:
            if self.transport is Transport.STDIO:
                raise ValueError("a remote execution location cannot use the stdio transport")
            if not self.url:
                raise ValueError("a remote connection needs a URL")
        else:
            if self.transport is not Transport.STDIO:
                raise ValueError("a sandbox location is only valid for stdio")
            if self.launch is None:
                raise ValueError("a stdio connection needs a launch spec")


@dataclass(frozen=True)
class McpConnection:
    """One user's saved configuration for one MCP server."""

    connection_id: str
    user_id: str
    label: str
    config: ConnectionConfig
    auth: AuthProfile = field(default_factory=AuthProfile)
    template: str | None = None
    status: ConnectionStatus = ConnectionStatus.DRAFT
    enabled: bool = True
    error_kind: ConnectionErrorKind = ConnectionErrorKind.NONE
    error_detail: str | None = None
    config_revision: int = 1
    authorization_epoch: int = 1
    oauth_generation: int = 0
    credential_version: int = 1
    capability_revision: int = 1
    #: ``None`` means the platform's default.
    request_timeout_s: float | None = None


@dataclass(frozen=True)
class Capability:
    """One thing a server offers, with the schema it was advertised under."""

    kind: CapabilityKind
    name: str
    description: str = ""
    input_schema: Mapping[str, Any] | None = None
    #: Untrusted, so for display only.
    annotations: Mapping[str, Any] = field(default_factory=dict)

    def fingerprint(self) -> str:
        """A stable digest of what the server advertised."""
        import hashlib
        import json

        payload = json.dumps(
            {
                "kind": self.kind.value,
                "name": self.name,
                "description": self.description,
                "input_schema": self.input_schema,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class CapabilitySnapshot:
    """What one server offered, as observed under one config revision."""

    connection_id: str
    capability_revision: int
    config_revision: int
    protocol_version: str
    server_name: str = ""
    server_version: str = ""
    tools: tuple[Capability, ...] = ()
    resources: tuple[Capability, ...] = ()
    resource_templates: tuple[Capability, ...] = ()
    prompts: tuple[Capability, ...] = ()
    support: Mapping[str, str] = field(default_factory=dict)

    def all_capabilities(self) -> tuple[Capability, ...]:
        """Every capability across the surfaces."""
        return (*self.tools, *self.resources, *self.resource_templates, *self.prompts)

    def of_kind(self, kind: CapabilityKind) -> tuple[Capability, ...]:
        """Every capability of one kind."""
        return tuple(item for item in self.all_capabilities() if item.kind is kind)


@dataclass(frozen=True)
class ToolRule:
    """The decision for one capability name, and the capability's digest when it was decided."""

    name: str
    policy: ToolPolicy
    fingerprint: str = ""


@dataclass(frozen=True)
class ThreadBinding:
    """One conversation's use of one connection."""

    thread_id: str
    connection_id: str
    alias: str
    config_revision: int
    authorization_epoch: int
    capability_revision: int
    policy_revision: int = 1
    enabled: bool = True
    #: Advertise and allow every capability without a rule, rather than none.
    selection_pending: bool = False
    rules: Mapping[str, ToolRule] = field(default_factory=dict)
    resource_rules: Mapping[str, ToolPolicy] = field(default_factory=dict)
    prompt_rules: Mapping[str, ToolPolicy] = field(default_factory=dict)

    def rule_for(self, kind: CapabilityKind, name: str) -> ToolRule | None:
        """The stored rule for one capability, if the owner enabled it."""
        if kind in (CapabilityKind.RESOURCE, CapabilityKind.RESOURCE_TEMPLATE):
            policy = self.resource_rules.get(name)
            return ToolRule(name=name, policy=policy) if policy is not None else None
        if kind is CapabilityKind.PROMPT:
            policy = self.prompt_rules.get(name)
            return ToolRule(name=name, policy=policy) if policy is not None else None
        return self.rules.get(name)


@dataclass(frozen=True)
class Invocation:
    """One tool call held for a decision."""

    invocation_id: str
    job_id: str
    attempt_id: str
    lease_generation: int
    thread_id: str
    connection_id: str
    capability_name: str
    arguments_digest: str
    status: InvocationStatus = InvocationStatus.PENDING
    config_revision: int = 1
    authorization_epoch: int = 1
    capability_revision: int = 1
    policy_revision: int = 1
    #: Bumped when the dispatcher claims the call, so a superseded worker cannot send it.
    dispatch_generation: int = 0
    created_at: datetime | None = None
    expires_at: datetime | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    result_summary: str | None = None

    @property
    def open(self) -> bool:
        """Whether the call is still waiting for its owner."""
        return self.status is InvocationStatus.PENDING
