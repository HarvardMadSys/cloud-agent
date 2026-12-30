"""What the control plane asks a host's Sandbox Manager about a chat's agent session.

These are its registration, its Forks, and Stop, messages and answers for the turn that runs.
``owner`` names the attempt (``attempt:<id>``) whose turn is meant. A later attempt's turn is not
touched: that is an answer, and no refusal.
"""

from __future__ import annotations

from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.contract.call import (
    INVALID,
    UNAVAILABLE,
    Call,
    ProvedCount,
    ProvedFlag,
    ProvedText,
)
from cloud_agent_shared.contract.manager_files import RESTORE_POINT
from cloud_agent_shared.contract.manager_members import CONFLICTS, GONE
from cloud_agent_shared.contract.manager_start import (  # noqa: TC001 — pydantic resolves it.
    SharedResidentLaunchConfig,
)
from cloud_agent_shared.sandbox_manager_wire import SharedGroupIdentity
from cloud_agent_shared.shared_protocol import FORK_FILES_MARGIN_S, FORK_FILES_S

#: How long a registration waits, also for the group's own step that it finds under way.
REGISTRATION_S: Final = 60.0
FORK_S: Final = 180.0
#: The child can install the chat's plugins before its agent starts.
FORK_WITH_PLUGINS_S: Final = 960.0
END_FORK_S: Final = 20.0


class RegisteredGroup(BaseModel):
    """The group whose members the host knows now."""

    ok: bool
    sandbox_id: str
    member_count: int


class SharedStopTurnRequest(BaseModel):
    """The control plane's Stop for the turn of the attempt ``owner``."""

    owner: str = Field(..., min_length=1, max_length=128)


class StoppedTurn(BaseModel):
    """Whether the host interrupted a turn: it has none of an attempt that did not begin or ended."""

    interrupted: bool


class Interrupted(BaseModel):
    """The part of :class:`StoppedTurn` that a caller goes by. Only a true one means a turn."""

    interrupted: ProvedFlag = None


class SharedInputRequest(BaseModel):
    """The control plane's message for one member's running turn."""

    owner: str = Field(..., min_length=1, max_length=128)
    message_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=100_000)


class TurnTook(BaseModel):
    """Whether the turn took a message or an answer, or one of ``INPUT_REFUSALS``."""

    accepted: bool
    reason: str | None = None


class SaidOfInput(BaseModel):
    """:class:`TurnTook` as its callers read it. Without a readable ``accepted`` nobody knows."""

    accepted: ProvedFlag = None
    reason: ProvedText = None


class SharedQuestionsRequest(BaseModel):
    """Which attempt's agent asks."""

    owner: str = Field(..., min_length=1, max_length=128)


class PendingQuestions(BaseModel):
    """What the turn's agent waits to have answered."""

    #: Each in the form that its runtime's driver gave it. The type of the owner's answer checks it.
    questions: list[dict[str, Any]]


class SharedQuestionAnswerRequest(BaseModel):
    """A bounded native-question reply for one exact activation owner."""

    owner: str = Field(..., min_length=1, max_length=128)
    request_id: str = Field(..., min_length=1, max_length=128)
    answers: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[list[Annotated[str, Field(max_length=10_000)]], Field(max_length=20)],
    ] = Field(default_factory=dict, max_length=10)
    reject: bool = False


class SharedForkCopy(BaseModel):
    """The sandbox of its own that a Fork gives the new chat (``workspace_copy.CopyRequest``)."""

    sandbox_id: str = Field(..., min_length=1, max_length=256)
    #: The start fence its row in the control plane begins with.
    start_seq: int = Field(..., ge=0)
    #: The restore point its files go to; as they are now without one.
    point: str | None = Field(None, pattern=RESTORE_POINT)


class SharedForkPrompt(BaseModel):
    """The prompt of the turn to fork at (``cloud_agent_shared.fork_prompt.ForkPrompt``)."""

    length: int = Field(..., ge=1)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    nth: int = Field(..., ge=1)
    of: int = Field(..., ge=1)
    interrupted_to: int = Field(..., ge=0)
    interrupted_after: int = Field(..., ge=0)


class SharedForkRequest(SharedGroupIdentity):
    """Prompt-free fork-only request for one member of a shared sandbox.

    Its ``start_seq`` is the start fence that the Fork took, as it may start the source.
    """

    operation_id: str = Field(..., min_length=1, max_length=256)
    source_native_session_id: str = Field(..., min_length=1, max_length=512)
    source_native_turn_no: int = Field(..., ge=1, le=100_000)
    #: The highest number of a turn of the source, for a history that is compared with it.
    latest_native_turn_no: int | None = Field(None, ge=1)
    #: How many interrupted turns have a number up to the source turn's, and how many a higher one.
    interrupted_to: int = Field(0, ge=0)
    interrupted_after: int = Field(0, ge=0)
    #: Sent for Claude Code alone, whose history is searched for it.
    prompt: SharedForkPrompt | None = None
    target_thread_id: str = Field(..., min_length=1, max_length=256)
    target_slot_id: int = Field(..., ge=0, le=127)
    #: A host refuses a launch with a field that it does not know. So the sender gives each as an
    #: object with the fields that it needs, and not as this type, which would name them all.
    source_launch: SharedResidentLaunchConfig
    target_launch: SharedResidentLaunchConfig
    #: Absent for a new chat in the source's own sandbox.
    copy_to: SharedForkCopy | None = Field(None, exclude_if=lambda copy: copy is None)


