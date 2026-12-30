"""What a turn asks its host's Sandbox Manager to start: a group, the agent's CLI, and its prompt."""

from __future__ import annotations

import json
from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PlainSerializer,
)

from cloud_agent_shared.contract.call import INVALID, UNAVAILABLE, Call, Facts, Lines, Refusal
from cloud_agent_shared.contract.manager_members import (
    CONFLICTS,
    GONE,
    MemberState,
    SharedLeaseRequest,
)
from cloud_agent_shared.environment import (  # noqa: TC001 — Pydantic resolves the types.
    BoundEnvironment,
)
from cloud_agent_shared.environment_snapshots import (  # noqa: TC001 — Pydantic resolves the types.
    EnvironmentSnapshotRef,
)
from cloud_agent_shared.kept_logins import KeptLogin  # noqa: TC001 — Pydantic resolves the types.
from cloud_agent_shared.model_connections import MAX_BASE_URL_CHARS
from cloud_agent_shared.plugins import MAX_SANDBOX_PLUGINS, SandboxPlugin
from cloud_agent_shared.sandbox_manager_wire import (
    ContextStatus,
    ResidentState,
    SharedGroupIdentity,
)
from cloud_agent_shared.sandbox_mcp import MAX_SANDBOX_MCP_SERVERS, SandboxMcpServer
from cloud_agent_shared.sandbox_restore import CheckpointRestore
from cloud_agent_shared.secret_redaction import merged_secrets
from cloud_agent_shared.subscription_models import listed_models

#: ``1`` or ``0`` in a header.
_Flag = Annotated[bool, PlainSerializer(lambda value: "1" if value else "0")]


#: The most characters of stages in a header.
MAX_STAGES_HEADER_CHARS: Final = 8192


def _stages(value: Any) -> Any:
    return value if isinstance(value, list) else []


