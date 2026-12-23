"""Read back the exceptions the kernel holds for one bridge.

The host never asks: it converges the sets in one guard step. A test reads them through the guard's
own listing, so it sees what that guard's ``nft`` answers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.network.network_guard import _relay_elements
from cloud_agent_shared.egress import RELAY_FAMILIES, SSH_TARGETS_SET

if TYPE_CHECKING:
    from cloud_agent_host.network.network_guard import HostNetworkGuard


def _endpoints(
    guard: HostNetworkGuard, families: tuple[str, ...], name: str, bridge: str
) -> set[tuple[str, int]]:
    """What the set ``name`` holds for ``bridge`` in every one of ``families``."""
    table = guard.network.table
    with guard._lock.exclusive():
        listings = guard._list_many([["list", "set", family, table, name] for family in families])
    return set.intersection(
        *(
            {
                (address, port)
                for owner, address, port in _relay_elements(
                    guard._set_elements(listing, family, table, name)
                )
                if owner == bridge
            }
            for family, listing in zip(families, listings, strict=True)
        )
    )


def relay_endpoints(guard: HostNetworkGuard, bridge: str) -> set[tuple[str, int]]:
    """The relay exceptions both tables hold for ``bridge``."""
    return _endpoints(guard, RELAY_FAMILIES, "relays", bridge)


def ssh_target_endpoints(guard: HostNetworkGuard, bridge: str) -> set[tuple[str, int]]:
    """The SSH exceptions held for ``bridge``."""
    return _endpoints(guard, ("inet",), SSH_TARGETS_SET, bridge)
