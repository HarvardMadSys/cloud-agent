"""Owners' model connections: their key, the turns that use them, and invalidation.

Every path that hands a connection to a turn reads it scoped to the turn's owner
and asks :func:`require_usable`, so a disabled, deleted, rotated or foreign one is
refused wherever the turn is. Nothing falls back to another connection or model.

The key is decrypted only for its owner's own turn, verification, listing or draft
rewrite. A new key or Base URL, disabling and deleting release every residency
started under the old state and close its process.

A connection the deployment provides (an ``oconn_`` id) is every admitted owner's,
and its key never leaves the control plane: the access is *relayed*, and the
residency gets a placeholder only the model relay accepts. An owner's connection to
the sign-in provider is relayed too while the deployment holds a secret that provider
must be sent (``application.model_sign_in_secret``).

See "Owner model connections" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import contextlib
import secrets
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.model_sign_in_secret import keeps_key_from_sandbox
from cloud_agent.application.residency import end_stale_residencies
from cloud_agent.application.subscriptions import require_subscription, subscription_access
from cloud_agent.crypto.credential_cipher import (
    USER_CREDENTIAL_ENCRYPTION_KEY,
    CredentialCipher,
    CredentialCipherError,
)
from cloud_agent.crypto.domain_cipher import settings_root_key
from cloud_agent.domain.errors import RefusalKind, Refused, Unavailable
from cloud_agent.domain.execution import FAILED, RUNNING
from cloud_agent.domain.model_connections import (
    PROVIDED_MODEL_REASONS,
    ModelConnectionUnusable,
    is_connection_id,
    require_usable,
    stored_context_length,
)
from cloud_agent.domain.operator_models import OPERATOR_CONNECTION_KEY_DOMAIN
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import setting_env
from cloud_agent.tokens import mint_residency_model_token
from cloud_agent_shared.model_connections import (
    MODEL_CONTEXT_CAPABILITY,
    MODEL_RELAY_CAPABILITY,
    ModelConnectionAccess,
    ProtocolPlan,
    is_operator_connection_id,
)
from cloud_agent_shared.runtime_catalog import CLAUDE_CODE, CODEX, KILO, OPENCODE, PI
from cloud_agent_shared.subscriptions import is_subscription_source

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.ports import (
        AttemptCommands,
        HostPoolRepository,
        ModelConnectionRepository,
        ResidencyRepository,
    )

logger = get_logger(__name__)

MODEL_CONNECTION_KEY_DOMAIN = b"hybridinference/model-connection-key/v1"
#: Prefix of a translated member's loopback token's MAC input. The MAC key is the
#: platform's, not the provider key, which every member on a connection holds.
TRANSLATOR_TOKEN_DOMAIN = b"cloud-agent/model-protocol-translation/token/v1"


class ModelConnectionStorage(Protocol):
    """What resolving and invalidating a connection reaches for."""

    model_connections: ModelConnectionRepository
    residency: ResidencyRepository
    host_pool: HostPoolRepository


def model_connection_cipher(secret: str | None = None) -> CredentialCipher:
    """The cipher connection keys are stored under, in their own domain."""
    material = (
        secret if secret is not None else setting_env(USER_CREDENTIAL_ENCRYPTION_KEY, "") or ""
    )
    return CredentialCipher(material, domain=MODEL_CONNECTION_KEY_DOMAIN)


def operator_connection_cipher(secret: str | None = None) -> CredentialCipher:
    """The cipher a provided connection's key is stored under."""
    material = secret if secret is not None else settings_root_key()
    return CredentialCipher(material, domain=OPERATOR_CONNECTION_KEY_DOMAIN)


def _turn_cipher(connection_id: str) -> CredentialCipher:
    """The cipher of the kind of connection ``connection_id`` names."""
    if is_operator_connection_id(connection_id):
        return operator_connection_cipher()
    return model_connection_cipher()


def model_connections_enabled() -> bool:
    """Whether owners may add connections and start turns on them.

    Connections are the only inference source, so with it off no new turn starts.
    """
    raw = setting_env("AGENT_MODEL_CONNECTIONS_ENABLED", "") or ""
    return raw.strip().lower() not in ("0", "false", "no")


