"""A user's own GitHub token, kept usable: decrypted, and renewed before it lapses.

Which repositories a user may work on is asked of GitHub *as that user* (see
:mod:`cloud_agent.source_control.entitlement`), so every entitlement check needs a token that
still works — including the ones the GitHub relay and the goal controller make
hours after the user last looked at the page.

An App that expires user tokens hands out eight-hour access tokens and
single-use refresh tokens. Two callers renewing at once would spend the same
refresh token, and GitHub would refuse the second: the connection both were
keeping would be gone. So a renewal is taken under a lease on the account row,
the way the MCP credential refresh is. A refresh whose write the generation
fence rejects is a loss: reconnect or disconnect moved the row, and the token
just obtained was not stored, so it is not returned.

Spending the refresh token also retires the access token it renews: GitHub
honours neither once the refresh is used. So nobody is handed the current token
while a renewal of it is in flight. It would stop working under them, and the
GitHub relay, finding it refused, would forget the account if that landed
before the renewal's write. A caller due a renewal waits for the one in flight
instead, and waits without a database connection: every request the user makes
in the five minutes before expiry asks, and the pool is everyone's.

- In one process, every caller for a user shares one renewal, so a burst of
  relay requests renews once and the rest await its outcome.
- Across processes, the renewal holds the account lock that connect and
  disconnect take, for its claim, its GitHub call and its fenced write. A
  renewal in another process that finds the lock taken gives its connection
  back and tries again until the lock is free, then claims under it. If the
  lock is still held after a lease, the caller gets a retryable
  :class:`UserTokenUnavailable`, never the current token.

Only the renewal itself keeps a connection across the GitHub call, because the
lock lives on it and disconnect needs it held: disconnect revokes the whole
grant with the token it finds, and a token a concurrent refresh had just
retired would not revoke the grant that refresh renewed. A lock that is free
while the lease is live means the last attempt failed or its process died: the
current token is used while it still works, and the lease lapses into the next
attempt. That is the only way a due token is handed out: from under the
caller's own lock, after its claim found nothing to do.
"""

from __future__ import annotations

import asyncio
import enum
import functools
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger
from cloud_agent.source_control.github_app import UserAuthorizationRevoked

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.ports import SourceControlRepository
    from cloud_agent.ports.source_control import GitHubAccountSession

logger = get_logger(__name__)

#: Renew this long before expiry, so a token read now still works for the
#: GitHub calls made with it.
_RENEW_BEFORE = timedelta(minutes=5)
#: Room after the provider deadline for response parsing, encryption, and the
#: fenced database write. The lease remains live through that final write.
_REFRESH_LEASE_DB_MARGIN_SECONDS = 30
#: How long a caller that lost the race waits for the winner's token.
_WAIT_ATTEMPTS = 10
_WAIT_INTERVAL_S = 0.3
#: How often a renewal tries the account lock again while another session
#: holds it. It holds no connection in between.
_LOCK_POLL_INTERVAL_S = 0.1
#: What a renewal's wait for the account lock is measured on.
_clock = time.monotonic


class UserTokenUnavailable(Exception):
    """No token can be handed out until a renewal finishes. Try again.

    The token lapsed and no renewal landed in time, another session held the
    account lock for longer than a lease, or shutdown stopped the renewal. None
    of these is a reason to reconnect.
    """


@dataclass(frozen=True)
class LiveUserToken:
    """A token that speaks as the user now, and the stored form it came from.

    The ciphertext identifies *which* stored token this was: if GitHub then
    refuses it, only that one is forgotten — not a newer one a reconnect or a
    renewal wrote in the meantime.
    """

    value: str
    ciphertext: str


class _Lost(enum.Enum):
    """The renewal was not this caller's to make, or the fence refused its write."""

    LOST = enum.auto()


#: This process's renewal in flight, per user. The callers that need one while
#: it runs await it, rather than each waiting on the account lock. Shutdown
#: waits for them (:func:`drain_github_renewals`) before the App's client and
#: the pool close.
_renewals: dict[str, asyncio.Task[LiveUserToken | None]] = {}


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _refresh_lease_seconds(request_timeout_s: float) -> int:
    """Keep the lease live past the snapshotted provider deadline."""
    return max(
        1,
        math.ceil(request_timeout_s + _REFRESH_LEASE_DB_MARGIN_SECONDS),
    )


def _renewal_due(account: Mapping[str, Any]) -> bool:
    """Whether the stored token is within the renewal window, or past it."""
    expires = _aware(account.get("access_expires_at"))
    return expires is not None and expires - _RENEW_BEFORE <= datetime.now(UTC)


def _stored(account: Mapping[str, Any], cipher: Any) -> LiveUserToken:
    ciphertext = account["access_token_ciphertext"]
    return LiveUserToken(cipher.decrypt(ciphertext), ciphertext)


