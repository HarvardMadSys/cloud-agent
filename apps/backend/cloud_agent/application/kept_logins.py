"""Owners' own vendor sign-ins kept across their chats: what the control plane does.

The protocol is :mod:`cloud_agent_shared.kept_logins`. Here: whether a
deployment keeps an agent's sign-in (:func:`keeps_sign_in`), what a claim of a
turn on that agent's subscription hands the host (:func:`claim_kept_login`),
storing a host's copy of a chat's login at the end of a turn
(:func:`keep_chat_login`) or the moment its owner signs in
(:func:`keep_new_sign_in`), and what an owner sees.

The login file is stored encrypted under the user credential key, in a domain
of its own: no other credential's ciphertext decrypts as one, nor the
reverse. Without that key nothing is kept or handed out, and a turn runs on
its chat's own sign-in, as it did before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.subscriptions import subscription_offer
from cloud_agent.crypto.credential_cipher import (
    USER_CREDENTIAL_ENCRYPTION_KEY,
    CredentialCipher,
    CredentialCipherError,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.settings import setting_env
from cloud_agent_shared.kept_logins import (
    KeptLogin,
    decode_login,
    is_login_document,
    keepable_vendor,
    login_digest,
)
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from cloud_agent.ports.subscription_logins import KeepOutcome, SubscriptionLoginRepository

logger = get_logger(__name__)

#: The domain kept sign-ins are encrypted in, under the user credential key.
SUBSCRIPTION_LOGIN_DOMAIN = b"cloud-agent/subscription-login/v1"


class _Storage(Protocol):
    subscription_logins: SubscriptionLoginRepository


def kept_login_cipher(secret: str | None = None) -> CredentialCipher:
    """The cipher kept sign-ins are stored under; raises when the key is not configured."""
    material = (
        secret if secret is not None else setting_env(USER_CREDENTIAL_ENCRYPTION_KEY, "") or ""
    )
    return CredentialCipher(material, domain=SUBSCRIPTION_LOGIN_DOMAIN)


def keeps_sign_in(runtime: str) -> bool:
    """Whether this deployment keeps owners' sign-ins to ``runtime`` across their chats.

    Every agent it offers on owners' own subscriptions whose vendor does not
    forbid a platform keeping the sign-in: there is no switch of its own.
    """
    return keepable_vendor(runtime) is not None and subscription_offer(runtime) is not None


def kept_sign_in_runtimes() -> list[str]:
    """Every agent whose owners' sign-ins this deployment keeps, in runtime order."""
    return [runtime for runtime in sorted(SUBSCRIPTION_VENDORS) if keeps_sign_in(runtime)]


async def claim_kept_login(store: _Storage, *, user_id: str, runtime: str) -> KeptLogin | None:
    """What a claim of a turn on ``runtime``'s subscription hands its host.

    ``None`` for an agent whose sign-in is never kept, or while the control
    plane cannot encrypt one: the turn runs on its chat's own sign-in.
    ``off`` while the deployment does not offer the agent's subscription: a chat
    drops a copy it holds, as if forgotten, and gives nothing. Otherwise
    what is kept for the owner. A kept file that no longer decrypts (the
    key changed) is handed out as nothing kept: a chat still holding it
    stores it again at the end of a turn, under the new key, or a new
    sign-in replaces it.
    """
    if keepable_vendor(runtime) is None:
        return None
    if not keeps_sign_in(runtime):
        return KeptLogin(runtime=runtime, state="off")
    try:
        cipher = kept_login_cipher()
    except CredentialCipherError:
        logger.warning("agent_kept_login_unavailable", extra={"runtime": runtime})
        return None
    row = await store.subscription_logins.kept_login(user_id=user_id, runtime=runtime)
    if row is None:
        return KeptLogin(runtime=runtime, state="none")
    if row["login_ciphertext"] is None:
        return KeptLogin(runtime=runtime, state="forgotten")
    try:
        content = cipher.decrypt(row["login_ciphertext"])
        return KeptLogin(runtime=runtime, state="kept", content=content, digest=row["login_digest"])
    except (CredentialCipherError, ValueError):
        logger.warning("agent_kept_login_unreadable", extra={"runtime": runtime})
        return KeptLogin(runtime=runtime, state="none")


def _keepable(runtime: str, content: str) -> str | None:
    """``content`` encrypted to be kept; ``None`` while ``runtime``'s sign-ins are not kept.

    Raises :class:`ValueError` for a copy that is not one small, whole login
    file.
    """
    data = decode_login(content)
    if not is_login_document(data):
        raise ValueError("a kept sign-in is a whole login file: one JSON object")
    if not keeps_sign_in(runtime):
        return None
    try:
        return kept_login_cipher().encrypt(content)
    except CredentialCipherError:
        return None


