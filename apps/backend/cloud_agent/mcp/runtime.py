"""Process-local MCP host ownership and upstream-session maintenance."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Protocol

from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.host import McpHost, SessionKey
from cloud_agent.mcp.net_policy import policy_from_environment

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent.ports import CredentialQueries, McpConnectionRepository
    from cloud_agent.ports.credential_queries import AttemptFence

# The relay's own logger.
logger = get_logger("cloud_agent.api.mcp_relay")


class McpRuntimeStorage(Protocol):
    """Capabilities needed to expire approvals and fence upstream sessions."""

    credential_queries: CredentialQueries
    mcp: McpConnectionRepository


def get_host() -> McpHost:
    """The process-wide protocol host, built once against the deployment policy."""
    global _HOST_INSTANCE
    if _HOST_INSTANCE is None:
        _HOST_INSTANCE = McpHost(policy=policy_from_environment())
    return _HOST_INSTANCE


_HOST_INSTANCE: McpHost | None = None
_HOST_MAINTENANCE_INTERVAL_S = 30.0


async def reap_host_sessions(store: McpRuntimeStorage) -> None:
    """Reclaim sockets whose job or selected connection is no longer live.

    One fenced read answers for every attempt holding a session. Once a read fails,
    the pass makes no other: the sessions it would have decided are kept, and the
    next pass reads again.
    """
    built = _HOST_INSTANCE
    if built is None:
        return
    asked: set[AttemptFence] = set()
    live: dict[AttemptFence, set[str]] = {}
    failed: BaseException | None = None
    lock = asyncio.Lock()

    async def is_live(key: SessionKey) -> bool:
        nonlocal failed
        # A member that names no attempt raises before any read, so its session is kept.
        attempt = _attempt(key)
        async with lock:
            if attempt not in asked:
                if failed is not None:
                    raise RuntimeError("this pass's MCP authority read failed") from failed
                attempts = _attempts(built.session_keys()) | {attempt}
                try:
                    found = await store.credential_queries.live_mcp_connections(attempts - asked)
                except (Exception, asyncio.CancelledError) as error:
                    # A read its check's timeout cancelled answered nothing either.
                    failed = error
                    raise
                live.update(
                    (fence, {str(connection) for connection in connections})
                    for fence, connections in found.items()
                )
                asked.update(attempts)
        return key.connection_id in live.get(attempt, ())

    await built.reap_inactive(is_live)


def _attempt(key: SessionKey) -> AttemptFence:
    job_id, attempt_id = key.job_attempt
    return job_id, int(attempt_id), key.owner_lease_generation


def _attempts(keys: Iterable[SessionKey]) -> set[AttemptFence]:
    """The attempts these sessions belong to, less any a member does not name."""
    attempts: set[AttemptFence] = set()
    for key in keys:
        with contextlib.suppress(ValueError):
            attempts.add(_attempt(key))
    return attempts


async def maintain_host_sessions(store: McpRuntimeStorage, *, background: bool) -> None:
    """Maintain this listener's upstream sessions, and with ``background`` every chat's approvals."""
    while True:
        await asyncio.sleep(_HOST_MAINTENANCE_INTERVAL_S)
        if background:
            try:
                async with asyncio.timeout(5.0):
                    await store.mcp.expire_mcp_invocations()
            except Exception:
                logger.warning("agent_mcp_invocation_expiry_failed", exc_info=True)
            try:
                async with asyncio.timeout(5.0):
                    await store.mcp.apply_pending_mcp_allow_rules()
            except Exception:
                logger.warning("agent_mcp_remembered_approval_failed", exc_info=True)
        await reap_host_sessions(store)


async def close_host() -> None:
    """Release this listener's protocol host before its database pool closes."""
    global _HOST_INSTANCE
    instance, _HOST_INSTANCE = _HOST_INSTANCE, None
    if instance is not None:
        await instance.aclose()