async def user_access_token(
    user_id: str, *, store: SourceControlRepository, app_credentials: Any
) -> LiveUserToken | None:
    """A token that speaks as this user now, or ``None`` if they must reconnect.

    ``None`` is settled: there is no stored token (a connection made before
    tokens were kept), GitHub refused to renew it, or the account was
    disconnected while this refresh was in flight. A renewal lost to another
    caller that has not finished yet raises :class:`UserTokenUnavailable`.

    Every caller due a renewal in this process shares one. The caller that
    started it sees its failure. The others share its ``None`` (GitHub refused
    the refresh token) or a retryable :class:`UserTokenUnavailable`, and take
    part in the next renewal after any other failure.

    ``store`` must be the pool-backed repository. The renewal outlives this
    call: it keeps the store of the caller that started it, and the callers
    that join it rely on that store too. An account session bound to one
    connection hands that connection back to the pool when its holder's block
    ends. The types already refuse one: a bound session leaves storage only as
    a :class:`GitHubAccountSession`, which is not a
    :class:`SourceControlRepository`.
    """
    account = await store.get_github_account(user_id=user_id)
    if not account or not account.get("access_token_ciphertext"):
        return None
    if not _renewal_due(account):
        return _stored(account, app_credentials.cipher)
    renewal, started = _join_renewal(user_id, store=store, app_credentials=app_credentials)
    try:
        return await _shared_outcome(renewal)
    except UserTokenUnavailable:
        raise
    except Exception as exc:
        if started:
            raise
        logger.debug(
            "agent_github_user_token_renewal_rejoined",
            exc_info=exc,
            extra={
                "event": "agent_github_user_token_renewal_rejoined",
                "error_type": type(exc).__name__,
            },
        )
    # The renewal this caller joined failed, perhaps while another session
    # held the lock. Only a renewal under its own lock may settle for the
    # current token, so the next one decides, and its outcome is the answer.
    renewal, _ = _join_renewal(user_id, store=store, app_credentials=app_credentials)
    return await _shared_outcome(renewal)


async def _shared_outcome(renewal: asyncio.Task[LiveUserToken | None]) -> LiveUserToken | None:
    """The renewal's result, with neither side's cancellation reaching the other.

    Shielded: a caller that goes away must cancel neither the renewal the
    others await nor a refresh whose spent token only its write can save. A
    renewal stopped from outside, as by shutdown, reaches its callers as a
    retryable failure, not as a cancellation none of them asked for.
    """
    try:
        return await asyncio.shield(renewal)
    except asyncio.CancelledError:
        caller = asyncio.current_task()
        if renewal.cancelled() and (caller is None or not caller.cancelling()):
            raise UserTokenUnavailable("the GitHub token renewal was interrupted") from None
        raise


def _join_renewal(
    user_id: str, *, store: SourceControlRepository, app_credentials: Any
) -> tuple[asyncio.Task[LiveUserToken | None], bool]:
    """This process's renewal for the user, and whether this call started it."""
    loop = asyncio.get_running_loop()
    renewal = _renewals.get(user_id)
    if renewal is not None and not renewal.done() and renewal.get_loop() is loop:
        return renewal, False
    renewal = loop.create_task(
        _renew(user_id, store=store, app_credentials=app_credentials),
        name="github-user-token-renewal",
    )
    _renewals[user_id] = renewal
    renewal.add_done_callback(functools.partial(_forget_renewal, user_id))
    return renewal, True


def _forget_renewal(user_id: str, renewal: asyncio.Task[LiveUserToken | None]) -> None:
    if _renewals.get(user_id) is renewal:
        del _renewals[user_id]
    if not renewal.cancelled():
        # Retrieved here too: every caller may have gone before it ended.
        renewal.exception()


async def drain_github_renewals(*, timeout_s: float) -> tuple[int, int]:
    """Wait up to ``timeout_s`` for this process's renewals still in flight.

    For shutdown, while the App's client and the pool their refresh and write
    need are still open. Only waits: a renewal still running when the time is
    up is left as it is.

    Returns:
        How many renewals finished in time, and how many were left running.
    """
    loop = asyncio.get_running_loop()
    pending = [
        renewal
        for renewal in _renewals.values()
        if not renewal.done() and renewal.get_loop() is loop
    ]
    if not pending:
        return 0, 0
    finished, running = await asyncio.wait(pending, timeout=max(timeout_s, 0.0))
    return len(finished), len(running)


