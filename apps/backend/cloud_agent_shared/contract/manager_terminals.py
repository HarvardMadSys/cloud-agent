"""What the control plane asks a host's Sandbox Manager about terminals.

They are a chat's, or that of a sign-in in a sandbox of its own, before a chat exists.
"""

from __future__ import annotations

from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent_shared.contract.call import (
    CONFLICT,
    INVALID,
    NOT_FOUND,
    UNAVAILABLE,
    Bytes,
    Call,
    MeasuredFlag,
    MeasuredStages,
    MeasuredText,
    NoFields,
    readable_or,
)
from cloud_agent_shared.contract.manager_environment import PREPARATION_S
from cloud_agent_shared.contract.manager_members import CONFLICTS
from cloud_agent_shared.contract.manager_workspaces import (
    MALFORMED,
    OWNER_PLACES,
    TERMINAL_REFUSALS,
    TOO_LARGE,
    TOO_MANY,
    WORKSPACE_REFUSALS,
)
from cloud_agent_shared.environment import (  # noqa: TC001 — Pydantic resolves the types.
    BoundEnvironment,
)

#: How long the control plane waits for a terminal that needs no environment to be prepared.
OPEN_WITHOUT_PREPARATION_S: Final = 30.0


def _unset(value: object) -> bool:
    return value is None


class TerminalSignIn(BaseModel):
    """The member whose own agent CLI a sign-in terminal runs its login command for.

    The terminal runs nothing else: no shell, no environment, no credential.
    """

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    runtime_version: str | None = Field(None, max_length=128)
    slot_id: int = Field(..., ge=0, le=127)
    thread_id: str = Field(..., min_length=1, max_length=128)
    #: Whether the deployment keeps this agent's sign-ins across the owner's chats.
    keep: bool = False


class TerminalCreateRequest(BaseModel):
    """Dimensions and fixed environment for one interactive terminal."""

    model_config = ConfigDict(extra="forbid")
    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)
    environment: BoundEnvironment | None = Field(None, repr=False, exclude_if=_unset)
    action_id: str | None = Field(None, max_length=80, exclude_if=_unset)
    run_id: str | None = Field(None, max_length=80, exclude_if=_unset)
    #: A member's sign-in, instead of a shell or an action.
    sign_in: TerminalSignIn | None = Field(None, exclude_if=_unset)


class TerminalFollowRequest(BaseModel):
    """What a terminal wrote after one of its events, and what it writes from then on."""

    #: The number of the last event that the viewer has.
    after: int = Field(0, ge=0)


class TerminalInputRequest(BaseModel):
    """One bounded base64-encoded terminal input chunk."""

    data: str = Field(..., min_length=1, max_length=88_000)


class TerminalResizeRequest(BaseModel):
    """A validated PTY window size."""

    rows: int = Field(..., ge=2, le=200)
    cols: int = Field(..., ge=20, le=500)


class TerminalCoordinationRequest(BaseModel):
    """The turn owning one suspension token, so fork siblings never thaw each other's."""

    job_id: str = Field(..., min_length=1, max_length=128)


class EphemeralSignInCreateRequest(BaseModel):
    """Start one disposable pre-task sign-in container for a kept-login agent."""

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    runtime_version: str | None = Field(None, max_length=128)
    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)


class SharedNewSignInRequest(BaseModel):
    """Take the sign-in the owner just made in a chat's Terminal."""

    model_config = ConfigDict(extra="forbid")
    runtime_id: str = Field(..., min_length=1, max_length=64)
    slot_id: int = Field(..., ge=0, le=127)


class TerminalState(BaseModel):
    """One terminal, without anything that it wrote."""

    id: str
    shell: str
    state: str
    cwd: str
    rows: int
    cols: int
    #: The number of its newest event.
    last_seq: int


class TerminalOutput(TerminalState):
    """One terminal and the end of what it wrote, with the environment's secrets masked."""

    output: str = ""
    #: ``None`` while it runs, and when nobody saw how it ended.
    exit_code: int | None = None


class OpenedTerminal(TerminalOutput):
    """A terminal that was opened.

    An action that was run before is not run again. The answer is what became of it, and only that
    one has an ``output`` and an ``exit_code``.
    """

    #: What the host measured, for a request whose measurement selects it.
    profiling_call_id: MeasuredText = None
    profiling_recorded: MeasuredFlag = False
    profiling_operation: MeasuredText = None
    profiling_truncated: MeasuredFlag = False
    stages: MeasuredStages = Field(default_factory=list)


