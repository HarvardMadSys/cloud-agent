"""Erasing an account, once no server in the pool holds its files any more.

A sandbox that moved left its stopped container on the server it came from. Those servers are
asked last, once every row was found to be erasable: a container can be the only copy of a sandbox that
could not be restored elsewhere, and the account's owner loses it only with everything else.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.superseded_removal import discard_container
from cloud_agent.domain.accounts import AccountTransitionRefused, SandboxCopiesHeld, listed
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_commands import held_sandboxes
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

if TYPE_CHECKING:
    from cloud_agent.domain.account_records import ErasureResult
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.account_erasure")

#: How long one erasure waits for its servers. A removal cut off is finished by the next try.
SERVERS_TIMEOUT_S = 45.0
SERVERS_AT_ONCE = 8


@dataclass(frozen=True)
class _Left:
    """What a server may still have after it was asked."""

    #: The running containers, which are not deleted from here.
    running: list[str] = field(default_factory=list)
    #: It did not answer, or has a stopped container that was not deleted.
    unconfirmed: bool = False


async def erase_account(
    storage: Storage,
    *,
    account_id: str,
    actor_id: str,
    actor_account_id: str | None,
    admin_ip: str,
) -> ErasureResult:
    """Erase a closed account, after its moved sandboxes' containers are deleted where they were.

    Raises:
        AccountTransitionRefused: As the repository's ``erase_account``; ``host_cleanup_pending``
            names the servers that did not confirm holding nothing of the account.
    """

    async def erase() -> ErasureResult:
        return await storage.local_accounts.erase_account(
            account_id=account_id,
            actor_id=actor_id,
            actor_account_id=actor_account_id,
            admin_ip=admin_ip,
        )

    try:
        return await erase()
    except SandboxCopiesHeld as exc:
        held = exc
    limit = asyncio.Semaphore(SERVERS_AT_ONCE)

    async def left_on(host: str) -> _Left:
        async with limit:
            return await _clear(storage, account_id, held, host)

    hosts = sorted(held.copies)
    left = dict(zip(hosts, await asyncio.gather(*(left_on(host) for host in hosts)), strict=True))
    unconfirmed = [host for host in hosts if left[host].unconfirmed]
    running = [f"{container} on {host}" for host in hosts for container in left[host].running]
    refusals = []
    if unconfirmed:
        refusals.append(
            "Servers that may still hold files of the account did not delete them: "
            f"{listed(unconfirmed)}. Erase again once they are online; remove a server that "
            "will not return from the pool."
        )
    if running:
        refusals.append(
            "Containers that moved sandboxes of the account left behind are still running: "
            f"{listed(running)}. Stop them on their servers, then erase again."
        )
    if refusals:
        raise AccountTransitionRefused(" ".join(refusals), code="host_cleanup_pending")
    return await erase()


async def _clear(storage: Storage, account_id: str, asked: SandboxCopiesHeld, host: str) -> _Left:
    """Delete the stopped containers ``host`` has of the account; what it has of them then.

    Each sandbox it confirms having none of is recorded, so that it is not asked again.
    """
    sandboxes = set(asked.copies[host])
    row = await storage.host_pool.get_host(host=host)
    manager = sandbox_manager_for_host(row) if row is not None else None
    if manager is None:
        return _Left(unconfirmed=True)

    async def held() -> list[dict[str, Any]]:
        return [row for row in await held_sandboxes(manager) if row["sandbox_id"] in sandboxes]

    try:
        async with asyncio.timeout(SERVERS_TIMEOUT_S):
            containers = await held()
            stopped = [
                item
                for item in containers
                if item["running"] is False
                and item["generation"] is not None
                and item["container_id"]
                and item["origin_thread_id"]
            ]
            removals = (
                await storage.compute_resources.authorize_erased_removals(
                    host=host, containers=stopped
                )
                if stopped
                else []
            )
            for item in removals:
                if await discard_container(manager, item):
                    await storage.compute_resources.record_superseded_removal(
                        request_id=item["request_id"]
                    )
            after = await held() if containers else []
            await storage.local_accounts.record_no_copies(
                account_id=account_id,
                closed_at=asked.closed_at,
                host=host,
                sandboxes=sandboxes - {item["sandbox_id"] for item in after},
            )
            running = [str(item["container_id"])[:12] for item in after if item["running"]]
            return _Left(running, unconfirmed=len(running) < len(after))
    except (SandboxManagerError, TimeoutError):
        logger.warning(
            "agent_account_erasure_server_failed",
            exc_info=True,
            extra={"event": "agent_account_erasure_server_failed", "host": host},
        )
        return _Left(unconfirmed=True)
