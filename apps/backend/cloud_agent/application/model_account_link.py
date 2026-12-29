"""One account at a service that both signs people in here and serves their models.

Where the configured sign-in provider and the model provider that makes accounts are one
service (:func:`shared_provider`), an owner has one account there:

- the account a one-click setup makes becomes the owner's linked one
  (:class:`OwnerLink`, which ``model_sign_in.create_account`` uses);
- an owner who links an account of their own allows it, on the provider's page, to serve
  their models, and :func:`use_linked_account` moves their models to it;
- :func:`open_account` answers where the owner takes over the account made for them.

Accounts are never matched by an email or any other attribute. The design is
``docs/agents/specs/2026-12-29-separate-linked-accounts.md``.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from cloud_agent.application import model_sign_in, sign_in_provider as provider_flow
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    model_connections_enabled,
)
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.accounts import IdentifierTaken
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_sign_in import https_origin
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.domain.model_sign_in import ModelAccountClaim, SignInProvider
    from cloud_agent.domain.sign_in_provider import IdentityProvider
    from cloud_agent.ports import LocalAccountRepository

logger = get_logger(__name__)

#: What a link asks the person to allow on the provider's page: a key for their models.
KEY_SCOPE = "api_key"

#: Whether the owner's linked account serves their models: it does, they have yet to allow
#: it, or linking says nothing about models here.
Models = Literal["given", "needed", "off"]


@dataclass(frozen=True)
class SharedProvider:
    """The one service, as the settings of each of its two uses describe it."""

    models: SignInProvider
    identity: IdentityProvider


def shared_provider() -> SharedProvider | None:
    """The service, or ``None`` where the settings do not name one for both uses.

    One service answers identity tokens and makes accounts on one origin. An identity token
    goes back only there.
    """
    models = model_sign_in.sign_in_provider()
    identity = provider_flow.offered_provider()
    if models is None or identity is None or not models.creates_account:
        return None
    if not model_connections_enabled():
        return None
    if https_origin(models.account_url) != https_origin(identity.token_url):
        return None
    return SharedProvider(models, identity)


@dataclass(frozen=True)
class OwnerLink:
    """An owner's link to the service (``model_sign_in.AccountLink``)."""

    accounts: LocalAccountRepository
    identity: IdentityProvider
    account_id: str
    #: Told that a setup linked the account the provider made.
    linked: Callable[[], Awaitable[None]]

    async def held(self) -> str | None:
        """The account the owner is linked to, or ``None``."""
        account = await self.accounts.get_account(self.account_id)
        return account.provider_key if account is not None else None

    async def named(self, token: str) -> str | None:
        """The account ``token`` names; ``None`` when it cannot be checked now."""
        try:
            subject = await provider_flow.verified_subject(self.identity, token)
        except (Refused, Unavailable):
            return None
        return self.identity.identity_key(subject)

    async def make(self, identity_key: str) -> None:
        """Link the account to the owner, unless they have a link or someone else has it.

        The models work without the link, so someone else's leaves the owner without one.
        """
        if await self.held() is not None:
            return
        try:
            made = await self.accounts.link_provider(
                account_id=self.account_id,
                subject=identity_key.partition(" ")[2],
                identity_key=identity_key,
                proven=False,
            )
        except IdentifierTaken:
            return
        if made:
            await self.linked()


async def models_of(
    store: model_sign_in.SignInStorage, *, user_id: str, held: str | None
) -> Models:
    """Whether the account the owner is linked to serves their models."""
    if held is None or shared_provider() is None:
        return "off"
    known = await store.model_connections.model_account_identity(user_id=user_id)
    return "given" if known == held else "needed"


async def _claimed(store: model_sign_in.SignInStorage, user_id: str) -> ModelAccountClaim | None:
    return await store.model_connections.claim_model_account(
        user_id=user_id,
        handle=secrets.token_urlsafe(32),
        seconds=model_sign_in.SETUP_CLAIM_SECONDS,
    )