def new_connection_id() -> str:
    """A fresh, unguessable connection id."""
    return f"mconn_{secrets.token_hex(16)}"


async def resolve_turn_connection(
    connections: ModelConnectionRepository,
    *,
    user_id: str,
    connection_id: str,
    runtime: str,
    model: str,
    reasoning_effort: str | None = None,
) -> tuple[dict[str, Any], ProtocolPlan]:
    """The connection one turn runs on and the plan it will run with, or refuse.

    An owner's connection is read scoped to ``user_id``, so somebody else's id reads
    as missing. A subscription (``sub_<runtime>``) has no row: the one returned only
    names it.
    """
    if is_subscription_source(connection_id):
        plan = require_subscription(
            connection_id, runtime=runtime, model=model, reasoning_effort=reasoning_effort
        )
        return {"id": connection_id, "subscription": True}, plan
    if not is_connection_id(connection_id):
        raise ModelConnectionUnusable("not_found")
    if is_operator_connection_id(connection_id):
        return await _resolve_provided(
            connections,
            connection_id=connection_id,
            runtime=runtime,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    row = await connections.get_model_connection(user_id=user_id, connection_id=connection_id)
    plan = require_usable(row, runtime=runtime, model=model, reasoning_effort=reasoning_effort)
    assert row is not None
    return row, plan


async def _resolve_provided(
    connections: ModelConnectionRepository,
    *,
    connection_id: str,
    runtime: str,
    model: str,
    reasoning_effort: str | None,
) -> tuple[dict[str, Any], ProtocolPlan]:
    """A provided connection for one turn, or the owner-facing refusal.

    What an owner could fix on a connection of their own is here the administrator's,
    so it reads as the deployment no longer providing it.
    """
    row = await connections.operator_connection(connection_id=connection_id)
    if row is None or row.get("deleted_at") is not None or not row.get("enabled"):
        raise ModelConnectionUnusable("provided_unavailable")
    try:
        plan = require_usable(row, runtime=runtime, model=model, reasoning_effort=reasoning_effort)
    except ModelConnectionUnusable as exc:
        if exc.reason in PROVIDED_MODEL_REASONS:
            raise ModelConnectionUnusable("provided_model_unavailable") from None
        raise
    return row, plan


def translator_token(
    cipher: CredentialCipher,
    *,
    user_id: str,
    thread_id: str,
    source: str,
    client_protocol: str,
    model: str,
) -> str:
    """The loopback token of one translated member, for one process identity.

    A MAC under the platform's key: deterministic, so every claim and residency of the
    process agrees and its runner masks the token the CLI holds, and one a sibling
    cannot compute. A changed input changes the token, so the process restarts.
    """
    fields = (user_id, thread_id, source, client_protocol, model)
    if not all(fields) or any("\0" in value for value in fields):
        raise ValueError("a translator token needs a complete member identity")
    return cipher.mac(b"\0".join((TRANSLATOR_TOKEN_DOMAIN, *(f.encode() for f in fields))))


def connection_access(
    row: dict[str, Any],
    plan: ProtocolPlan,
    cipher: CredentialCipher,
    *,
    user_id: str,
    thread_id: str,
    model: str,
) -> ModelConnectionAccess:
    """What a host needs to start ``thread_id``'s member on ``row``: URL, plan and key.

    A relayed access hands over no key. Raises ``CredentialCipherError`` when the key
    cannot be decrypted.
    """
    connection_id, revision = str(row["id"]), int(row["credential_revision"])
    relayed = is_operator_connection_id(connection_id) or keeps_key_from_sandbox(
        str(row["base_url"])
    )
    token = ""
    if plan.translated:
        token = translator_token(
            cipher,
            user_id=user_id,
            thread_id=thread_id,
            source=f"{connection_id}@{revision}",
            client_protocol=plan.client_protocol,
            model=model,
        )
    return ModelConnectionAccess(
        connection_id=connection_id,
        revision=revision,
        base_url=str(row["base_url"]),
        protocol=plan.upstream_protocol,
        client_protocol=plan.client_protocol if plan.translated else "",
        api_key="" if relayed else cipher.decrypt(str(row["api_key_ciphertext"])),
        local_token=token,
        relayed=relayed,
        subscription=False,
        context_length=None,
    )


async def access_for_job(
    connections: ModelConnectionRepository,
    job: Mapping[str, Any],
    *,
    member: str | None = None,
) -> ModelConnectionAccess:
    """The connection access a job's turn runs on, or refuse.

    ``job`` is a job row, never a request. ``member`` is the thread whose process will
    hold the access, when that is not the job's own (a Fork's new member).
    """
    connection_id = job.get("model_connection_id")
    if not connection_id:
        raise ModelConnectionUnusable("no_connection")
    row, plan = await resolve_turn_connection(
        connections,
        user_id=str(job["user_id"]),
        connection_id=str(connection_id),
        runtime=str(job["runtime"]),
        model=str(job["model"]),
        reasoning_effort=job.get("reasoning_effort"),
    )
    if row.get("subscription"):
        # The member's CLI holds the only credential, its owner's own sign-in.
        return subscription_access(str(connection_id), plan)
    return connection_access(
        row,
        plan,
        _turn_cipher(str(connection_id)),
        user_id=str(job["user_id"]),
        thread_id=member or str(job["thread_id"]),
        model=str(job["model"]),
    )


async def bind_residency_access(
    connections: ModelConnectionRepository,
    *,
    user_id: str,
    access: ModelConnectionAccess,
    thread_id: str,
    generation: int,
) -> bool:
    """Record which connection revision a residency's process runs on, if still current."""
    bind = (
        connections.bind_operator_residency
        if is_operator_connection_id(access.connection_id)
        else connections.bind_residency
    )
    return await bind(
        user_id=user_id,
        connection_id=access.connection_id,
        revision=access.revision,
        thread_id=thread_id,
        generation=generation,
    )


async def invalidate_connection(
    store: ModelConnectionStorage,
    *,
    user_id: str,
    connection_id: str,
) -> None:
    """End every member process still running on an older state of this connection.

    Called after the change committed. A turn running on it is stopped first. A host that
    does not answer closes the process at its next residency heartbeat, which refuses it.
    """
    ended = await end_stale_residencies(store, connection_id=connection_id)
    if ended.released or ended.stopping:
        logger.info(
            "agent_model_connection_residencies_released",
            extra={
                "event": "agent_model_connection_residencies_released",
                "connection_id": connection_id,
                "user_id": user_id,
                "count": len(ended.released),
                "stopping": len(ended.stopping),
            },
        )


class _ClaimStorage(Protocol):
    attempt_commands: AttemptCommands
    model_connections: ModelConnectionRepository


class _ResidencyStorage(Protocol):
    model_connections: ModelConnectionRepository
    residency: ResidencyRepository


class _TurnResidencyStorage(_ResidencyStorage, Protocol):
    attempt_commands: AttemptCommands


def unusable_error(exc: ModelConnectionUnusable, *, kind: RefusalKind) -> Refused:
    """The refusal a worker or Fork answers for a turn its connection cannot run."""
    return Refused(kind, "model_connection_unusable", str(exc), details={"reason": exc.reason})


#: The CLIs told the size. pi, Codex and Claude Code compact a chat by it, and assume one for a
#: model they do not know: 128,000 tokens in pi, 272,000 in Codex and 200,000 in Claude Code.
#: For OpenCode and Kilo it settles how long an answer to ask for, and Kilo also plans the
#: summary of a full chat by it.
_TOLD_CONTEXT_LENGTH = frozenset({CLAUDE_CODE.name, PI.name, CODEX.name, OPENCODE.name, KILO.name})


async def _context_length(
    connections: ModelConnectionRepository, claim: Mapping[str, Any], connection_id: str
) -> int | None:
    """The context size in tokens the provider lists for the claimed turn's model, if any."""
    model = str(claim["model"])
    if is_operator_connection_id(connection_id):
        return await connections.operator_context_length(connection_id=connection_id, model=model)
    row = await connections.get_model_connection(
        user_id=str(claim["user_id"]), connection_id=connection_id
    )
    return None if row is None else stored_context_length(row, model)


async def claim_model_connection(
    store: _ClaimStorage, claim: Mapping[str, Any], capabilities: Sequence[str]
) -> ModelConnectionAccess:
    """The connection a claimed turn runs on, settled before the host gets the turn.

    A host that cannot reach the model relay, or a deployment that cannot read the key,
    gets the claim back to retry. A turn its connection cannot serve ends with the reason.
    """
    fence = {
        "job_id": claim["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    waiting = Unavailable(None, "Waiting for a host with the model relay or available encryption")
    try:
        access = await access_for_job(store.model_connections, claim)
        if access.relayed and MODEL_RELAY_CAPABILITY not in capabilities:
            await store.attempt_commands.release_claim(**fence, retry_after_seconds=30)
            raise waiting
        if (
            MODEL_CONTEXT_CAPABILITY in capabilities
            and claim["runtime"] in _TOLD_CONTEXT_LENGTH
            and not access.subscription
        ):
            length = await _context_length(store.model_connections, claim, access.connection_id)
            return access.model_copy(update={"context_length": length})
        return access
    except CredentialCipherError:
        await store.attempt_commands.release_claim(**fence, retry_after_seconds=30)
        raise waiting from None
    except ModelConnectionUnusable as exc:
        await store.attempt_commands.transition(
            **fence, from_states=(RUNNING,), to_state=FAILED, detail=str(exc)
        )
        logger.warning(
            "agent_job_model_connection_unusable",
            extra={
                "event": "agent_job_model_connection_unusable",
                "job_id": claim["id"],
                "reason": exc.reason,
            },
        )
        raise unusable_error(exc, kind="forbidden") from None


async def connection_residency_credential(
    store: _ResidencyStorage, job: Mapping[str, Any], *, row: Mapping[str, Any]
) -> ModelConnectionAccess:
    """The credential a residency runs on, bound to that residency.

    ``job`` is the turn the residency serves; ``row`` the residency just established.
    The connection's revision is stamped on it under the connection's lock: a change
    committed first refuses this, and one committed after finds and closes it. On a
    relayed access ``api_key`` is this residency's model relay placeholder.
    """
    access = await access_for_job(store.model_connections, job, member=str(row["thread_id"]))
    if access.subscription:
        # No key and no revision: turning the offer off refuses the next turn's claim.
        return access
    if access.relayed:
        access = access.model_copy(
            update={
                "api_key": mint_residency_model_token(
                    thread_id=str(row["thread_id"]), residency_generation=int(row["generation"])
                )
            }
        )
    bound = await bind_residency_access(
        store.model_connections,
        user_id=str(job["user_id"]),
        access=access,
        thread_id=str(row["thread_id"]),
        generation=int(row["generation"]),
    )
    if not bound:
        raise ModelConnectionUnusable("changed")
    return access


class ResidencyGone(Exception):
    """The new residency was released before its connection was bound to it."""


async def residency_credential(
    store: _TurnResidencyStorage,
    *,
    job: Mapping[str, Any],
    row: dict[str, Any],
    host: str,
    fence: Mapping[str, Any],
) -> tuple[str | None, int | None, str | None]:
    """A new residency's credential and, on an owner connection, its revision and plan.

    The host matches both to its claim, since either may have changed while the turn was
    starting. When the connection cannot serve it, the residency is released before
    anything holds a credential and the turn ends with the reason.

    Raises:
        ResidencyGone: The residency had already been released, as when its chat was deleted.
            Whatever released it decides how the turn ends.
    """
    try:
        access = await connection_residency_credential(store, job, row=row)
    except (ModelConnectionUnusable, CredentialCipherError) as exc:
        released = True
        with contextlib.suppress(Exception):
            released = await store.residency.release_residency(
                thread_id=str(row["thread_id"]), generation=int(row["generation"]), host=host
            )
        if isinstance(exc, CredentialCipherError):
            raise Unavailable(None, "Model connection keys cannot be read") from None
        if exc.reason == "changed" and not released:
            # The binding is refused for this too, and the connection may be unchanged.
            raise ResidencyGone from None
        await store.attempt_commands.transition(
            job_id=fence["job_id"],
            attempt_id=fence["attempt_id"],
            lease_generation=fence["lease_generation"],
            from_states=(RUNNING,),
            to_state=FAILED,
            detail=str(exc),
        )
        raise unusable_error(exc, kind="forbidden") from None
    return access.api_key, access.revision, access.plan.identity
