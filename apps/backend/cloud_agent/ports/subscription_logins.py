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

        ``previous_digests`` too, the copies it held before, and ``signed_in_at``, when the owner
        last signed in or forgot. ``None`` when nothing was ever kept for them.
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
        signed_in_at: int | None,
    ) -> KeepOutcome:
        """Store a chat's login for the owner of the job that ran on it.

        Only the attempt holding the job's live lease, on a host still
        enrolled, whose job runs on ``runtime``'s subscription, is heard. The
        login replaces the kept one when there is none, when ``base_digest``
        is the kept one's, or when it is a new sign-in: ``signed_in_at`` then
        says when it was made, in whole seconds since 1970, and is ``None``
        for a refresh. The owner's latest sign-in or Forget wins, and a new
        sign-in older than that is refused and remembered, so that its chat
        drops it. A new sign-in sent again names the file it was first sent
        as in ``base_digest``: when the row held that one, it counts as a
        refresh of it. Otherwise another chat changed the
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
        signed_in_at: int,
    ) -> KeepOutcome:
        """Store a sign-in the owner made at ``signed_in_at``, as a new one.

        When ``job_id`` is named, heard only for a job of ``user_id``'s (``lease_lost`` otherwise)
        that runs on ``runtime``'s subscription. When ``job_id`` is ``None`` (a pre-task sign-in
        made before any chat exists), stored directly for ``user_id`` and ``runtime``. Decided as
        :meth:`keep_login` decides a new sign-in: the latest one wins, and a copy the row held
        before changes nothing.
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