def _stages_from_text(value: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return []


def _stages_as_text(stages: list[Any]) -> str:
    return json.dumps(stages, separators=(",", ":"))


#: The stages that a start had, as ``StageLog.told`` lists them. The turn needs none of them, so
#: what cannot be read is none, and only the control plane checks each one.
_Stages = Annotated[list[Any], BeforeValidator(_stages)]


def _model_ids(value: Any) -> Any:
    return listed_models(value.split(",")) if isinstance(value, str) else value


class CheckpointRead(Facts):
    """What a failed restore found out about the stored checkpoint, if it got as far as reading it.

    ``checkpoint_valid`` says whether that is what its record says.
    """

    checkpoint_valid: _Flag | None = Field(None, alias="X-Checkpoint-Valid")


class ModelsListed(Facts):
    """The models that a CLI listed on its owner's sign-in before it failed to start."""

    listed_models: Annotated[
        tuple[str, ...], BeforeValidator(_model_ids), PlainSerializer(",".join)
    ] = Field((), alias="X-Sandbox-Listed-Models", exclude_if=lambda models: not models)


class SignInNeeded(ModelsListed):
    """How many sign-ins the member's terminals had finished before a start that needs one."""

    sign_ins: Annotated[int, PlainSerializer(str)] = Field(
        ..., ge=0, alias="X-Sandbox-Sign-In-Required"
    )


class StagesHad(Facts):
    """The stages that a start had by the time it was refused, as its answer tells them."""

    startup_stages: Annotated[
        _Stages, BeforeValidator(_stages_from_text), PlainSerializer(_stages_as_text)
    ] = Field([], alias="X-Sandbox-Stages", exclude_if=lambda stages: not stages)

    @classmethod
    def that_fit(cls, stages: list[dict[str, Any]]) -> Self:
        """The first of ``stages``, as many as the header has room for.

        What does not fit goes from the end: a stage comes after the one it was inside.
        """
        fitting = [*stages]
        while len(_stages_as_text(fitting)) > MAX_STAGES_HEADER_CHARS:
            fitting.pop()
        return cls.model_construct(startup_stages=fitting)


#: The sandbox could not be made from its checkpoint, which still holds the chat.
RESTORE_FAILED: Final = Refusal("restore_failed", 424, CheckpointRead)
#: The member's CLI did not start, after it listed its models. Any other failed start is
#: ``UNAVAILABLE``.
AGENT_NOT_STARTED: Final = Refusal("agent_not_started", 503, ModelsListed)
#: The member's CLI holds no login that its vendor accepts.
SIGN_IN_REQUIRED: Final = Refusal("sign_in_required", 503, SignInNeeded)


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
    conflict_wait_s: float | None = Field(
        None, ge=0, allow_inf_nan=False, exclude_if=lambda wait: wait is None
    )
    #: The caller's measurement selection. Deliberately unvalidated: a malformed one must never
    #: reject the business call with 422.
    profiling: Any = None


class MemberLease(BaseModel):
    """The lease of one member that an acquire gives out (the manager's ``SharedSessionLease``)."""

    thread_id: str
    origin_thread_id: str
    sandbox_id: str
    container_id: str
    container_name: str
    #: Fences every later request for this activation.
    token: str = Field(..., repr=False)
    activation_generation: int
    process_generation: int
    context_status: ContextStatus
    resident_state: ResidentState
    resident_slot_id: int
    container_action: str
    stages: list[dict[str, Any]]
    profiling_call_id: str | None
    profiling_recorded: bool
    profiling_truncated: bool
    network_verified: bool
    environment_snapshot_id: str | None
    environment_snapshot_failure: str | None
    startup_stages: _Stages = Field(default_factory=list)


class SharedResidentLaunchConfig(BaseModel):
    """Process-fixed configuration and renewable residency credential."""

    model_config = ConfigDict(extra="forbid")
    environment: BoundEnvironment | None = Field(None, repr=False)
    thread_id: str | None = Field(None, max_length=128)

    runtime_id: str = Field(..., min_length=1, max_length=128)
    runtime_version: str | None = Field(None, max_length=128)
    native_session_id: str | None = Field(None, max_length=512)
    model: str = Field(..., min_length=1, max_length=256)
    reasoning_effort: str | None = Field(None, max_length=64)
    # Never in a repr: the owner connection's own key.
    credential: str | None = Field(None, max_length=16384, repr=False)
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=64)
    plugins: list[SandboxPlugin] = Field(default_factory=list, max_length=MAX_SANDBOX_PLUGINS)
    # Replaced by this host's own MCP relay address.
    mcp_base_url: str = Field("", max_length=2048)
    mcp_credential: str = Field("", max_length=16384, repr=False)
    sandbox_mcp_servers: list[SandboxMcpServer] = Field(
        default_factory=list, max_length=MAX_SANDBOX_MCP_SERVERS
    )
    github_credential: str = Field("", max_length=16384, repr=False)
    github_repo: str = Field("", max_length=512)
    github_repositories: list[tuple[str, str]] = Field(default_factory=list, max_length=10)
    git_author_name: str = Field("", max_length=256)
    git_author_email: str = Field("", max_length=512)
    git_coauthor: str = Field("", max_length=1024)
    slot_id: int = Field(..., ge=0, le=127)
    residency_generation: int = Field(0, ge=0)
    # The model connection's own Base URL; the host puts its model relay there for a relayed one.
    inference_base_url: str = Field(
        "", max_length=MAX_BASE_URL_CHARS, pattern=r"^(https://[!-~]+)?$"
    )
    inference_protocol: Literal["", "chat_completions", "responses", "anthropic_messages"] = ""
    inference_source: str = Field(
        "",
        max_length=128,
        pattern=r"^(([mo]conn_[0-9a-f]{32}|sub_[a-z][a-z0-9-]{0,31})@[0-9]+)?$",
    )
    # ``"1"`` on a relayed connection: the member is launched at this host's
    # model relay, at the connection's own path.
    inference_relayed: Literal["", "1"] = ""
    # The CLI's own protocol on a translated plan; empty is direct.
    inference_client_protocol: Literal["", "responses", "anthropic_messages"] = ""
    # That member's own loopback token, issued by the control plane; a secret.
    inference_local_token: str = Field("", pattern=r"^([0-9a-f]{64})?$", repr=False)
    # ``"1"`` on its owner's own vendor sign-in: the CLI runs on the login in
    # its member's home, with no key, relay or translation.
    inference_subscription: Literal["", "1"] = ""
    # The model's context size in tokens, for a CLI that has to be told it.
    inference_context_length: int | None = Field(None, ge=1)
    # What the deployment keeps of a subscription's sign-in, taken into the member's login dir
    # before its CLI starts.
    kept_login: KeptLogin | None = Field(None, repr=False)
    # Whether the deployment keeps it, also where this launch brings none.
    keeps_sign_in: bool = False
    # Decided on this host (ResidentLaunch.only_forks): a request may name it, never set it.
    only_forks: Literal[False] = False

    def secrets(self) -> dict[str, str]:
        """Every secret value the launch carries, to mask in what its failure says."""
        own = {
            "credential": self.credential or "",
            "mcp_credential": self.mcp_credential,
            "github_credential": self.github_credential,
            "inference_local_token": self.inference_local_token,
        }
        return merged_secrets(
            {} if self.environment is None else self.environment.secrets(),
            *(server.secret_env for server in self.sandbox_mcp_servers),
            {} if self.kept_login is None else self.kept_login.secrets(),
            own,
        )


