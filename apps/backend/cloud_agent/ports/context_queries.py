"""Owner-scoped context reads behind the Context view and Context insights."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.context.context_dna import DnaBands
    from cloud_agent.context.context_insights import (
        ContextInsightsCursor,
        ContextSort,
        InsightsFilters,
    )
    from cloud_agent.context.context_request import RequestComposition


class ContextQueries(Protocol):
    """Read one owner's context profiles, deriving stale ones from the ledger."""

    async def thread_context(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        """The caller's conversation holding ``job_id``: its jobs and attempt profiles.

        None when the job is not the caller's or its conversation is deleted.
        Every stale attempt is derived before answering, so the view is whole.
        """
        ...

    async def insights_page(
        self,
        *,
        user_id: str,
        since: datetime,
        until: datetime,
        sort: ContextSort,
        cursor: ContextInsightsCursor | None,
        limit: int,
        refresh_attempts: int,
        refresh_events: int,
        pending_cap: int,
        filters: InsightsFilters | None = None,
    ) -> dict[str, Any]:
        """One ranked page of the owner's conversations with runs in the range.

        A bounded number of stale attempts is profiled first. The page, the
        totals and the remaining count then come from one read-only snapshot
        taken after that refresh, so they agree with each other. The first page
        (no ``cursor``) also reads the range's daily activity, the projects it
        can be filtered to, and every matching conversation's recorded
        composition; a later page reads only its own conversations'.
        """
        ...

    async def request_composition(
        self, *, job_id: str, user_id: str, event_id: int
    ) -> RequestComposition | None:
        """What the request ``event_id`` reported carried, in the caller's conversation holding ``job_id``.

        None when the conversation is not the caller's, is deleted, or has no
        request reported by that event among those its Context view lists.
        """
        ...

    async def dna_bands(
        self, *, job_id: str, user_id: str, first: int, last: int
    ) -> DnaBands | None:
        """The items of requests ``first``..``last`` (view indexes) in the caller's conversation, from one read.

        Only the requests the Context view lists have bands. None when the
        conversation is not the caller's or is deleted.
        """
        ...

    async def event_content(
        self, *, job_id: str, user_id: str, event_id: int, offset: int, limit: int
    ) -> dict[str, Any] | None:
        """A window of one stored content event's text, in the caller's conversation."""
        ...