async def _renew(
    user_id: str, *, store: SourceControlRepository, app_credentials: Any
) -> LiveUserToken | None:
    outcome = await _refresh_when_unlocked(user_id, store=store, app_credentials=app_credentials)
    if outcome is not _Lost.LOST:
        return outcome
    # Lost only under this renewal's own lock, so no renewal was in flight to
    # retire the current token. Poll only after releasing the lock; a refresh
    # or reconnect needs that same lock to publish what this caller awaits.
    return await _await_renewal(user_id, store=store, cipher=app_credentials.cipher)


async def _refresh_when_unlocked(
    user_id: str, *, store: SourceControlRepository, app_credentials: Any
) -> LiveUserToken | _Lost | None:
    """Refresh holding the account lock, or wait for whoever holds it to let go.

    The holder is another process's renewal, or a connect or disconnect. Each
    look is one try of the lock, on a connection held only for the try. Once
    the lock is free, the claim made under it finds what the holder left: a
    renewed token, none, or a failed attempt's lease. While someone else
    holds it the current token is never the answer, since it may be the one
    their refresh retires. A wait that outlasts a lease, within which a
    renewal finishes or loses its lease, means the lock changed hands or its
    holder is stuck, so the caller is told to try again.
    """
    give_up_at = _clock() + _refresh_lease_seconds(float(app_credentials.request_timeout_s))
    while True:
        async with store.try_serialize_github_account(user_id=user_id) as account_store:
            if account_store is not None:
                return await _refresh(user_id, account_store, app_credentials=app_credentials)
        if _clock() >= give_up_at:
            raise UserTokenUnavailable("the user's GitHub token is being renewed elsewhere")
        await asyncio.sleep(_LOCK_POLL_INTERVAL_S)


async def _refresh(
    user_id: str, account_store: GitHubAccountSession, *, app_credentials: Any
) -> LiveUserToken | _Lost | None:
    """Claim the lease and spend the refresh token, holding the account lock."""
    cipher = app_credentials.cipher
    # Settings may change while the committed claim or provider call is in
    # flight. One snapshot must size both or a newly increased HTTP timeout
    # could outlive the lease protecting this single-use refresh token.
    refresh_timeout_s = float(app_credentials.request_timeout_s)
    claim = await account_store.claim_github_token_refresh(
        user_id=user_id,
        lease_seconds=_refresh_lease_seconds(refresh_timeout_s),
        margin_seconds=int(_RENEW_BEFORE.total_seconds()),
    )
    if claim is None:
        return _Lost.LOST
    try:
        tokens = await app_credentials.refresh_user_token(
            cipher.decrypt(claim["refresh_token_ciphertext"]),
            timeout_s=refresh_timeout_s,
        )
    except UserAuthorizationRevoked:
        await account_store.clear_github_tokens(
            user_id=user_id,
            access_token_ciphertext=claim["access_token_ciphertext"],
        )
        logger.info(
            "agent_github_user_token_revoked",
            extra={"event": "agent_github_user_token_revoked", "stage": "refresh"},
        )
        return None
    ciphertext = cipher.encrypt(tokens.access_token)
    if await account_store.store_github_tokens(
        user_id=user_id,
        refresh_generation=claim["refresh_generation"],
        access_token_ciphertext=ciphertext,
        access_expires_at=tokens.access_expires_at,
        refresh_token_ciphertext=(
            cipher.encrypt(tokens.refresh_token) if tokens.refresh_token else None
        ),
        refresh_expires_at=tokens.refresh_expires_at,
    ):
        return LiveUserToken(tokens.access_token, ciphertext)
    return _Lost.LOST


async def _await_renewal(
    user_id: str, *, store: SourceControlRepository, cipher: Any
) -> LiveUserToken | None:
    """Read the row until another caller's renewal lands, or the old token will do."""
    for attempt in range(_WAIT_ATTEMPTS):
        account = await store.get_github_account(user_id=user_id)
        if not account or not account.get("access_token_ciphertext"):
            return None
        expires = _aware(account.get("access_expires_at"))
        if expires is None or expires > datetime.now(UTC):
            ciphertext = account["access_token_ciphertext"]
            return LiveUserToken(cipher.decrypt(ciphertext), ciphertext)
        if attempt + 1 < _WAIT_ATTEMPTS:
            await asyncio.sleep(_WAIT_INTERVAL_S)
    raise UserTokenUnavailable("the user's GitHub token is being renewed")


async def forget_revoked_token(
    user_id: str, token: LiveUserToken, *, store: SourceControlRepository
) -> None:
    """Forget a token GitHub refused outright, so the user reconnects."""
    await store.clear_github_tokens(user_id=user_id, access_token_ciphertext=token.ciphertext)
    logger.info(
        "agent_github_user_token_revoked",
        extra={"event": "agent_github_user_token_revoked", "stage": "request"},
    )


__all__ = [
    "LiveUserToken",
    "UserTokenUnavailable",
    "drain_github_renewals",
    "forget_revoked_token",
    "user_access_token",
]
