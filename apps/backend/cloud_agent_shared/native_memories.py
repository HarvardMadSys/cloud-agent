"""The notes an agent's CLI keeps in its sandbox, imported as durable memory.

Claude Code keeps an *auto memory* of its own: one Markdown note per lesson,
with a ``MEMORY.md`` index, in ``<config dir>/projects/<project>/memory/``.
At the end of each settled turn of a chat with a repository, the host reads
those notes as the turn's member, and the control plane imports each one as a
durable memory of that repository
(``docs/agents/specs/2026-12-12-sandbox-memory-import.md``).

Both sides share what a note may be: its name, its size and how many travel
at once. The host reads no more than this, and the control plane refuses
more. Which directory a runtime keeps its notes in is the host's to know,
and how a note becomes a memory the control plane's.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

#: The runtimes whose CLI keeps notes of its own in the sandbox by default.
NATIVE_MEMORY_RUNTIMES = frozenset({"claude-code"})
#: The most notes one turn's end reads, the most recently modified.
NATIVE_MEMORY_MAX_NOTES = 64
#: The largest note read. Claude Code's notes are a few lines each.
NATIVE_MEMORY_MAX_NOTE_BYTES = 16 * 1024
#: The most bytes of notes one turn's end reads in all.
NATIVE_MEMORY_MAX_TOTAL_BYTES = 256 * 1024
#: A note's file name: letters, digits, ``.``, ``_`` and ``-``, ending ``.md``.
NATIVE_MEMORY_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.md$"
#: Claude Code's index of its notes, which holds no note of its own.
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
    #: Repository-controlled text, never shown whole: only a memory made from
    #: it is stored.
    content: str = Field(..., min_length=1, max_length=NATIVE_MEMORY_MAX_NOTE_BYTES, repr=False)


__all__ = [
    "NATIVE_MEMORY_INDEX",
    "NATIVE_MEMORY_MAX_NOTES",
    "NATIVE_MEMORY_MAX_NOTE_BYTES",
    "NATIVE_MEMORY_MAX_TOTAL_BYTES",
    "NATIVE_MEMORY_NAME_PATTERN",
    "NATIVE_MEMORY_RUNTIMES",
    "NativeMemoryNote",
    "is_note_name",
    "keeps_native_memory",
]
