"""Who writes a durable memory, and what a sandbox's own notes give to import."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryTask:
    """The running attempt an agent writes memory from, as its token names it."""

    user_id: str
    job_id: str
    attempt_id: int
    lease_generation: int
    residency_generation: int | None = None


@dataclass(frozen=True)
class NativeMemory:
    """A memory made from a note an agent's CLI keeps in its sandbox, to import."""

    #: The runtime whose CLI keeps the note.
    runtime: str
    #: The note's file name, which a changed version of the note keeps.
    name: str
    #: The memory, already a valid one (``normalize_memory``).
    content: str
