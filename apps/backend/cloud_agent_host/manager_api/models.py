"""Request bodies the Sandbox Manager validates, shared with the runner's client."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field

from cloud_agent_host.member_setup.history_program import RESTORE_POINT
from cloud_agent_shared.contract.manager_start import (
    SharedResidentLaunchConfig,
    SharedSandboxIdentityRequest,
)


class SharedStopTurnRequest(BaseModel):
    """The control plane's Stop for the turn of the attempt ``owner`` (``attempt:<id>``)."""

    owner: str = Field(..., min_length=1, max_length=128)


class SharedInputRequest(BaseModel):
    """The control plane's message for one member's running turn.

    A member now leased to anyone but ``owner`` (``attempt:<id>``) does not take it.
    """

    owner: str = Field(..., min_length=1, max_length=128)
    message_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=100_000)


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
    start_seq: int = Field(..., ge=0)
    point: str | None = Field(None, pattern=RESTORE_POINT)


class SharedForkPrompt(BaseModel):
    """The prompt of the turn to fork at (``cloud_agent_shared.fork_prompt.ForkPrompt``)."""

    length: int = Field(..., ge=1)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    nth: int = Field(..., ge=1)
    of: int = Field(..., ge=1)
    interrupted_to: int = Field(..., ge=0)
    interrupted_after: int = Field(..., ge=0)


class SharedForkRequest(SharedSandboxIdentityRequest):
    """Prompt-free fork-only request for one member of a shared sandbox."""

    operation_id: str = Field(..., min_length=1, max_length=256)
    source_native_session_id: str = Field(..., min_length=1, max_length=512)
    source_native_turn_no: int = Field(..., ge=1, le=100_000)
    #: The highest number of a turn of the source. Absent from an older control plane.
    latest_native_turn_no: int | None = Field(None, ge=1)
    #: How many interrupted turns have a number up to the source turn's, and how many a higher one.
    interrupted_to: int = Field(0, ge=0)
    interrupted_after: int = Field(0, ge=0)
    #: Sent for Claude Code alone, whose history is searched for it.
    prompt: SharedForkPrompt | None = None
    target_thread_id: str = Field(..., min_length=1, max_length=256)
    target_slot_id: int = Field(..., ge=0, le=127)
    source_launch: SharedResidentLaunchConfig
    target_launch: SharedResidentLaunchConfig
    #: Absent for a new chat in the source's own sandbox.
    copy_to: SharedForkCopy | None = None


class SharedForkEndRequest(BaseModel):
    """One failed Fork of a member, and the child it was to make."""

    operation_id: str = Field(..., min_length=1, max_length=256)
    target_thread_id: str = Field(..., min_length=1, max_length=256)


class SharedInitialArchiveRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation whose prepared workspace becomes the baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
    base_sha: str = Field(..., min_length=7, max_length=64)


class SharedInitialArchiveStatusRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation checking for a crash-committed baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