class TerminalList(BaseModel):
    """The terminals of a workspace, and what the host allows of them."""

    terminals: list[TerminalState]
    max_sessions: int
    max_input_bytes: int
    #: As in :class:`OpenedTerminal`.
    profiling_call_id: MeasuredText = None
    profiling_recorded: MeasuredFlag = False
    profiling_operation: MeasuredText = None
    profiling_truncated: MeasuredFlag = False
    stages: MeasuredStages = Field(default_factory=list)


class TerminalsSuspended(BaseModel):
    """How many terminals a turn's suspension found."""

    ok: bool
    suspended: int


class TerminalsResumed(BaseModel):
    """How many terminals run again: none while another turn still suspends them."""

    ok: bool
    resumed: int


class StartedSignIn(TerminalState):
    """The terminal of a sign-in that has a sandbox of its own."""

    runtime_id: str


class HarvestedSignIn(BaseModel):
    """The login file that a finished sign-in left, if it left one."""

    changed: bool
    #: The owner's credential: never log it.
    content: str | None = Field(None, repr=False)
    digest: str | None = None


class TakenSignIn(BaseModel):
    """The login that a chat's owner made in its Terminal, if it is a new one."""

    changed: bool
    #: The owner's credential: never log it.
    content: str | None = Field(None, repr=False)
    #: In whole seconds since 1970.
    signed_in_at: int | None = None


class ClosedSignIn(BaseModel):
    """A sign-in whose sandbox was removed."""

    id: str
    state: str


# What a caller reads that uses only a part of an answer. A fault in the rest must not change what it
# does, so these have the fields that it uses and no other.


class TerminalId(BaseModel):
    """The part of :class:`TerminalState` by which a terminal is closed."""

    id: str


class TerminalIds(BaseModel):
    """That part of :class:`TerminalList`."""

    terminals: list[TerminalId]


class OpenedShell(TerminalState):
    """The part of :class:`OpenedTerminal` that a terminal has which runs no action."""

    profiling_call_id: MeasuredText = None
    profiling_recorded: MeasuredFlag = False
    profiling_operation: MeasuredText = None
    profiling_truncated: MeasuredFlag = False
    stages: MeasuredStages = Field(default_factory=list)


class ActionOutput(BaseModel):
    """The part of :class:`TerminalOutput` that is the result of an environment's action."""

    state: str
    output: str = ""
    exit_code: int | None = None


class StartedAction(ActionOutput):
    """The same part of :class:`OpenedTerminal`, with the terminal that the action runs in."""

    id: str


class SignInScreen(BaseModel):
    """The part of :class:`StartedSignIn` that the page of the sign-in shows."""

    id: str
    state: str
    rows: int
    cols: int
    last_seq: int


class FinishedSignIn(BaseModel):
    """The part of :class:`HarvestedSignIn` that is stored."""

    changed: bool
    #: The owner's credential: never log it.
    content: str | None = Field(None, repr=False)

    @model_validator(mode="after")
    def _names_its_login(self) -> Self:
        # Read as "no login", it would have the sandbox removed that still holds one.
        if self.changed and self.content is None:
            raise ValueError("a new sign-in without its login")
        return self


class NewSignIn(FinishedSignIn):
    """The part of :class:`TakenSignIn` that is stored."""

    #: Without it the login counts as made when it is stored. The host has marked it as taken, so it
    #: is kept also when this is wrong.
    signed_in_at: Annotated[int | None, readable_or(lambda: None)] = None


