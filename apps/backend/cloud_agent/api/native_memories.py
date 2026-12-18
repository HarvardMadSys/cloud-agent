"""The notes an agent's CLI keeps in its sandbox, which a host gives at the end of a turn.

A host sends the notes a chat's Claude Code keeps in its auto memory at each
settled turn (``POST /v1/agent/worker/jobs/{job_id}/native-memories``), and
each one that makes a valid memory is imported into the chat's repository
memory (:mod:`cloud_agent.memory.native_memory`). It is part of the worker
surface (:mod:`cloud_agent.api.worker`) and fenced the same way: only the
attempt holding the job's live lease is heard, and an attempt that lost it is
answered 409. A host sends notes only when the turn's claim says to: its
repository's owner has not turned importing off. A job that cannot import,
because it has no repository, its repository's memory or importing is off, or
it was stopped, is answered 200 with why, never 409, which a host takes for a
lost lease. A refusal never repeats a note.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from fastapi import APIRouter, Depends, Header
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._sensitive_routes import SensitiveRoute, validation_answer
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.worker import _lease_lost, _match_job, _worker_claims
from cloud_agent.memory.native_memory import import_native_memories
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_MAX_NOTES,
    NATIVE_MEMORY_MAX_TOTAL_BYTES,
    NativeMemoryNote,
    keeps_native_memory,
)

if TYPE_CHECKING:
    from fastapi.responses import JSONResponse

    from cloud_agent.ports.agent_memory import AgentMemoryRepository


class _Storage(Protocol):
    agent_memory: AgentMemoryRepository


class _WorkerNativeMemoryRoute(HostBodyLimitRoute, SensitiveRoute):
    """A host's bounded body; a refusal says where and why, never what was sent."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        """The input-free 422."""
        assert isinstance(exc, RequestValidationError)
        return validation_answer(exc.errors())


worker_router = APIRouter(prefix="/v1/agent", route_class=_WorkerNativeMemoryRoute)


class WorkerNativeMemoriesRequest(BaseModel):
    """The notes a chat's agent keeps in its sandbox, as the turn left them."""

    model_config = ConfigDict(extra="forbid")

    #: The agent whose notes these are.
    runtime: str = Field(..., pattern=r"^[a-z][a-z0-9-]{0,31}$")
    #: The most recently modified notes, oldest first.
    notes: list[NativeMemoryNote] = Field(..., max_length=NATIVE_MEMORY_MAX_NOTES)

    @model_validator(mode="after")
    def _bounded(self) -> WorkerNativeMemoriesRequest:
        # Characters, not bytes: a note's UTF-8 is never shorter, and the
        # character a host puts in place of one it cannot send is one too.
        if sum(len(note.content) for note in self.notes) > NATIVE_MEMORY_MAX_TOTAL_BYTES:
            raise ValueError("The notes are longer together than a host sends.")
        if len({note.name for note in self.notes}) != len(self.notes):
            raise ValueError("Each note is named once.")
        return self


class WorkerNativeMemoriesResponse(BaseModel):
    """What became of the notes.

    ``state`` is ``imported``, or why nothing was: the chat has no repository
    (``no_repository``), its repository's memory is off (``memory_off``), its
    owner turned importing off for that repository (``import_off``), or the
    job was stopped or its chat deleted (``stopped``). Once imported, how many
    notes made a new memory (``imported``), replaced their own earlier import
    (``replaced``), matched an active memory (``linked``), were imported
    before (``known``), or found the repository's memory full of the owner's
    own (``full``). ``unusable`` notes made no memory.
    """

    state: Literal["imported", "no_repository", "memory_off", "import_off", "stopped"]
    imported: int = 0
    replaced: int = 0
    linked: int = 0
    known: int = 0
    full: int = 0
    unusable: int = 0


@worker_router.post(
    "/worker/jobs/{job_id}/native-memories", response_model=WorkerNativeMemoriesResponse
)
async def worker_import_native_memories(
    job_id: str,
    body: WorkerNativeMemoriesRequest,
    authorization: str | None = Header(None),
    store: _Storage | None = Depends(get_storage),
) -> WorkerNativeMemoriesResponse:
    """Import the memories a turn's sandbox notes make into its chat's repository memory."""
    storage = require_store(store)
    claims = _worker_claims(authorization)
    _match_job(claims, job_id)
    if not keeps_native_memory(body.runtime):
        raise typed_error(
            422, "native_memory_runtime", "The platform imports no notes this agent keeps."
        )
    outcome = await import_native_memories(
        storage.agent_memory,
        job_id=job_id,
        attempt_id=claims["attempt_id"],
        lease_generation=claims["lease_generation"],
        runtime=body.runtime,
        notes=body.notes,
    )
    if outcome is None:
        raise _lease_lost()
    if outcome["state"] == "wrong_runtime":
        # Only a chat's own agent's notes: Claude Code's notes are never
        # imported from another agent's chat.
        raise typed_error(422, "native_memory_runtime", "This job's agent keeps no such notes.")
    return WorkerNativeMemoriesResponse(**outcome)


__all__ = [
    "WorkerNativeMemoriesRequest",
    "WorkerNativeMemoriesResponse",
    "worker_router",
]
