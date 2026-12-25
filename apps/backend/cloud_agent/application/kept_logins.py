"""Owners' own vendor sign-ins kept across their chats: what the control plane does.

The protocol is :mod:`cloud_agent_shared.kept_logins`. A login file is stored
encrypted in a domain of its own. Without the user credential key nothing is kept or
handed out, and a turn runs on its chat's own sign-in.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import ValidationError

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
from cloud_agent_shared.subscription_snapshots import (
    SubscriptionQuotaWindow,
    extract_login_account_metadata,
)
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from cloud_agent.ports.subscription_logins import KeepOutcome, SubscriptionLoginRepository

logger = get_logger(__name__)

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
        return KeptLogin(runtime=runtime, state="forgotten")
    try:
        content = cipher.decrypt(row["login_ciphertext"])
        return KeptLogin(runtime=runtime, state="kept", content=content, digest=row["login_digest"])
    except (CredentialCipherError, ValueError):
        logger.warning("agent_kept_login_unreadable", extra={"runtime": runtime})
        return KeptLogin(runtime=runtime, state="none")


def _keepable(runtime: str, content: str) -> tuple[bytes, str] | None:
    """``(raw_bytes, ciphertext)`` to be kept; ``None`` while ``runtime``'s sign-ins are not.

    Raises :class:`ValueError` for a copy that is not one small, whole login file.
    """
    data = decode_login(content)
    if not is_login_document(data):
        raise ValueError("a kept sign-in is a whole login file: one JSON object")
    if not keeps_sign_in(runtime):
        return None
    try:
        return data, kept_login_cipher().encrypt(content)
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

    Raises :class:`ValueError` for a copy that is not one small, whole login file.
    """
    prepared = _keepable(runtime, content)
    if prepared is None:
        return None
    raw, ciphertext = prepared
    outcome = await store.subscription_logins.keep_login(
        job_id=job_id,
        attempt_id=attempt_id,
        lease_generation=lease_generation,
        runtime=runtime,
        ciphertext=ciphertext,
        digest=login_digest(raw),
        base_digest=base_digest,
    )
    if outcome == "kept":
        meta = extract_login_account_metadata(runtime, raw)
        if meta.account_label is not None or meta.plan_tier is not None:
            await store.subscription_logins.record_job_snapshot(
                job_id=job_id,
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                runtime=runtime,
                account_label=meta.account_label,
                plan_tier=meta.plan_tier,
            )
    return outcome


async def keep_new_sign_in(
    store: _Storage,
    *,
    user_id: str,
    job_id: str | None = None,
    runtime: str,
    content: str,
) -> KeepOutcome | None:
    """Store a sign-in the owner just made; ``None`` when nothing is kept.

    With no base: the latest sign-in wins. Raises like :func:`keep_chat_login`.
    """
    prepared = _keepable(runtime, content)
    if prepared is None:
        return None
    raw, ciphertext = prepared
    outcome = await store.subscription_logins.keep_owner_login(
        user_id=user_id,
        job_id=job_id,
        runtime=runtime,
        ciphertext=ciphertext,
        digest=login_digest(raw),
    )
    if outcome == "kept":
        meta = extract_login_account_metadata(runtime, raw)
        if meta.account_label is not None or meta.plan_tier is not None:
            await store.subscription_logins.upsert_snapshot(
                user_id=user_id,
                runtime=runtime,
                account_label=meta.account_label,
                plan_tier=meta.plan_tier,
            )
        else:
            await store.subscription_logins.delete_snapshot(user_id=user_id, runtime=runtime)
    return outcome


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

    The host marks the chat with the sign-in as it is taken, before it is stored, so a
    later refresh is sent with this copy as its base and never lands over a Forget. A
    copy certainly not stored is given back, marked new again. Raises the sandbox
    manager's error when the chat cannot be read.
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
                }
            )
    return kept


def _iso_timestamp(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validated_windows(raw: Any) -> list[SubscriptionQuotaWindow]:
    if not isinstance(raw, list):
        return []
    validated: list[SubscriptionQuotaWindow] = []
    for item in raw:
        if isinstance(item, SubscriptionQuotaWindow):
            validated.append(item)
            continue
        if not isinstance(item, dict):
            continue
        try:
            validated.append(SubscriptionQuotaWindow.model_validate(item))
        except ValidationError:
            continue
    return validated


async def owner_subscription_snapshots(store: _Storage, *, user_id: str) -> list[dict[str, Any]]:
    """The owner's non-secret subscription snapshots, for agents this deployment still offers."""
    rows = await store.subscription_logins.list_snapshots(user_id=user_id)
    snapshots: list[dict[str, Any]] = []
    for row in rows:
        runtime = str(row.get("runtime") or "")
        if runtime not in SUBSCRIPTION_VENDORS or subscription_offer(runtime) is None:
            continue
        snapshots.append(
            {
                "runtime": runtime,
                "account_label": row.get("account_label"),
                "plan_tier": row.get("plan_tier"),
                "windows": _validated_windows(row.get("windows")),
                "updated_at": _iso_timestamp(row.get("updated_at")),
            }
        )
    return snapshots


def sign_in_host_candidates(
    hosts: list[dict[str, Any]],
    *,
    runtime: str,
    selected_version: str | None = None,
) -> list[tuple[dict[str, Any], str | None]]:
    """Rank active online hosts with a sandbox manager that can run ``runtime``'s sign-in."""
    online = [
        host
        for host in hosts
        if host.get("status") == "online"
        and host.get("is_active", True) is not False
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

    def rank(host: dict[str, Any]) -> tuple[int, int]:
        versions = available_versions(host)
        has_selected = int(bool(selected_version and selected_version in versions))
        has_any = int(bool(versions))
        return (has_selected, has_any)

    ranked: list[tuple[dict[str, Any], str | None]] = []
    for candidate in sorted(online, key=rank, reverse=True):
        versions = available_versions(candidate)
        if selected_version and selected_version in versions:
            chosen_version: str | None = selected_version
        else:
            chosen_version = versions[0] if versions else selected_version
        ranked.append((candidate, chosen_version))
    return ranked


def choose_sign_in_host(
    hosts: list[dict[str, Any]],
    *,
    runtime: str,
    selected_version: str | None = None,
) -> tuple[dict[str, Any], str | None] | None:
    """Pick the top active online host with a sandbox manager for ``runtime``'s sign-in."""
    candidates = sign_in_host_candidates(hosts, runtime=runtime, selected_version=selected_version)
    return candidates[0] if candidates else None
