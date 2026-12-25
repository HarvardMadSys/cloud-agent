"""Port: owners' own vendor sign-ins, kept across their chats, one per agent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How a copy of a chat's login fared: stored, or one the row held before
#: (``kept`` either way: the chat marks its login with it); refused because
#: another chat changed the kept one since the copy's base; or not heard,
#: because the attempt no longer holds its job's lease, or the job is not the
#: owner's (``lease_lost``), or its job does not run on that agent's
#: subscription.
KeepOutcome = Literal["kept", "conflict", "lease_lost", "not_subscription"]


class SubscriptionLoginRepository(Protocol):
    """Persist each owner's kept sign-in to each agent.

    ``login_ciphertext`` is encrypted by the caller and never answered to an
    owner. A row whose login and digest are both ``None`` is a sign-in its
    owner forgot. Every owner read and write is scoped to ``user_id``.
    """

    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        """The owner's row for ``runtime``: ``login_ciphertext``, ``login_digest``, ``updated_at``.

        ``None`` when nothing was ever kept for them.
        """
        ...

    async def keep_login(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        ciphertext: str,
        digest: str,
        base_digest: str | None,
    ) -> KeepOutcome:
        """Store a chat's login for the owner of the job that ran on it.

        Only the attempt holding the job's live lease, on a host still
        enrolled, whose job runs on ``runtime``'s subscription, is heard. The
        login replaces the kept one when there is none, when ``base_digest``
        is ``None`` (a chat holding no kept one: its own new sign-in), or when
        ``base_digest`` is the kept one's. Otherwise another chat changed the
        kept one since this chat took it, or its owner forgot it, and that
        stands. A copy the row held before and has since replaced or
        forgotten changes nothing, and is answered ``kept``: given again by a
        chat whose marker was not written, it must not undo a Forget or a
        newer refresh. The kept one itself, given again, is stored again,
        under the current key.
        """
        ...

    async def keep_owner_login(
        self,
        *,
        user_id: str,
        job_id: str | None = None,
        runtime: str,
        ciphertext: str,
        digest: str,
    ) -> KeepOutcome:
        """Store a sign-in the owner just made, as a new one.

        When ``job_id`` is named, heard only for a job of ``user_id``'s (``lease_lost`` otherwise)
        that runs on ``runtime``'s subscription. When ``job_id`` is ``None`` (a pre-task sign-in
        made before any chat exists), stored directly for ``user_id`` and ``runtime``. Decided as
        :meth:`keep_login` decides a copy with no base: the latest sign-in wins, and a copy the
        row held before changes nothing.
        """
        ...

    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        """Each agent the owner has a kept sign-in to, by ``runtime``."""
        ...

    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        """Forget the owner's kept sign-in, leaving its tombstone; ``False`` when none was kept."""
        ...

    async def upsert_snapshot(
        self,
        *,
        user_id: str,
        runtime: str,
        account_label: str | None = None,
        plan_tier: str | None = None,
        windows: Sequence[dict[str, Any]] | None = None,
        merge_windows: bool = False,
    ) -> None:
        """Create or update the owner's non-secret account and quota snapshot for ``runtime``.

        ``None`` fields leave the stored value untouched. When ``account_label`` changes to a
        different account and ``windows`` is ``None``, stale quota windows from the previous
        account are cleared. When ``merge_windows`` is true, incoming windows update matching
        ``id`` entries and preserve other windows; otherwise ``windows`` replaces the stored list.
        """
        ...

    async def record_job_snapshot(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str | None = None,
        account_label: str | None = None,
        plan_tier: str | None = None,
        windows: Sequence[dict[str, Any]] | None = None,
        merge_windows: bool = False,
    ) -> bool:
        """Upsert a snapshot for the owner of a leased subscription turn; whether it was heard.

        Heard only from the attempt holding the job's live lease on an enrolled host whose job
        runs on its agent's subscription (and matches ``runtime`` when specified).
        """
        ...

    async def record_job_rate_limit(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        info: Any,
    ) -> bool:
        """Parse and record a passive CLI ``rate_limit`` payload for a leased subscription turn.

        Resolves the job owner and runtime under the attempt's live lease fence, parses ``info``
        according to that runtime's CLI schema, and upserts the non-secret snapshot. Returns
        ``False`` when the lease is lost, the job is not on a subscription, or ``info`` carries
        no usable quota or plan data.
        """
        ...

    async def list_snapshots(self, *, user_id: str) -> list[dict[str, Any]]:
        """Every subscription snapshot stored for ``user_id``, in ``runtime`` order."""
        ...

    async def delete_snapshot(self, *, user_id: str, runtime: str) -> bool:
        """Delete the owner's stored snapshot for ``runtime``; ``False`` when none existed."""
        ...