async def keep_chat_login(
    store: _Storage,
    *,
    job_id: str,
    attempt_id: int,
    lease_generation: int,
    runtime: str,
    content: str,
    base_digest: str | None,
) -> KeepOutcome | None:
    """Store a host's copy of a chat's login for the owner; ``None`` when nothing is kept.

    Raises :class:`ValueError` for a copy that is not one small, whole login
    file.
    """
    ciphertext = _keepable(runtime, content)
    if ciphertext is None:
        return None
    return await store.subscription_logins.keep_login(
        job_id=job_id,
        attempt_id=attempt_id,
        lease_generation=lease_generation,
        runtime=runtime,
        ciphertext=ciphertext,
        digest=login_digest(decode_login(content)),
        base_digest=base_digest,
    )


async def keep_new_sign_in(
    store: _Storage,
    *,
    user_id: str,
    job_id: str,
    runtime: str,
    content: str,
) -> KeepOutcome | None:
    """Store the sign-in the owner just made in a chat's Terminal; ``None`` when nothing is kept.

    A new sign-in, so it is stored with no base: the latest sign-in wins.
    Raises :class:`ValueError` for a copy that is not one small, whole login
    file.
    """
    ciphertext = _keepable(runtime, content)
    if ciphertext is None:
        return None
    return await store.subscription_logins.keep_owner_login(
        user_id=user_id,
        job_id=job_id,
        runtime=runtime,
        ciphertext=ciphertext,
        digest=login_digest(decode_login(content)),
    )


class _NewSignInSource(Protocol):
    async def new_sign_in(
        self, thread_id: str, *, runtime_id: str, slot_id: int, give_back: str | None = None
    ) -> dict[str, Any]: ...


async def keep_terminal_sign_in(
    store: _Storage,
    sandbox_manager: _NewSignInSource,
    *,
    user_id: str,
    job_id: str,
    thread_id: str,
    runtime: str,
    slot_id: int,
) -> bool:
    """Keep the sign-in the owner just made in a chat's Terminal; whether it is now kept.

    The moment the sign-in terminal succeeds, rather than at the end of the
    chat's next turn, so the owner's other chats start with it at once. Only
    a new sign-in is taken from the chat, and the host marks the chat with it
    as it is taken, before it is stored, as a turn's end marks a new sign-in
    before it gives it: a refresh of it is then always sent with this copy as
    its base, and never lands over a Forget. A copy certainly not stored (not
    the owner's job, nothing kept, not a whole login) is given back, marked
    new again, for the chat's next turn's end. One whose store failed
    otherwise keeps its mark, and the chat's next start restores the kept
    sign-in, renews it or drops it. Raises the sandbox manager's error when
    the chat cannot be read.
    """
    if not keeps_sign_in(runtime):
        return False
    answer = await sandbox_manager.new_sign_in(thread_id, runtime_id=runtime, slot_id=slot_id)
    content, digest = answer.get("content"), answer.get("digest")
    if not answer.get("changed") or not isinstance(content, str) or not isinstance(digest, str):
        return False
    try:
        outcome = await keep_new_sign_in(
            store, user_id=user_id, job_id=job_id, runtime=runtime, content=content
        )
    except ValueError:
        logger.warning("agent_kept_sign_in_invalid", extra={"runtime": runtime})
        outcome = None
    if outcome == "kept":
        return True
    try:
        await sandbox_manager.new_sign_in(
            thread_id, runtime_id=runtime, slot_id=slot_id, give_back=digest
        )
    except SandboxManagerError:
        logger.warning("agent_kept_sign_in_not_given_back", extra={"runtime": runtime})
    return False


async def owner_kept_logins(store: _Storage, *, user_id: str) -> list[dict[str, Any]]:
    """The owner's kept sign-ins, for agents whose subscription this deployment still offers."""
    rows = await store.subscription_logins.list_kept_logins(user_id=user_id)
    kept = []
    for row in rows:
        vendor = keepable_vendor(row["runtime"])
        if vendor is not None and keeps_sign_in(vendor.runtime):
            kept.append(
                {
                    "runtime": vendor.runtime,
                    "agent": vendor.agent,
                    "account": vendor.account,
                    "kept_at": row["updated_at"],
                }
            )
    return kept


__all__ = [
    "SUBSCRIPTION_LOGIN_DOMAIN",
    "claim_kept_login",
    "keep_chat_login",
    "keep_new_sign_in",
    "keep_terminal_sign_in",
    "keeps_sign_in",
    "kept_login_cipher",
    "kept_sign_in_runtimes",
    "owner_kept_logins",
]
