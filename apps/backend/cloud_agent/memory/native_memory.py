"""Memory made from the notes an agent's CLI keeps in its sandbox.

Claude Code keeps an *auto memory* of its own in a chat's sandbox: one
Markdown note per lesson. At the end of each settled turn the host reads those
notes and gives them here (:mod:`cloud_agent_shared.native_memories`), and
each one that makes a valid memory is imported into the chat's repository
memory with the origin ``native``
(``docs/agents/specs/2026-12-12-sandbox-memory-import.md``).

A note is Markdown with optional YAML front matter (``name``, ``description``,
``type``), whose body states the rule or fact first, then ``**Why:**`` and
``**How to apply:**`` lines. Its memory is the first of these that is a valid
memory (:func:`~cloud_agent.memory.agent_memory.normalize_memory`): the body's
first paragraph with words in it, that paragraph's first sentence, and the
front matter's ``description``. A note with a credential pattern anywhere in it
gives none: one the memory tools refuse (``CREDENTIAL``), a credential this
deployment mints (:data:`PLATFORM_CREDENTIAL`), or a value assigned to a name
ending in ``TOKEN``, ``KEY``, ``SECRET`` or ``PASSWORD`` (:data:`ASSIGNED_SECRET`).
The notes of a sandbox are shared by every member of its group, so a note may
hold a sibling chat's credentials, which the settling turn's host cannot know.

Like the memory tools, nothing here logs a note or a memory.
"""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any

from cloud_agent.accounts.tokens import ADMIN_TOKEN_PREFIX, SESSION_PREFIX
from cloud_agent.domain.agent_memory import NativeMemory
from cloud_agent.domain.user_text import CREDENTIAL, normalize_text
from cloud_agent.memory.agent_memory import memory_key, normalize_memory
from cloud_agent.tokens import MINTED_CREDENTIAL_PREFIXES
from cloud_agent_shared.native_memories import keeps_native_memory

if TYPE_CHECKING:
    from cloud_agent.ports.agent_memory import AgentMemoryRepository
    from cloud_agent_shared.native_memories import NativeMemoryNote

#: Import records kept per owner and repository: those a turn sent most recently.
IMPORT_RECORD_LIMIT = 512

#: A credential this deployment mints: a worker, host or residency credential
#: (``ajt.``, ``aht.``, ``amr.``, ``agh.``, ``amd.``), a session (``cals1.``)
#: or a named admin token (``caat1.``), spelled from the prefixes their
#: minters use.
PLATFORM_CREDENTIAL = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(
        re.escape(prefix.rstrip(".") + ".")
        for prefix in (*MINTED_CREDENTIAL_PREFIXES, SESSION_PREFIX, ADMIN_TOKEN_PREFIX)
    )
    + r")[A-Za-z0-9_-]{16,}"
)
#: A value assigned to a name ending in ``TOKEN``, ``KEY``, ``SECRET`` or
#: ``PASSWORD`` (``MCP_TOKEN=...``, ``export API_KEY=...``, ``"GH_TOKEN": ...``).
#: Anything assigned to such a name in capitals, as an environment variable is
#: named (one word, with something before the suffix: a bare ``KEY:``, as in
#: ``PRIMARY KEY: id`` or ``API KEY: in the vault``, is prose), or after ``:``
#: to one with an underscore. After ``=``, a name with an
#: underscore counts only with a value that looks like a secret: 16 or more
#: characters of a token's alphabet, a digit among them. Code such as
#: ``key=len``, ``primary_key=True`` or ``cache_key = repo + sha``, and prose
#: such as ``Key: the id``, is not one.
ASSIGNED_SECRET = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"[A-Z0-9_]+(?:TOKEN|KEY|SECRET|PASSWORD)[\"'`]?\s*[:=]\s*[\"'`]?[^\s\"'`]|"
    r"[A-Za-z0-9]*_[A-Za-z0-9_]*(?i:token|key|secret|password)[\"'`]?\s*:\s*[\"'`]?[^\s\"'`]|"
    r"[A-Za-z0-9]*_[A-Za-z0-9_]*(?i:token|key|secret|password)\s*=\s*[\"'`]?"
    r"(?=[A-Za-z_./+=-]*[0-9])[A-Za-z0-9_./+=-]{16,}"
    r")"
)