OPEN_TERMINAL: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/terminals",
    request=TerminalCreateRequest,
    answer=OpenedTerminal,
    refusals=TERMINAL_REFUSALS,
    # The host first runs what is left of the environment's scripts.
    timeout_s=PREPARATION_S,
    may_start=True,
    places=OWNER_PLACES,
    # A second one would open a second terminal, except for an action.
    repeatable=False,
)
LIST_TERMINALS: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/terminals",
    request=NoFields,
    answer=TerminalList,
    refusals=TERMINAL_REFUSALS,
    timeout_s=30,
    repeatable=True,
)
FOLLOW_TERMINAL: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/terminals/{terminal_id}/stream",
    request=TerminalFollowRequest,
    answer=Bytes,
    refusals=TERMINAL_REFUSALS,
    # It lasts as long as the viewer stays.
    timeout_s=None,
    repeatable=True,
)
TYPE_INTO_TERMINAL: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/terminals/{terminal_id}/input",
    request=TerminalInputRequest,
    answer=TerminalState,
    refusals=TERMINAL_REFUSALS,
    # A program may take a minute to read a large paste, and the host then says how it ended.
    timeout_s=75,
    places=OWNER_PLACES,
    # It would be typed twice.
    repeatable=False,
)
RESIZE_TERMINAL: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/terminals/{terminal_id}/resize",
    request=TerminalResizeRequest,
    answer=TerminalState,
    refusals=TERMINAL_REFUSALS,
    timeout_s=30,
    places=OWNER_PLACES,
    repeatable=True,
)
READ_TERMINAL_OUTPUT: Final = Call(
    "GET",
    "/workspaces/{workspace_id}/terminals/{terminal_id}/output",
    request=NoFields,
    answer=TerminalOutput,
    refusals=TERMINAL_REFUSALS,
    timeout_s=30,
    places=OWNER_PLACES,
    repeatable=True,
)
CLOSE_TERMINAL: Final = Call(
    "DELETE",
    "/workspaces/{workspace_id}/terminals/{terminal_id}",
    request=NoFields,
    answer=TerminalState,
    refusals=TERMINAL_REFUSALS,
    timeout_s=30,
    # Places of its own, as on the host: a terminal closes while the chat's other requests wait.
    places="close {workspace_id}",
    repeatable=True,
)
#: From the control plane. ``job_id`` is the turn that prepares the workspace, or a name of the
#: control plane's own while it ends an account's access.
SUSPEND_TERMINALS: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/terminals/suspend",
    request=TerminalCoordinationRequest,
    answer=TerminalsSuspended,
    refusals=TERMINAL_REFUSALS,
    timeout_s=60,
    repeatable=True,
)
#: Ends the suspension of that name. The terminals go on once nothing holds them.
RESUME_TERMINALS: Final = Call(
    "POST",
    "/workspaces/{workspace_id}/terminals/resume",
    request=TerminalCoordinationRequest,
    answer=TerminalsResumed,
    refusals=TERMINAL_REFUSALS,
    timeout_s=60,
    repeatable=True,
)

#: Of the sign-ins that have a sandbox of their own.
_SIGN_IN_REFUSALS: Final = (
    *CONFLICTS,
    NOT_FOUND,
    CONFLICT,
    MALFORMED,
    TOO_LARGE,
    TOO_MANY,
    INVALID,
    UNAVAILABLE,
)
START_SIGN_IN: Final = Call(
    "POST",
    "/subscription-sign-ins",
    request=EphemeralSignInCreateRequest,
    answer=StartedSignIn,
    refusals=_SIGN_IN_REFUSALS,
    timeout_s=60,
    # It would start a second sandbox.
    repeatable=False,
)
FOLLOW_SIGN_IN: Final = Call(
    "GET",
    "/subscription-sign-ins/{session_id}/stream",
    request=TerminalFollowRequest,
    answer=Bytes,
    refusals=_SIGN_IN_REFUSALS,
    timeout_s=None,
    repeatable=True,
)
TYPE_INTO_SIGN_IN: Final = Call(
    "POST",
    "/subscription-sign-ins/{session_id}/input",
    request=TerminalInputRequest,
    answer=TerminalState,
    refusals=_SIGN_IN_REFUSALS,
    timeout_s=15,
    repeatable=False,
)
HARVEST_SIGN_IN: Final = Call(
    "POST",
    "/subscription-sign-ins/{session_id}/harvest",
    request=NoFields,
    answer=HarvestedSignIn,
    refusals=_SIGN_IN_REFUSALS,
    timeout_s=60,
    # The sandbox keeps the file until it is removed.
    repeatable=True,
)
CANCEL_SIGN_IN: Final = Call(
    "DELETE",
    "/subscription-sign-ins/{session_id}",
    request=NoFields,
    answer=ClosedSignIn,
    refusals=_SIGN_IN_REFUSALS,
    timeout_s=60,
    # The second one finds no sign-in, which its caller takes for removed.
    repeatable=False,
)
TAKE_NEW_SIGN_IN: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/new-sign-in",
    request=SharedNewSignInRequest,
    answer=TakenSignIn,
    refusals=WORKSPACE_REFUSALS,
    timeout_s=60,
    places="{thread_id}",
    # The host marks the login as taken, and the next one finds nothing new.
    repeatable=False,
)
