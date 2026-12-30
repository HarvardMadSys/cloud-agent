"""What a turn and the control plane ask a host's Sandbox Manager to have ready in a sandbox.

These are the scripts of the chat's environment, and the owner's servers that it may reach.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.contract.call import Call, NoFields
from cloud_agent_shared.contract.manager_workspaces import WORKSPACE_REFUSALS
from cloud_agent_shared.environment import (  # noqa: TC001 — Pydantic resolves the types.
    BoundEnvironment,
)
from cloud_agent_shared.ssh_access import SshAccess  # noqa: TC001 — as above.

#: How long a request waits for a host to run an environment's scripts.
PREPARATION_S: Final = 1050.0


class EnvironmentPrepareRequest(BaseModel):
    """Immutable binding supplied only by an authenticated control plane."""

    model_config = ConfigDict(extra="forbid")
    environment: BoundEnvironment = Field(repr=False)
    #: The activation of the turn that prepares it. Only a turn's runner names one.
    activation_owner: str | None = Field(
        None, max_length=128, exclude_if=lambda owner: owner is None
    )


class EnvironmentCancelRequest(BaseModel):
    """The activation whose preparation is to end."""

    activation_owner: str


class EnvironmentStatusRequest(BaseModel):
    """The environment that the workspace is bound to."""

    binding_id: str


class SshAccessRequest(BaseModel):
    """A group's whole SSH state, sent by the runner or the control plane."""

    model_config = ConfigDict(extra="forbid")
    access: SshAccess = Field(repr=False)
    #: The workspace's own turn starts with this state, so its member's keys are written. Only
    #: the runner, which masks exactly those keys, says so; a push can only take access away.
    starting: bool = Field(False, exclude_if=lambda starting: not starting)


class PreparationStep(BaseModel):
    """What one of the environment's scripts did, with the environment's secrets masked."""

    phase: str
    state: str
    output: str = ""
    duration_seconds: int | float | None = None
    exit_code: int | None = None
    #: Whether the script ran for this workspace. A snapshot may hold what it installs.
    ran: bool | None = None
    detail: str | None = None
    snapshot_id: str | None = None


class PreparedEnvironment(BaseModel):
    """An environment whose scripts have run in the container ``boot_id`` started."""

    binding_id: str
    container_id: str
    boot_id: str
    steps: list[PreparationStep]


class EnvironmentStatus(BaseModel):
    """How far the preparation of a workspace has come; ``ready`` alone before it began."""

    binding_id: str | None = None
    container_id: str | None = None
    boot_id: str | None = None
    steps: list[PreparationStep] = Field(default_factory=list)
    update_pending: bool = False
    setup_done: bool = False
    update_done: bool = False
    start_done: bool = False
    ready: bool


class PreparationCancelled(BaseModel):
    """The answer to a cancellation, also of a preparation that no longer runs."""

    cancelled: bool


class PreparedSteps(BaseModel):
    """The part of :class:`EnvironmentStatus` that the owner's view of the scripts shows."""

    binding_id: str | None = None
    steps: list[PreparationStep] = Field(default_factory=list)


class PreparedPhase(BaseModel):
    """The part of :class:`PreparationStep` that says which script it was and how it ended."""

    phase: str
    state: str


class StartOutcome(BaseModel):
    """The part of :class:`EnvironmentStatus` that decides whether the start may be skipped."""

    steps: list[PreparedPhase] = Field(default_factory=list)
    setup_done: bool = False


class SshAccessApplied(BaseModel):
    """What a push of the SSH state found."""

    #: Whether the host had no newer state.
    newest: bool
    #: The newest state that the host was sent. A sandbox that does not run cannot say it.
    revision: int | None = None
    #: Whether the sandbox runs. A stopped one is given the state with its next turn.
    running: bool


PREPARE_ENVIRONMENT: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/environment/prepare",
    request=EnvironmentPrepareRequest,
    answer=PreparedEnvironment,
    refusals=WORKSPACE_REFUSALS,
    timeout_s=PREPARATION_S,
    may_start=True,
    # A script that failed would run once more.
    repeatable=False,
)
CANCEL_PREPARATION: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/environment/cancel",
    request=NoFields,
    in_query=EnvironmentCancelRequest,
    answer=PreparationCancelled,
    refusals=WORKSPACE_REFUSALS,
    timeout_s=10,
    repeatable=False,
)
READ_PREPARATION: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/environment/status",
    request=EnvironmentStatusRequest,
    answer=EnvironmentStatus,
    refusals=WORKSPACE_REFUSALS,
    # The page asks again after a few seconds.
    timeout_s=5,
    repeatable=True,
)
APPLY_SSH_ACCESS: Final = Call(
    "PUT",
    "/workspaces/{workspace_id}/ssh-access",
    request=SshAccessRequest,
    answer=SshAccessApplied,
    refusals=WORKSPACE_REFUSALS,
    timeout_s=120,
    repeatable=False,
)
