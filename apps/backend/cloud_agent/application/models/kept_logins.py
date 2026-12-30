"""Owners' own vendor sign-ins kept across their chats: what the control plane does.

The protocol is :mod:`cloud_agent_shared.kept_logins`. A login file is stored
encrypted in a domain of its own. Without the user credential key nothing is kept or
handed out, and a turn runs on its chat's own sign-in.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.models.subscriptions import subscription_offer
from cloud_agent.crypto.credential_cipher import (
    USER_CREDENTIAL_ENCRYPTION_KEY,
    CredentialCipher,
    CredentialCipherError,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import setting_env
from cloud_agent_shared.contract.manager_terminals import (
    TAKE_NEW_SIGN_IN,
    NewSignIn,
    SharedNewSignInRequest,
)
from cloud_agent_shared.kept_logins import (
    KeptLogin,
    decode_login,
    is_login_document,
    keepable_vendor,
    login_digest,
)
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.ports.subscription_logins import KeepOutcome, SubscriptionLoginRepository
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

logger = get_logger("cloud_agent.application.kept_logins")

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
    """Whether this deployment keeps owners' sign-ins to ``runtime`` across their chats."""
    return keepable_vendor(runtime) is not None and subscription_offer(runtime) is not None


def kept_sign_in_runtimes() -> list[str]:
    """Every agent whose owners' sign-ins this deployment keeps, in runtime order."""
    return [runtime for runtime in sorted(SUBSCRIPTION_VENDORS) if keeps_sign_in(runtime)]


async def claim_kept_login(store: _Storage, *, user_id: str, runtime: str) -> KeptLogin | None:
    """What a claim of a turn on ``runtime``'s subscription hands its host.

    ``None`` when no sign-in to it can be kept: the turn runs on its chat's own.
    ``off`` while the subscription is not offered: the chat drops a copy it holds. A
    file that no longer decrypts counts as nothing kept, and the next copy replaces it.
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
        return KeptLogin(
            runtime=runtime,
            state="forgotten",
            previous=row["previous_digests"],
            signed_in_at=int(row["signed_in_at"].timestamp()),
        )
    try:
        content = cipher.decrypt(row["login_ciphertext"])
        return KeptLogin(
            runtime=runtime,
            state="kept",
            content=content,
            digest=row["login_digest"],
            previous=row["previous_digests"],
            signed_in_at=int(row["signed_in_at"].timestamp()),
        )
    except (CredentialCipherError, ValueError):
        logger.warning("agent_kept_login_unreadable", extra={"runtime": runtime})
        return KeptLogin(runtime=runtime, state="none")


def _keepable(runtime: str, content: str) -> str | None:
    """``content`` encrypted to be kept; ``None`` while ``runtime``'s sign-ins are not.

    Raises :class:`ValueError` for a copy that is not one small, whole login file.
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
    signed_in_at: int | None,
) -> KeepOutcome | None:
    """Store a host's copy of a chat's login for the owner; ``None`` when nothing is kept.

    Raises :class:`ValueError` for a copy that is not one small, whole login file.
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
        signed_in_at=signed_in_at,
    )


async def keep_new_sign_in(
    store: _Storage,
    *,
    user_id: str,
    job_id: str | None = None,
    runtime: str,
    content: str,
    signed_in_at: int | None = None,
) -> KeepOutcome | None:
    """Store a sign-in the owner made at ``signed_in_at``, or now; ``None`` when nothing is kept.

    The latest sign-in wins. Raises like :func:`keep_chat_login`.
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
        signed_in_at=int(time.time()) if signed_in_at is None else signed_in_at,
    )


async def keep_terminal_sign_in(
    store: _Storage,
    sandbox_manager: SandboxManagerClient,
    *,
    user_id: str,
    job_id: str,
    thread_id: str,
    runtime: str,
    slot_id: int,
) -> bool:
    """Keep the sign-in the owner just made in a chat's Terminal; whether it is now kept.

    The host marks the chat with the sign-in as it is taken, before it is stored, so a
    later refresh names this copy as its base and never lands over a Forget. A copy that is
    not stored is given again when the chat's next turn ends. Raises the sandbox manager's
    error when the chat cannot be read.
    """
    if not keeps_sign_in(runtime):
        return False
    taken = await sandbox_manager.send(
        TAKE_NEW_SIGN_IN,
        SharedNewSignInRequest.model_construct(runtime_id=runtime, slot_id=slot_id),
        reading=NewSignIn,
        thread_id=thread_id,
    )
    if not taken.changed or taken.content is None:
        return False
    try:
        outcome = await keep_new_sign_in(
            store,
            user_id=user_id,
            job_id=job_id,
            runtime=runtime,
            content=taken.content,
            signed_in_at=taken.signed_in_at,
        )
    except ValueError:
        logger.warning("agent_kept_sign_in_invalid", extra={"runtime": runtime})
        return False
    return outcome == "kept"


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
                }
            )
    return kept


def sign_in_host_candidates(
    hosts: list[dict[str, Any]],
    *,
    runtime: str,
    pinned: str | None,
    selected_version: str | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Rank the online hosts with a sandbox manager that can run ``runtime``'s sign-in.

    ``pinned`` is the only host that takes new sandboxes, or ``None`` when every one does.
    Of hosts that suit equally, the one heard from most recently is the first.
    """
    online = [
        host
        for host in hosts
        if host.get("status") == "online"
        and pinned in (None, host["host"])
        and (host.get("sandbox_manager_url") or "").strip()
    ]
    if not online:
        return []

    def available_versions(host: dict[str, Any]) -> list[str]:
        menu = host.get("runtime_versions_available")
        if not isinstance(menu, dict):
            return []
        versions = menu.get(runtime)
        return [str(v) for v in versions] if isinstance(versions, list) else []

    def rank(host: dict[str, Any]) -> tuple[int, int, datetime]:
        versions = available_versions(host)
        has_selected = int(bool(selected_version and selected_version in versions))
        has_any = int(bool(versions))
        return (has_selected, has_any, host["last_seen_at"])

    ranked: list[tuple[dict[str, Any], str | None]] = []
    for candidate in sorted(online, key=rank, reverse=True):
        versions = available_versions(candidate)
        if selected_version and selected_version in versions:
            chosen_version: str | None = selected_version
        else:
            chosen_version = versions[0] if versions else selected_version
        ranked.append((candidate, chosen_version))
    return ranked
