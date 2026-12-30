"""A user's own GitHub token, kept usable: decrypted, and renewed before it lapses.

An App that expires user tokens hands out eight-hour access tokens and
single-use refresh tokens. A renewal is taken under a lease on the account row;
one whose write the generation fence rejects is a loss, because a reconnect or
disconnect moved the row. See :mod:`cloud_agent.source_control.token_renewal`
for how callers share a renewal.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.domain.provider_address import provider_address
from cloud_agent.logging_utils import get_logger
from cloud_agent.source_control.github_app import UserAuthorizationRevoked
from cloud_agent.source_control.token_renewal import (
    Lost,
    SharedRotations,
    refresh_lease_seconds,
    when_unlocked,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from contextlib import AbstractAsyncContextManager

    from cloud_agent.source_control.account_sessions import GitHubAccountSession

logger = get_logger(__name__)

#: Renew this long before expiry, so a token read now still works for the
#: GitHub calls made with it.
_RENEW_BEFORE = timedelta(minutes=5)
#: How long a caller that lost the race waits for the winner's token.
_WAIT_ATTEMPTS = 10
_WAIT_INTERVAL_S = 0.3


#: What a chat says while its owner's token is for another address (:func:`address_changed`).
ADDRESS_CHANGED = (
    "The address of GitHub was changed. Connect GitHub again in Settings → Integrations."
)


class UserTokenStore(Protocol):
    """What reading and renewing a user's token asks of ``Storage.source_control``."""

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the GitHub account this user connected, if any."""
        ...

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        """Forget a token GitHub no longer honours, unless it was replaced meanwhile."""
        ...

    def try_serialize_github_account(
        self, *, user_id: str
    ) -> AbstractAsyncContextManager[GitHubAccountSession | None]:
        """Take the lock on one user's GitHub authorization if it is free now, else ``None``."""
        ...


class UserTokenUnavailable(Exception):
    """No token can be handed out until a renewal finishes: try again, do not reconnect."""


@dataclass(frozen=True)
class LiveUserToken:
    """A token that speaks as the user now, and the stored form it came from.

    If GitHub then refuses it, only that stored token is forgotten, not a newer one.
    """

    value: str
    ciphertext: str


#: This process's renewals in flight.
_renewals: SharedRotations[LiveUserToken | None] = SharedRotations(
    "github_user_token_renewal",
    unavailable=UserTokenUnavailable,
    interrupted="the GitHub token renewal was interrupted",
    settled=(UserTokenUnavailable,),
)
drain_github_renewals = _renewals.drain


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _renewal_due(account: Mapping[str, Any]) -> bool:
    expires = _aware(account.get("access_expires_at"))
    return expires is not None and expires - _RENEW_BEFORE <= datetime.now(UTC)


def connected_elsewhere(account: Mapping[str, Any], app_credentials: Any) -> bool:
    """Whether the user connected while another address of the GitHub API was set.

    Their token is not sent to the present one: they connect again. It stays stored, and is good
    again once the former address is.
    """
    return provider_address(account["connected_to"]) != provider_address(
        app_credentials.api_address
    )


async def address_changed(user_id: str, *, store: UserTokenStore, app_credentials: Any) -> bool:
    """Whether the user has a token that is held back because it is for another address."""
    account = await store.get_github_account(user_id=user_id)
    return bool(
        account
        and account.get("access_token_ciphertext")
        and connected_elsewhere(account, app_credentials)
    )


def _usable(account: Mapping[str, Any] | None, app_credentials: Any) -> Mapping[str, Any] | None:
    """The account, if it has a token that may be sent to the present address."""
    if not account or not account.get("access_token_ciphertext"):
        return None
    return None if connected_elsewhere(account, app_credentials) else account


def _stored(account: Mapping[str, Any], cipher: Any) -> LiveUserToken:
    ciphertext = account["access_token_ciphertext"]
    return LiveUserToken(cipher.decrypt(ciphertext), ciphertext)


async def user_access_token(
    user_id: str, *, store: UserTokenStore, app_credentials: Any
) -> LiveUserToken | None:
    """A token that speaks as this user now, or ``None`` if they must reconnect.

    ``None`` is settled: there is no stored token, it is for another address
    (:func:`connected_elsewhere`), GitHub refused to renew it, or the account
    was disconnected while the refresh was in flight. A renewal
    that has not finished yet raises :class:`UserTokenUnavailable`. A stored token
    this deployment's key cannot read raises
    :class:`~cloud_agent.source_control.source_control.SourceControlError`.
    """
    account = _usable(await store.get_github_account(user_id=user_id), app_credentials)
    if account is None:
        return None
    # Read also when a renewal is due: the renewal would fail on the same key, once per lease, and
    # leave every other caller waiting for it.
    stored = _stored(account, app_credentials.cipher)
    if not _renewal_due(account):
        return stored
    return await _renewals.token(
        user_id, lambda: _renew(user_id, store=store, app_credentials=app_credentials)
    )


async def _renew(
    user_id: str, *, store: UserTokenStore, app_credentials: Any
) -> LiveUserToken | None:
    outcome = await when_unlocked(
        lambda: store.try_serialize_github_account(user_id=user_id),
        lambda session: _refresh(user_id, session, app_credentials=app_credentials),
        wait_s=refresh_lease_seconds(app_credentials.request_timeout_s),
        busy=UserTokenUnavailable("the user's GitHub token is being renewed elsewhere"),
    )
    if outcome is not Lost.LOST:
        return outcome
    # Lost only under this renewal's own lock, so no renewal was in flight to
    # retire the current token. Poll only after releasing the lock; a refresh
    # or reconnect needs that same lock to publish what this caller awaits.
    return await _await_renewal(user_id, store=store, app_credentials=app_credentials)


async def _refresh(
    user_id: str, account_store: GitHubAccountSession, *, app_credentials: Any
) -> LiveUserToken | Lost | None:
    """Claim the lease and spend the refresh token, holding the account lock."""
    cipher = app_credentials.cipher
    # Settings may change while the committed claim or provider call is in
    # flight. One snapshot must size both or a newly increased HTTP timeout
    # could outlive the lease protecting this single-use refresh token.
    refresh_timeout_s = float(app_credentials.request_timeout_s)
    claim = await account_store.claim_github_token_refresh(
        user_id=user_id,
        lease_seconds=refresh_lease_seconds(refresh_timeout_s),
        margin_seconds=int(_RENEW_BEFORE.total_seconds()),
    )
    if claim is None:
        return Lost.LOST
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
    return Lost.LOST


async def _await_renewal(
    user_id: str, *, store: UserTokenStore, app_credentials: Any
) -> LiveUserToken | None:
    """Read the row until another caller's renewal lands, or the old token will do."""
    for attempt in range(_WAIT_ATTEMPTS):
        account = _usable(await store.get_github_account(user_id=user_id), app_credentials)
        if account is None:
            return None
        expires = _aware(account.get("access_expires_at"))
        if expires is None or expires > datetime.now(UTC):
            return _stored(account, app_credentials.cipher)
        if attempt + 1 < _WAIT_ATTEMPTS:
            await asyncio.sleep(_WAIT_INTERVAL_S)
    raise UserTokenUnavailable("the user's GitHub token is being renewed")


async def forget_revoked_token(
    user_id: str, token: LiveUserToken, *, store: UserTokenStore
) -> None:
    """Forget a token GitHub refused outright, so the user reconnects."""
    await store.clear_github_tokens(user_id=user_id, access_token_ciphertext=token.ciphertext)
    logger.info(
        "agent_github_user_token_revoked",
        extra={"event": "agent_github_user_token_revoked", "stage": "request"},
    )