async def use_linked_account(
    store: model_sign_in.SignInStorage,
    provider: SharedProvider,
    *,
    user_id: str,
    identity_key: str,
    token: str,
) -> bool:
    """Set the owner's models up on the account they just linked, whose sign-in ``token`` is.

    The provider binds the owner's handle to it, and a connection an earlier setup saved
    gets a key on it. ``False`` leaves everything as it was, for the owner to allow again.
    """
    claim = await _claimed(store, user_id)
    if claim is None:
        return False
    try:
        status, _ = await model_sign_in.ask_account(
            provider.models, "link", handle=claim.handle, fields={"identity_token": token}
        )
        if status != 200:
            logger.warning(
                "agent_model_account_link_failed",
                extra={"event": "agent_model_account_link_failed", "http_status": status},
            )
            return False
        if not await _rekeyed(store, provider.models, claim, user_id=user_id):
            return False
        await store.model_connections.record_model_account(
            user_id=user_id,
            until=claim.until,
            identity_key=identity_key,
            connection_id=claim.connection_id,
        )
    except (Unavailable, CredentialCipherError):
        return False
    finally:
        await store.model_connections.release_model_account(user_id=user_id, until=claim.until)
    return True


async def _rekeyed(
    store: model_sign_in.SignInStorage,
    provider: SignInProvider,
    claim: ModelAccountClaim,
    *,
    user_id: str,
) -> bool:
    """Give the connection an earlier setup saved a key on the account the handle stands for.

    Any other keeps its key, which may be one the owner added by hand and has nowhere else.
    ``False`` when the connection went away meanwhile.
    """
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    row = model_sign_in.connected_to(provider, rows)
    if row is None or claim.connection_id != row["id"]:
        return True
    cipher = model_connection_cipher()
    issued = await model_sign_in.request_account_key(provider, handle=claim.handle)
    return await store.model_connections.replace_model_account_key(
        user_id=user_id,
        connection_id=row["id"],
        base_url=provider.base_url,
        api_key_ciphertext=cipher.encrypt(issued.key),
    )


async def open_account(store: model_sign_in.SignInStorage, *, user_id: str) -> str:
    """Where the owner opens the account their models use.

    For an account a setup made, the provider's one-time page where they give it an email
    and a password. For one that has those, the provider's own site.
    """
    provider = shared_provider()
    if provider is None:
        raise Refused(
            "not_found",
            "sign_in_provider_unavailable",
            "This deployment does not offer signing in with another service.",
        )
    claim = await _claimed(store, user_id)
    if claim is None:
        raise Refused(
            "conflict",
            "model_sign_in_in_progress",
            "Your models are already being set up. Try again in a minute.",
        )
    try:
        status, answer = await model_sign_in.ask_account(
            provider.models, "open", handle=claim.handle
        )
        gone = status == 409 and isinstance(answer, dict) and answer.get("error") == "no_account"
        if gone:
            # Its owner disconnected this service there, so the account has to be allowed again.
            await store.model_connections.record_model_account(
                user_id=user_id,
                until=claim.until,
                identity_key=None,
                connection_id=claim.connection_id,
            )
    finally:
        await store.model_connections.release_model_account(user_id=user_id, until=claim.until)
    if gone:
        raise model_sign_in.permission_needed(provider.models)
    page = urlsplit(provider.identity.authorize_url)
    if status == 409:
        return f"{page.scheme}://{page.netloc}/"
    url = answer.get("url") if status == 200 and isinstance(answer, dict) else None
    # Only to the site the owner signs in at: an answer cannot send them anywhere else.
    if not isinstance(url, str) or https_origin(url) != https_origin(page.geturl()):
        logger.warning(
            "agent_model_account_open_failed",
            extra={"event": "agent_model_account_open_failed", "http_status": status},
        )
        raise Unavailable(
            "provider_sign_in_unavailable",
            f"{provider.identity.name} could not open your account. Try again in a few minutes.",
        )
    return url
