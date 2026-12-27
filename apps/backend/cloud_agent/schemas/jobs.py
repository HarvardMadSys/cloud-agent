"""Job creation, owner-visible job responses, and reserved job metadata."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import InitErrorDetails, ValidationError

from cloud_agent.attachments.models import (
    AttachmentRef,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.domain.execution_profiles import ExecutionProfile
from cloud_agent.domain.goals import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    GoalReportOutcome,
    GoalReportParse,
)
from cloud_agent.domain.projects import PROJECT_ID_PATTERN
from cloud_agent.domain.source_control import REPO_PATTERN, is_ref_name
from cloud_agent.goals.models import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    GoalView,
)
from cloud_agent.schemas._prompts import _visible_prompt
from cloud_agent.schemas.goals import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    GoalInput,
)
from cloud_agent.schemas.mcp import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    McpBindingInput,
    McpBindingSummary,
)
from cloud_agent.schemas.projects import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    ThreadRepositoryView,
)
from cloud_agent.schemas.resources import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    AgentAttemptSummary,
    AttemptResources,
)
from cloud_agent.skills.models import (
    SelectedSkill,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.event_payloads import nested_past
from cloud_agent_shared.model_connections import MODEL_SOURCE_ID_PATTERN
from cloud_agent_shared.plugins import MAX_SANDBOX_PLUGINS, SandboxPlugin
from cloud_agent_shared.storable_fields import DbBigint, RowId

# The metadata key for the branch the owner picked, since the column stores only the
# resolved commit. Reserved: creation drops a caller's copy, which could forge it.
BASE_REF_METADATA_KEY = "_agent_base_ref"

#: What a follow-up sends to clear an inherited effort; null means "inherit".
RESET_REASONING_EFFORT = "auto"

#: Metadata is copied onto every later turn and returned with every job read.
MAX_JOB_METADATA_KEYS = 64
MAX_JOB_METADATA_BYTES = 16 * 1024
MAX_JOB_METADATA_DEPTH = 16

#: An owner's connection (``mconn_``), a provided one (``oconn_``) or a subscription (``sub_``).
MODEL_CONNECTION_ID_PATTERN = MODEL_SOURCE_ID_PATTERN
_UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class AgentJobCreate(BaseModel):
    """Request body for creating an agent job."""

    repo: str | None = Field(
        None,
        # Interpolated into a clone URL, and git reads a leading `-` as an option.
        pattern=REPO_PATTERN,
        max_length=140,
        # Required unless project_id is supplied: omitting both is refused below.
        description="Target repository, 'owner/name'; null starts an empty temporary workspace.",
    )
    project_id: str | None = Field(
        None,
        pattern=PROJECT_ID_PATTERN,
        max_length=40,
        description="Target named multi-repository project id, mutually exclusive with `repo`.",
    )
    task_prompt: str = Field(
        ..., min_length=1, max_length=100_000, description="What the agent should do."
    )
    runtime: str = Field("claude-code", max_length=64, description="Agent runtime id.")
    model: str = Field(
        ...,
        max_length=255,
        description="Model id the runtime should use, one listed on `model_connection_id`.",
    )
    model_connection_id: str | None = Field(
        None,
        pattern=MODEL_CONNECTION_ID_PATTERN,
        description="An owner's or provided connection, or the agent's subscription (`sub_<runtime>`).",
    )
    reasoning_effort: str | None = Field(
        None,
        max_length=32,
        description="Null is Auto. A value the runtime and model do not both accept is a 400.",
    )
    environment_id: str | None = Field(None, max_length=80)
    environment_revision: DbBigint | None = Field(None, ge=0)
    global_revision: DbBigint | None = Field(None, ge=0)
    setup_script: str | None = Field(
        None,
        max_length=8000,
        description="Shell run before the agent starts. Omitted inherits the environment's; null disables it.",
    )
    base_ref: str | None = Field(
        None,
        max_length=255,
        description="Branch to work from, resolved to a commit at creation; default: the default branch.",
    )
    base_sha: str | None = Field(
        None,
        # A bare commit hash: git reads a leading `-` as an option.
        pattern=r"^[0-9a-fA-F]{7,64}$",
        description="Commit SHA to work from.",
    )
    skill_ids: list[RowId] | None = Field(
        None,
        max_length=16,
        description="Owned skills for this chat. Omitted uses library defaults; [] selects none.",
    )
    plugins: list[SandboxPlugin] | None = Field(
        None,
        max_length=MAX_SANDBOX_PLUGINS,
        description="Plugins installed for this chat during sandbox initialization.",
    )
    mcp_bindings: list[McpBindingInput] | None = Field(
        None,
        max_length=16,
        description="MCP connections this session may use, with their capabilities. Omitted means none.",
    )
    ssh_server_ids: list[Annotated[str, Field(pattern=_UUID_PATTERN)]] | None = Field(
        None,
        max_length=1024,
        description="The owner's checked SSH servers this chat can reach. Omitted means none.",
    )
    attachment_ids: list[RowId] | None = Field(
        None,
        max_length=50,
        description="Staged uploads to place under /uploads. Omitted attaches nothing.",
    )
    goal: GoalInput | None = Field(
        None,
        description="A completion condition: the platform queues turns until it is met or stopped.",
    )
    metadata: dict[str, Any] | None = Field(
        None,
        description=(
            f"Opaque caller metadata: at most {MAX_JOB_METADATA_KEYS} keys, "
            f"{MAX_JOB_METADATA_DEPTH} levels and {MAX_JOB_METADATA_BYTES // 1024} KiB as JSON."
        ),
    )

    @field_validator("base_ref")
    @classmethod
    def base_ref_is_a_git_ref_name(cls, value: str | None) -> str | None:
        """Refuse a name git would refuse: it is sent to GitHub inside an API path."""
        if value and not is_ref_name(value):
            raise ValueError("base_ref must be a valid Git branch or tag name")
        return value

    @model_validator(mode="before")
    @classmethod
    def execution_profile_is_server_owned(cls, value: Any) -> Any:
        """Refuse an apparent profile choice instead of silently ignoring it."""
        if isinstance(value, dict):
            if "execution_profile" in value:
                raise ValueError(
                    "execution_profile is server-owned; callers cannot select or downgrade it"
                )
            if "repo" not in value and value.get("project_id") is None:
                raise ValidationError.from_exception_data(
                    cls.__name__,
                    [InitErrorDetails(type="missing", loc=("repo",), input=value)],
                )
        return value

    @model_validator(mode="after")
    def temporary_workspace_names_no_repository(self) -> AgentJobCreate:
        """Enforce exclusive target selection (repo, project_id or explicit null temporary)."""
        if self.project_id is not None:
            if self.repo is not None:
                raise ValueError("repo and project_id cannot be combined")
            named = [
                name for name in ("base_ref", "base_sha", "environment_id") if getattr(self, name)
            ]
            if named:
                raise ValueError(
                    f"{', '.join(named)} must be omitted when project_id is set: "
                    "a named project checks out its repositories' default branches and uses its built-in environment"
                )
            return self
        if "repo" not in self.model_fields_set:
            raise ValueError(
                "repo is required (pass explicit null for a temporary workspace, or set project_id)"
            )
        if self.repo is None:
            named = [
                name for name in ("base_ref", "base_sha", "environment_id") if getattr(self, name)
            ]
            if named:
                raise ValueError(
                    f"{', '.join(named)} must be omitted when repo is null: "
                    "a temporary workspace has no repository"
                )
        return self

    @field_validator("task_prompt")
    @classmethod
    def validate_task_prompt(cls, value: str) -> str:
        """Reject a visually empty task and persist the user's trimmed text."""
        return _visible_prompt(value)

    @field_validator("metadata")
    @classmethod
    def bound_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """Keep caller metadata small; every turn of the conversation repeats it."""
        if value is None:
            return None
        if len(value) > MAX_JOB_METADATA_KEYS:
            raise ValueError(f"metadata may have at most {MAX_JOB_METADATA_KEYS} keys")
        # First, because ``json.dumps`` cannot read any depth.
        if nested_past(value, MAX_JOB_METADATA_DEPTH):
            raise ValueError(f"metadata may nest at most {MAX_JOB_METADATA_DEPTH} levels deep")
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > MAX_JOB_METADATA_BYTES:
            raise ValueError(f"metadata may be at most {MAX_JOB_METADATA_BYTES} bytes as JSON")
        return value