class CopiedSandbox(BaseModel):
    """The sandbox that the new chat got."""

    sandbox_id: str
    container_id: str
    container_name: str
    #: ``point`` if its files are those of the point that was asked for, or ``now``.
    files: str


class ForkReceipt(BaseModel):
    """The child that a Fork made, and what it was made from.

    The control plane stores it and compares it with the Fork that it prepared.
    """

    model_config = ConfigDict(serialize_by_alias=True)

    operation_id: str
    sandbox_id: str
    sandbox_generation: int
    container_id: str
    runtime_id: str
    runtime_version: str | None
    source_thread_id: str
    source_native_session_id: str
    target_thread_id: str
    target_native_session_id: str
    target_resident_slot_id: int
    source_process_generation: int
    source_residency_generation: int
    target_process_generation: int
    target_residency_generation: int
    resident_state: str
    #: The new chat's own sandbox; it shares the source's without one. A host that cannot copy
    #: files does not say it.
    copied: CopiedSandbox | None = Field(None, alias="copy")


class RecordedCopy(CopiedSandbox):
    """The same with what is only stored of it as the host said it."""

    container_name: Any = None
    files: Any = None


class RecordedFork(ForkReceipt):
    """:class:`ForkReceipt` as the control plane reads it.

    Strict, since each value is compared with the Fork that was prepared. What is only stored is as
    the host said it.
    """

    model_config = ConfigDict(strict=True)

    resident_state: Any = None
    copied: RecordedCopy | None = Field(None, alias="copy")


class SharedForkEndRequest(BaseModel):
    """One failed Fork of a member, and the child it was to make."""

    operation_id: str = Field(..., min_length=1, max_length=256)
    target_thread_id: str = Field(..., min_length=1, max_length=256)


class EndedFork(BaseModel):
    """Whether the Fork is over. It is not while a request of it, or its child's turn, runs."""

    ended: bool


class LeftOfMember(BaseModel):
    """The part of ``MemberState`` that says whether a member still has a process."""

    residency_generation: ProvedCount = None
    busy: ProvedFlag = None
    terminal_count: ProvedCount = None


class ForkOver(BaseModel):
    """:class:`EndedFork` as the control plane reads it. Only a true one ends the Fork."""

    ended: ProvedFlag = None


REGISTER_GROUP: Final = Call(
    "POST",
    # Of the chat that the sandbox was made for.
    "/shared-sandboxes/{thread_id}/register",
    request=SharedGroupIdentity,
    answer=RegisteredGroup,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE, INVALID),
    timeout_s=REGISTRATION_S,
    # Each request of the owner's for the workspace sends it first.
    repeatable=True,
)
STOP_TURN: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/stop-turn",
    request=SharedStopTurnRequest,
    answer=StoppedTurn,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    # The owner waits, and the runner hears of the Stop with its next heartbeat.
    timeout_s=5,
    repeatable=True,
)
GIVE_INPUT: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/input",
    request=SharedInputRequest,
    answer=TurnTook,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=30,
    # The turn takes a ``message_id`` once.
    repeatable=True,
)
READ_QUESTIONS: Final = Call(
    "GET",
    "/shared-sandboxes/{thread_id}/questions",
    request=SharedQuestionsRequest,
    answer=PendingQuestions,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=30,
    repeatable=True,
)
ANSWER_QUESTION: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/questions",
    request=SharedQuestionAnswerRequest,
    answer=TurnTook,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=30,
    # The first one ends the question, and a second is told that it came too late.
    repeatable=False,
)
FORK_SESSION: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/fork",
    request=SharedForkRequest,
    answer=ForkReceipt,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE, INVALID),
    # Most Forks have less, as neither plugins nor files take time.
    timeout_s=FORK_WITH_PLUGINS_S + FORK_FILES_S + FORK_FILES_MARGIN_S,
    # The host finds the child that an earlier request of the operation made.
    repeatable=True,
)
END_FORK: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/fork/end",
    request=SharedForkEndRequest,
    answer=EndedFork,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=END_FORK_S,
    # Once a Fork is over, the host runs no request of it, also one that arrives late.
    repeatable=True,
)
