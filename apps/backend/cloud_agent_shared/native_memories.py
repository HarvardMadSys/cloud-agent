"""The notes an agent's CLI keeps in its sandbox, imported as durable memory.

The host reads Claude Code's auto memory at the end of each settled turn of a
chat with a repository, and the control plane imports each note
(``docs/agents/specs/2026-12-12-sandbox-memory-import.md``). Both hold a note to
the limits here.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

#: The runtimes whose CLI keeps notes of its own in the sandbox by default.
NATIVE_MEMORY_RUNTIMES = frozenset({"claude-code"})
#: The most notes one turn's end reads, the most recently modified.
NATIVE_MEMORY_MAX_NOTES = 64
#: The largest note read.
NATIVE_MEMORY_MAX_NOTE_BYTES = 16 * 1024
#: The most bytes of notes one turn's end reads in all.
NATIVE_MEMORY_MAX_TOTAL_BYTES = 256 * 1024
NATIVE_MEMORY_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.md$"
#: Claude Code's index, which holds no note of its own.
NATIVE_MEMORY_INDEX = "MEMORY.md"

_NAME = re.compile(NATIVE_MEMORY_NAME_PATTERN)


def keeps_native_memory(runtime_id: str) -> bool:
    """Whether ``runtime_id``'s CLI keeps notes in the sandbox that are imported."""
    return runtime_id in NATIVE_MEMORY_RUNTIMES


def is_note_name(name: str) -> bool:
    """Whether ``name`` is a note's file name, and not the index."""
    return name != NATIVE_MEMORY_INDEX and _NAME.fullmatch(name) is not None


class NativeMemoryNote(BaseModel):
    """One note as the host read it: its file name and its text."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(..., pattern=NATIVE_MEMORY_NAME_PATTERN)
    #: Repository-controlled text: only a memory made from it is stored.
    content: str = Field(..., min_length=1, max_length=NATIVE_MEMORY_MAX_NOTE_BYTES, repr=False)
