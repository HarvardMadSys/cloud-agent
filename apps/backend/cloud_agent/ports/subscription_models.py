"""Port: the models each owner's own vendor sign-in offers, as its agent's CLI listed them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence


class SubscriptionModelRepository(Protocol):
    """Persist, per owner and agent, the models the owner's signed-in CLI last listed.

    Written only from a host's report on a job that runs on that agent's
    subscription; read for the owner's own composer. Every read is scoped to
    ``user_id``.
    """

    async def record_listed_models(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        models: Sequence[str],
    ) -> bool:
        """Replace the job owner's list for ``runtime``; whether it was heard.

        Not heard (``False``) when the attempt no longer holds its job's live
        lease, or its job does not run on ``runtime``'s subscription.
        """
        ...

    async def listed_models(self, *, user_id: str) -> dict[str, tuple[str, ...]]:
        """The owner's lists, by runtime; an agent nothing was listed for is absent."""
        ...


__all__ = ["SubscriptionModelRepository"]
