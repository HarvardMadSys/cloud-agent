"""Owner-scoped persistence for durable memories."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.agent_memory import MemoryTask, NativeMemory


class AgentMemoryRepository(Protocol):
    """Store one row per memory, scoped to its owner and optional repository."""

    async def list_memories(
        self, user_id: str, repo: str | None, *, archive_cursor: str | None = None
    ) -> dict[str, Any]:
        """Read one scope's active memories, at most 50 archives newest first, and its enabled setting."""
        ...

    async def add_memory(self, user_id: str, repo: str | None, content: str) -> dict[str, Any]:
        """Save a memory the owner wrote; it takes effect immediately.

        An identical active memory is reused. Reusing an agent's memory makes
        it the owner's, as an edit does, so it is never archived to make room.
        """
        ...

    async def update_memory(
        self,
        user_id: str,
        memory_id: str,
        *,
        content: str,
        repo: str | None,
        expected_version: int,
    ) -> dict[str, Any]:
        """Rewrite or move an active memory at the version the owner examined; the edit makes it manual.

        Another active memory of that scope with the same text is archived, and
        names this one in ``superseded_by``.
        """
        ...

    async def delete_memory(self, user_id: str, memory_id: str, *, expected_version: int) -> None:
        """Delete one memory permanently at the version the owner examined."""
        ...

    async def restore_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an archived memory active again, within its scope's limit.

        When an active memory already says the same, that one is returned and
        the archived copy is deleted.
        """
        ...

    async def approve_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an imported memory that waits for approval active, within its scope's limit.

        It stays marked as imported. An approved earlier version of the same
        note is archived in its favour, and names it in ``superseded_by``. When
        an active memory already says the same, that one takes its place and
        gains its sources.
        """
        ...

    async def set_memory_enabled(
        self, user_id: str, repo: str | None, enabled: bool
    ) -> dict[str, Any]:
        """Turn one scope's memory on or off; its memories are kept either way."""
        ...

    async def set_native_import(self, user_id: str, repo: str, enabled: bool) -> dict[str, Any]:
        """Turn importing the repository's sandbox notes on or off; imported memories stay."""
        ...

    async def native_import_enabled(self, user_id: str, repo: str | None) -> bool:
        """Whether a turn in ``repo`` gives its sandbox notes: its memory and importing are on."""
        ...

    async def memory_projects(self, user_id: str) -> list[str]:
        """Repositories the owner worked in or keeps memories or a switch for."""
        ...

    async def clear_memories(self, user_id: str, repo: str | None) -> None:
        """Delete every memory in one scope, archived ones included."""
        ...

    async def task_memories(self, user_id: str, repo: str | None) -> dict[str, Any]:
        """Return the active memories a task in ``repo`` follows, newest first per scope.

        Project memories come only from that repository; a scope whose memory
        is turned off contributes nothing. Within a scope the most recently
        written or edited come first, so a prompt that cannot fit them all
        leaves out the oldest.
        """
        ...

    async def mark_memories_used(self, user_id: str, memory_ids: list[str]) -> None:
        """Record that these memories were given to a task."""
        ...

    async def save_agent_memory(
        self, task: MemoryTask, content: str, *, all_projects: bool
    ) -> dict[str, Any]:
        """Save a memory an agent wrote during ``task``, while its attempt runs.

        It belongs to the task's repository unless ``all_projects`` is set or
        the task has none. An identical active memory gains this task as a
        source instead of a copy.
        """
        ...

    async def replace_agent_memory(
        self, task: MemoryTask, memory_id: str, content: str
    ) -> dict[str, Any]:
        """Replace a memory the task can see with new text, archiving the old one.

        The replacement keeps the old memory's scope, and the archived memory
        names it in ``superseded_by`` so the owner can undo the change.
        """
        ...

    async def archive_agent_memory(self, task: MemoryTask, memory_id: str) -> dict[str, Any]:
        """Archive a memory the task can see; the owner can restore it."""
        ...

    async def import_native_memories(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        memories: list[NativeMemory],
    ) -> dict[str, Any] | None:
        """Import the memories a turn's sandbox notes make into the job's repository.

        Unless its owner turned importing off for that repository (a turn's
        claim says whether to send notes, and the owner may switch it since).
        ``None`` when the attempt no longer holds the job's live lease, and the
        state ``wrong_runtime`` when the notes are not those of the job's own
        agent, ``runtime``: a chat imports only notes its own agent keeps.
        Otherwise what happened, by ``state`` and counts. Each text imported
        into the repository once, under any name, is recorded and never
        imported again, so what the owner does with it sticks.
        """
        ...

    async def purge_memories(self) -> None:
        """Forget archives older than the retention period, in bounded transactions and a bounded pass."""
        ...
