"""Erasing an account, once no server in the pool holds its files any more.

A sandbox that moved left its stopped container on the server it came from. Those servers are
asked last, once every row was found to be erasable: a container can be the only copy of a sandbox that
could not be restored elsewhere, and the account's owner loses it only with everything else.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from cloud_agent.application.superseded_removal import discard_container
from cloud_agent.domain.accounts import AccountTransitionRefused, SandboxCopiesHeld
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

if TYPE_CHECKING:
    from cloud_agent.ports.accounts import ErasureResult
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

#: How long one erasure waits for its servers. A removal cut off is finished by the next try.
SERVERS_TIMEOUT_S = 45.0
SERVERS_AT_ONCE = 8

#: The running containers a server still has, which it does not delete; ``None`` when it did not
#: confirm that nothing else is left.
type _Left = list[str] | None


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

    async def erase(cleared: frozenset[tuple[str, str]]) -> ErasureResult:
        return await storage.local_accounts.erase_account(
            account_id=account_id,
            actor_id=actor_id,
            actor_account_id=actor_account_id,
            admin_ip=admin_ip,
            cleared=cleared,
        )

    try:
        return await erase(frozenset())
    except SandboxCopiesHeld as held:
        copies = held.copies
    limit = asyncio.Semaphore(SERVERS_AT_ONCE)

    async def left_on(host: str) -> _Left:
        async with limit:
            return await _clear(storage, host, set(copies[host]))

    hosts = sorted(copies)
    left = dict(zip(hosts, await asyncio.gather(*(left_on(host) for host in hosts)), strict=True))
    unconfirmed = [host for host in hosts if left[host] is None]
    running = [f"{host} ({', '.join(ids)})" for host, ids in left.items() if ids]
    refusals = []
    if unconfirmed:
        refusals.append(
            "Servers that may still hold files of the account did not delete them: "
            f"{', '.join(unconfirmed)}. Erase again once they are online; remove a server that "
            "will not return from the pool."
        )
    if running:
        refusals.append(
            "Containers that moved sandboxes of the account left behind are still running: "
            f"{', '.join(running)}. Stop them on their servers, then erase again."
        )
    if refusals:
        raise AccountTransitionRefused(" ".join(refusals), code="host_cleanup_pending")
    return await erase(
        frozenset((host, sandbox) for host, held_ in copies.items() for sandbox in held_)
    )


async def _clear(storage: Storage, host: str, sandboxes: set[str]) -> _Left:
    """Delete the stopped containers ``host`` has of ``sandboxes``; what it has of them then."""
    row = await storage.host_pool.get_host(host=host)
    manager = sandbox_manager_for_host(row) if row is not None else None
    if manager is None:
        return None

    async def held() -> list[dict[str, Any]]:
        return [row for row in await manager.list_sandboxes() if row.get("sandbox_id") in sandboxes]

    try:
        async with asyncio.timeout(SERVERS_TIMEOUT_S):
            containers = await held()
            if not containers:
                return []
            stopped = [
                item
                for item in containers
                if item.get("running") is False
                and type(item.get("generation")) is int
                and all(
                    isinstance(item.get(key), str) and item[key]
                    for key in ("container_id", "origin_thread_id")
                )
            ]
            for item in await storage.compute_resources.authorize_erased_removals(
                host=host, containers=stopped
            ):
                if await discard_container(manager, item):
                    await storage.compute_resources.record_superseded_removal(
                        request_id=item["request_id"]
                    )
            after = await held()
            running = [str(item.get("container_id"))[:12] for item in after if item.get("running")]
            return running if len(running) == len(after) else None
    except (SandboxManagerError, TimeoutError):
        logger.warning(
            "agent_account_erasure_server_failed",
            exc_info=True,
            extra={"event": "agent_account_erasure_server_failed", "host": host},
        )
        return None
