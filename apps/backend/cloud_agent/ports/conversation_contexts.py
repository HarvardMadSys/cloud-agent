"""Port: what the model requests of an owner's conversation carried."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.attempt_timing import AttemptTiming
    from cloud_agent.domain.conversation_context import (
        CarriedTexts,
        ContextOverview,
        RequestContext,
        Side,
        SpanText,
    )


class ConversationContexts(Protocol):
    """Reads one conversation, named by any of its turns.

    Every answer comes from one moment. It is None for a conversation that is not the user's or was
    deleted, and for a request or a text that is not in it.
    """

    async def overview(self, job_id: str, *, user_id: str, newest: int) -> ContextOverview | None:
        """The conversation with its ``newest`` requests."""
        ...

    async def carried(
        self, job_id: str, *, user_id: str, first: int, last: int
    ) -> CarriedTexts | None:
        """The texts that the requests with the indices ``first`` to ``last`` carried."""
        ...

    async def request(
        self, job_id: str, *, user_id: str, answer: tuple[int, int], previews: int
    ) -> RequestContext | None:
        """The request that ``answer`` answered, with a preview of its ``previews`` largest texts."""
        ...

    async def times(self, job_id: str, *, user_id: str) -> list[AttemptTiming] | None:
        """What the time of each attempt went to, for those that recorded any."""
        ...

    async def text(
        self,
        job_id: str,
        *,
        user_id: str,
        span: tuple[int, int],
        side: Side,
        offset: int,
        limit: int,
    ) -> SpanText | None:
        """``limit`` characters after the first ``offset`` of what a span was given or gave."""
        ...
