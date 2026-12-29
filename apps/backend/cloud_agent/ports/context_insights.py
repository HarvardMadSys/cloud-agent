"""Port: an owner's conversations compared by what their model requests carried."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.context_insights import (
        ContextRange,
        ContextRanking,
        ContextSort,
        RankingPlace,
    )


class ContextInsights(Protocol):
    """Ranks the conversations of a range."""

    async def ranking(
        self, runs: ContextRange, *, sort: ContextSort, after: RankingPlace | None, limit: int
    ) -> ContextRanking:
        """``limit`` conversations with runs in the range, after the place that a page ended at.

        The page and the sums come from one moment. The first page also has what every matching
        conversation adds up to by day, by project and by the kinds of its texts.
        """
        ...