_FRONT_MATTER = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$\n?", re.DOTALL | re.MULTILINE
)
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+")
_EMPHASIS = re.compile(r"\*\*|__")
_BLOCK = re.compile(r"\s*[|>][+-]?[1-9]?\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?\u3002\uff01\uff1f])\s+")


def native_memory_digest(content: str) -> str:
    """The SHA-256 a memory's text is recorded under, case and final punctuation aside."""
    return hashlib.sha256(memory_key(content).encode("utf-8")).hexdigest()


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    """The note's front matter fields as plain strings, and its body."""
    match = _FRONT_MATTER.match(text)
    if match is None:
        return {}, text
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, separator, value = line.partition(":")
        # Top-level ``key: value`` lines only; a block scalar's text is on
        # the lines after its ``|`` or ``>``, which are not read.
        if separator and key.strip() and not key[:1].isspace() and not _BLOCK.match(value):
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, text[match.end() :]


def _has_words(text: str) -> bool:
    """Whether ``text`` holds a letter: a thematic break or a lone marker holds none."""
    return any(char.isalpha() for char in text)


def _first_paragraph(body: str) -> str:
    """The body's first paragraph with words in it, its lines joined, without markup.

    Blank lines and headings end a paragraph.
    """
    lines: list[str] = []
    for line in [*body.splitlines(), ""]:
        if line.strip() and not _HEADING.match(line):
            lines.append(_LIST_MARKER.sub("", line).strip())
            continue
        paragraph = _EMPHASIS.sub("", " ".join(lines))
        if _has_words(paragraph):
            return paragraph
        lines = []
    return ""


def holds_credential(text: str) -> bool:
    """Whether ``text`` holds a credential pattern a note may not carry."""
    text = normalize_text(text)
    return any(
        pattern.search(text) for pattern in (CREDENTIAL, PLATFORM_CREDENTIAL, ASSIGNED_SECRET)
    )


def note_memory(content: str) -> str | None:
    """The memory a Claude Code note makes, or ``None`` when it makes none."""
    if holds_credential(content):
        return None
    fields, body = _front_matter(content)
    paragraph = _first_paragraph(body)
    candidates = (
        paragraph,
        _SENTENCE_END.split(paragraph, maxsplit=1)[0],
        fields.get("description"),
    )
    for candidate in candidates:
        if not candidate or not _has_words(candidate):
            continue
        try:
            memory = normalize_memory(candidate)
        except ValueError:
            continue
        # Removing emphasis joins what it split: check the memory itself too.
        return None if holds_credential(memory) else memory
    return None


def native_memories(runtime: str, notes: list[NativeMemoryNote]) -> list[NativeMemory]:
    """The memories ``runtime``'s notes make, in the notes' order, one per note at most."""
    if not keeps_native_memory(runtime):
        return []
    memories: list[NativeMemory] = []
    for note in notes:
        content = note_memory(note.content)
        if content is not None:
            memories.append(NativeMemory(runtime=runtime, name=note.name, content=content))
    return memories


async def import_native_memories(
    repository: AgentMemoryRepository,
    *,
    job_id: str,
    attempt_id: int,
    lease_generation: int,
    runtime: str,
    notes: list[NativeMemoryNote],
) -> dict[str, Any] | None:
    """Import the memories a turn's sandbox notes make into its repository's memory.

    ``None`` when the attempt no longer holds the job's live lease. Otherwise
    what happened: ``state`` (``imported``, or why nothing was:
    ``wrong_runtime``, ``no_repository``, ``memory_off``, ``stopped``), the notes that made no
    memory (``unusable``) and, once imported, the counts by outcome.
    """
    memories = native_memories(runtime, notes)
    outcome = await repository.import_native_memories(
        job_id=job_id,
        attempt_id=attempt_id,
        lease_generation=lease_generation,
        runtime=runtime,
        memories=memories,
    )
    if outcome is None:
        return None
    return {**outcome, "unusable": len(notes) - len(memories)}


__all__ = [
    "IMPORT_RECORD_LIMIT",
    "import_native_memories",
    "native_memories",
    "native_memory_digest",
    "note_memory",
]
