"""Port: owners' own vendor sign-ins, kept across their chats, one per agent."""

from __future__ import annotations

from typing import Any, Literal, Protocol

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

    async def hold_sign_in_slot(self, *, slot_id: str, host: str, max_s: float) -> bool:
        """Count a sign-in made before a task as one slot of ``host``, for at most ``max_s``.

        ``False``, with nothing held, when the host takes no new sandbox now or has no slot free.
        """
        ...

    async def release_sign_in_slot(self, *, slot_id: str) -> None:
        """Give the slot back once its sandbox is gone, and let the host claim work for it."""
        ...

    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        """Each agent the owner has a kept sign-in to, by ``runtime``."""
        ...

    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        """Forget the owner's kept sign-in, leaving its tombstone; ``False`` when none was kept."""
        ...