class SharedResidentLaunchRequest(SharedLeaseRequest):
    """Lease fence plus resident launch configuration."""

    launch: SharedResidentLaunchConfig
    #: A runner's probe: reuse the live process or refuse, never open one.
    borrow_only: bool = False
    #: Unvalidated, as ``SharedSandboxAcquireRequest.profiling`` is.
    profiling: Any = None


class OpenResident(MemberState):
    """The member whose CLI runs now."""

    startup_stages: _Stages = Field(default_factory=list)
    #: Only for a probe: the values, by name, that its turn masks for the process it borrows.
    launch_secrets: dict[str, str] | None = Field(None, repr=False)


class SharedTurnRequest(SharedLeaseRequest):
    """One prompt delivered to an already-owned resident process."""

    prompt: str = Field(..., min_length=1, max_length=2_000_000)
    #: ``ClaimedJob.prompt_lead``.
    prompt_lead: tuple[NonNegativeInt, NonNegativeInt] = (0, 0)
    model: str = Field(..., min_length=1, max_length=256)
    reasoning_effort: str | None = Field(None, max_length=64)


#: How long the start of a member's CLI may take.
RESIDENT_START_S: Final = 180.0

ACQUIRE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/acquire",
    request=SharedSandboxAcquireRequest,
    answer=MemberLease,
    refusals=(*CONFLICTS, GONE, RESTORE_FAILED, INVALID, UNAVAILABLE),
    refusal_facts=StagesHad,
    # One that loads a checkpoint or a snapshot is given longer by its caller.
    timeout_s=180,
    # A turn that gets no answer fails or goes back to the queue. It asks again after a conflict.
    repeatable=False,
)
OPEN_RESIDENT: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/resident",
    request=SharedResidentLaunchRequest,
    answer=OpenResident,
    refusals=(*CONFLICTS, GONE, SIGN_IN_REQUIRED, AGENT_NOT_STARTED, INVALID, UNAVAILABLE),
    refusal_facts=StagesHad,
    # One whose plugins are installed first is given longer by its caller.
    timeout_s=RESIDENT_START_S,
    # A turn that gets no answer fails or goes back to the queue.
    repeatable=False,
)
RUN_TURN: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/turn",
    request=SharedTurnRequest,
    # The last one says how the turn ended.
    answer=Lines,
    refusals=(*CONFLICTS, GONE, INVALID, UNAVAILABLE),
    # Its caller waits longer for each line: an agent can be silent for as long as its turn may run.
    timeout_s=180,
    # The prompt may have reached the agent.
    repeatable=False,
)
