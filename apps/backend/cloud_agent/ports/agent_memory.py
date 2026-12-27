"""Owner-scoped persistence for durable memories."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.agent_memory import MemoryTask, NativeMemory


class AgentMemoryRepository(Protocol):
    """Store one row per memory, scoped to its owner and optional repository."""

    async def list_memories(
        self,
        user_id: str,
        repo: str | None,
        *,
        project_id: str | None = None,
        archive_cursor: str | None = None,
    ) -> dict[str, Any]:
        """Read one scope's active memories, at most 50 archives newest first, and its enabled setting."""
        ...

    async def add_memory(
        self,
        user_id: str,
        repo: str | None,
        content: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Save a memory the owner wrote; it takes effect immediately.

        Raises:
            ProjectNotFound: ``project_id`` names no active project of the owner's. The other
                writes that take one refuse it alike, but an edit may stay in a deleted project.
        """
        ...

    async def update_memory(
        self,
        user_id: str,
        memory_id: str,
        *,
        content: str,
        repo: str | None,
        project_id: str | None = None,
        expected_version: int,
    ) -> dict[str, Any]:
        """Rewrite or move an active memory at the version the owner examined; the edit makes it manual."""
        ...

    async def delete_memory(self, user_id: str, memory_id: str, *, expected_version: int) -> None:
        """Delete one memory permanently at the version the owner examined."""
        ...

    async def restore_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an archived memory active again, within its scope's limit."""
        ...

    async def approve_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an imported memory that waits for approval active, within its scope's limit."""
        ...

    async def set_memory_enabled(
        self,
        user_id: str,
        repo: str | None,
        enabled: bool,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn one scope's memory on or off; its memories are kept either way."""
        ...

    async def set_native_import(
        self,
        user_id: str,
        repo: str | None,
        enabled: bool,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn importing the repository's or project's sandbox notes on or off."""
        ...

    async def native_import_enabled(
        self,
        user_id: str,
        repo: str | None,
        *,
        project_id: str | None = None,
    ) -> bool:
        """Whether a turn gives its sandbox notes: its memory and importing are on."""
        ...

    async def memory_projects(self, user_id: str) -> list[str]:
        """Repositories the owner worked in or keeps memories or a switch for."""
        ...

    async def memory_named_projects(self, user_id: str) -> list[dict[str, str]]:
        """Active Named Projects the owner created or keeps memories/switches for."""
        ...

    async def clear_memories(
        self, user_id: str, repo: str | None, *, project_id: str | None = None
    ) -> None:
        """Delete every memory in one scope, archived ones included."""
        ...

    async def task_memories(
        self, user_id: str, repo: str | None, *, project_id: str | None = None
    ) -> dict[str, Any]:
        """Return the active memories a task follows, newest first per scope."""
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
