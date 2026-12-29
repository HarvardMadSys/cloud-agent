"""Reads the calls of an owner's conversation that ran commands or worked on files."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.tool_calls import (
        CallOutput,
        CommandCall,
        ConversationCalls,
        FileCall,
        ToolCall,
    )


class ToolCalls(Protocol):
    """A conversation is named by one of its turns. None for one that is not the owner's."""

    async def commands(
        self, job_id: str, *, user_id: str, limit: int, chars: int
    ) -> ConversationCalls[CommandCall] | None:
        """The newest ``limit`` calls that ran a command, each with ``chars`` of the command."""
        ...

    async def outputs(
        self, calls: Sequence[ToolCall], *, user_id: str, chars: int
    ) -> list[CallOutput]:
        """What each of ``calls`` gave back, up to ``chars`` of it."""
        ...

    async def file_calls(
        self, job_id: str, *, user_id: str, limit: int
    ) -> ConversationCalls[FileCall] | None:
        """The newest ``limit`` calls that may have worked on files."""
        ...