#: Why a turn is not a Fork anchor now (``api._job_views.native_fork_blocker``).
NativeForkBlocker = Literal[
    "running", "forking", "not_succeeded", "runtime", "subscription", "host", "session", "workspace"
]


class AgentPullRequestSummary(BaseModel):
    """One pull request opened by a conversation's agent through the GitHub relay."""

    repo: str
    number: int
    url: str
    head_ref: str = ""
    base_ref: str = ""
    draft: bool = False


#: Why a turn has no restore point: another conversation was working on the same files, saving
#: them failed several times in a row, they are too large, it took too long, or anything else.
FilesNotSaved = Literal["other_run", "stopped", "too_large", "timed_out", "failed"]


class AgentJobResponse(BaseModel):
    """One agent job as returned to its owner."""

    id: str
    thread_id: str
    parent_job_id: str | None = None
    turn_no: int
    #: Null for a temporary workspace or a named multi-repository project.
    repo: str | None
    project_id: str | None = None
    project_name: str | None = None
    repositories: list[ThreadRepositoryView] = Field(default_factory=list)
    task_prompt: str
    #: Thread pages may preview wide fields; ``GET /jobs/{id}`` returns full detail.
    thread_preview: bool = False
    title: str | None = None
    title_source: str | None = None
    runtime: str
    model: str
    #: Null only on a turn from before connections were the only source.
    model_connection_id: str | None = None
    execution_profile: ExecutionProfile = ExecutionProfile.TRUSTED_V1
    #: Null means Auto.
    reasoning_effort: str | None = None
    base_ref: str | None = None
    base_sha: str | None = None
    output_branch: str | None = None
    state: str
    conversation_state: Literal["queued", "running", "idle", "failed"]
    waiting_for_sign_in: bool = Field(
        False, description="The turn is running and waits for its owner to sign in to its agent."
    )
    cancel_requested: bool = False
    current_attempt_id: int | None = None
    published_pr_url: str | None = Field(
        None, description="The pull request this turn's agent opened, if it opened one."
    )
    detail: str | None = None
    # Raised each time the row changes: a tab keeps the higher revision. The
    # conversation's fields (title, pin) follow ``thread_revision``.
    revision: int
    thread_revision: int = 0
    # The original turn, on a turn a Fork copied.
    forked_from_job_id: str | None = None
    metadata: dict[str, Any] | None = None
    # A snapshot: editing the objective never rewrites what this turn was told.
    turn_source: Literal["human", "goal"] = "human"
    goal_round: int | None = None
    # What this turn's final message said about the goal, and how it read.
    goal_report_parse: GoalReportParse | None = None
    goal_report_outcome: GoalReportOutcome | None = None
    goal_report_detail: str | None = None
    files_saved: bool | None = Field(
        None,
        description="Whether the files as they were before this turn were saved. Null before it "
        "starts, and where restore points are off.",
    )
    files_not_saved: FilesNotSaved | None = Field(
        None, description="Why they were not, exactly when files_saved is false."
    )
    # The conversation's live goal, on every turn of it.
    goal: GoalView | None = None
    skills: list[SelectedSkill] = Field(default_factory=list)
    attachments: list[AttachmentRef] = Field(default_factory=list)
    plugins: list[SandboxPlugin] = Field(default_factory=list)
    mcp_bindings: list[McpBindingSummary] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
    pinned_at: str | None = None
    archived_at: str | None = None
    # The telemetry fields below are populated only by ``GET /jobs/{id}``: null elsewhere
    # means "not fetched", which is not ``resources.coverage == 0``.
    telemetry_attempt_id: int | None = None
    continuity_mode: Literal["hot", "warm_native"] | None = None
    context_status: Literal["new", "live", "restored", "lost"] | None = None
    # Separate from context correctness: a RESTORED turn may be HOT again.
    resident_state: Literal["stopped", "starting", "live", "restarting", "lost"] | None = None
    sandbox_id: str | None = None
    workspace_shared: bool = False
    native_state: Literal["new", "ready", "fork_preparing", "lost"] | None = None
    fork_anchor_job_id: str | None = None
    native_fork_available: bool = False
    native_fork_unavailable: NativeForkBlocker | None = Field(
        None,
        description="The first reason that applies; null exactly when native_fork_available is true.",
    )
    mid_turn_input_supported: bool = Field(
        False, description="Whether a waiting message can be sent into this turn while it runs."
    )
    workspace_pr_url: str | None = Field(
        None,
        description="The newest pull request the conversation's agent opened through the GitHub relay.",
    )
    workspace_pull_requests: list[AgentPullRequestSummary] = Field(
        default_factory=list,
        description="All pull requests opened by this conversation through the GitHub relay, newest first.",
    )
    workspace_epoch: int | None = None
    # The newest attempt's clocks, not queue time or a sum across attempts.
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: int | None = None
    resources: AttemptResources | None = None
    # Summaries only; an attempt's details have their own endpoint.
    attempt_telemetry: list[AgentAttemptSummary] = Field(default_factory=list)
    # The composer is gated on these.
    github_connected: bool = False
    github_install_url: str | None = None


class AgentJobListResponse(BaseModel):
    """A page of agent jobs."""

    jobs: list[AgentJobResponse]


class AgentJobCancelResponse(BaseModel):
    """Result of requesting cancellation."""

    id: str
    state: str
    cancel_requested: bool
