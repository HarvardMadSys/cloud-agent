"""The notes an agent's CLI keeps in its sandbox, which a host gives at the end of a turn.

A job that cannot import is answered 200 with why, never 409, which a host takes
for a lost lease.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.worker import _lease_lost, _worker_claims
from cloud_agent.memory.native_memory import import_native_memories
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_MAX_NOTES,
    NATIVE_MEMORY_MAX_TOTAL_BYTES,
    NativeMemoryNote,
    keeps_native_memory,
)

if TYPE_CHECKING:
    from cloud_agent.ports.agent_memory import AgentMemoryRepository


class _Storage(Protocol):
    agent_memory: AgentMemoryRepository


class _WorkerNativeMemoryRoute(HostBodyLimitRoute, SensitiveRoute):
    """A host's bounded body; a refusal never repeats what was sent."""


worker_router = APIRouter(prefix="/v1/agent", route_class=_WorkerNativeMemoryRoute)


class WorkerNativeMemoriesRequest(BaseModel):
    """The notes a chat's agent keeps in its sandbox, as the turn left them."""

    model_config = ConfigDict(extra="forbid")

    runtime: str = Field(..., pattern=r"^[a-z][a-z0-9-]{0,31}$")
    #: The most recently modified notes, oldest first.
    notes: list[NativeMemoryNote] = Field(..., max_length=NATIVE_MEMORY_MAX_NOTES)

    @model_validator(mode="after")
    def _bounded(self) -> WorkerNativeMemoriesRequest:
        # Characters, not bytes: a note's UTF-8 is never shorter.
        if sum(len(note.content) for note in self.notes) > NATIVE_MEMORY_MAX_TOTAL_BYTES:
            raise ValueError("The notes are longer together than a host sends.")
        if len({note.name for note in self.notes}) != len(self.notes):
            raise ValueError("Each note is named once.")
        return self


class WorkerNativeMemoriesResponse(BaseModel):
    """What became of the notes: ``state`` says why nothing was imported, the counts what was.

    ``imported`` made a new memory, ``replaced`` its own earlier import, ``linked``
    matched an active memory, ``known`` was imported before, ``full`` met a full
    memory and ``unusable`` made none.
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
    claims = _worker_claims(authorization, job_id)
    if not keeps_native_memory(body.runtime):
        raise typed_error(
            422, "native_memory_runtime", "The platform imports no notes this agent keeps."
        )
    outcome = await import_native_memories(
        storage.agent_memory,
        job_id=job_id,
        **claims,
        runtime=body.runtime,
        notes=body.notes,
    )
    if outcome is None:
        raise _lease_lost()
    if outcome["state"] == "wrong_runtime":
        raise typed_error(422, "native_memory_runtime", "This job's agent keeps no such notes.")
    return WorkerNativeMemoriesResponse(**outcome)
