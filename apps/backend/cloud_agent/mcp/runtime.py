"""Process-local MCP host ownership and fenced upstream-session maintenance.

HTTP handlers request the lazy host here. Bootstrap starts maintenance and
closes it before the storage and HTTP clients it uses are released.
"""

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

# Keep the deployment's existing log selection for MCP session maintenance.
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

    One fenced read answers for every attempt holding a session when the pass
    checks its first one, and a session opened since adds its own attempt.
    The pass makes no read after one fails or its check's timeout cancels
    it: every later check that needs one raises at once, so its session is
    kept and the failed check logged, as for the failed read. A session
    whose attempt an earlier read answered is still decided by that answer.
    The answers and the failure serve this pass only: authority is never
    cached across passes, and the next pass reads again.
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
        # A member that names no attempt raises here, before any read, so its
        # session is kept and the failed check logged, as one read failing.
        attempt = _attempt(key)
        async with lock:
            if attempt not in asked:
                if failed is not None:
                    raise RuntimeError("this pass's MCP authority read failed") from failed
                attempts = _attempts(built.session_keys()) | {attempt}
                try:
                    found = await store.credential_queries.live_mcp_connections(attempts - asked)
                except (Exception, asyncio.CancelledError) as error:
                    # Cancelled by its check's timeout, the read answered nothing either.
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
    """The attempt a session belongs to, as the relay's fence names it."""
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
    """Maintain this listener's upstream sessions, and with ``background`` the approvals.

    Expiring approvals and applying remembered permissions read and write
    every conversation's calls, not only this listener's. Only the listener
    that runs the control plane's background work runs them, rather than
    every listener racing for the same rows. Each listener still reaps the
    upstream sessions its own process holds.

    Remembered permissions are first saved promptly:
    ``_flush_remembered_approvals`` (``storage/repositories/mcp/invocations.py``)
    saves those of one call's thread and connection, right after the claim
    that dispatches the call or after its denial. It leaves them pending
    while another call there is still held, or while another transaction has
    the conversation locked. The global pass here is the backstop, and only
    the background listener runs it. It saves what no prompt save has: after
    a save that failed or was cancelled, after one that left them pending
    with no claim or denial there since (expiring a held call saves nothing),
    and for an approved call that was never claimed. Such a permission waits
    for this pass, so it stays unsaved while that listener is down. Until it
    is saved, a new call of that tool asks for approval instead of being
    allowed by the remembered rule. Nothing is lost: the intent stays on the
    call row (``always_allow_status = 'pending'``) until a save applies it,
    or discards it once it no longer matches.
    """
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
