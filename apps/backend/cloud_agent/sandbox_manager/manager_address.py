"""Where a sandbox manager may live, and the transport that holds every connection to it."""

from __future__ import annotations

import ipaddress
import socket
from typing import TYPE_CHECKING, Any

import httpcore

from cloud_agent.outbound.pinned_dial import (
    DelegatingNetworkBackend,
    transport_dialling_with,
)
from cloud_agent.outbound.tls import shared_tls_context

if TYPE_CHECKING:
    import httpx

#: Addresses no sandbox manager lives at, whatever the allowlist says: link-local holds the cloud
#: metadata services, and a probe there would be a credentialed request to the control plane's own
#: instance identity. Loopback and private ranges stay allowed.
_NEVER_SANDBOX_MANAGER_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


def _literal_address(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address a numeric host names, in any spelling the resolver accepts, else ``None``."""
    name = hostname.rstrip(".")
    try:
        address: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(name)
    except ValueError:
        try:
            # The resolver also takes shorthand ``ip_address`` refuses: "2852039166" and
            # "0xa9fea9fe" both name 169.254.169.254.
            address = ipaddress.IPv4Address(socket.inet_aton(name))
        except (OSError, ValueError):
            return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def never_sandbox_manager(host: str) -> bool:
    """Whether a numeric host is an address no sandbox manager lives at."""
    address = _literal_address(host)
    return address is not None and any(
        address in network for network in _NEVER_SANDBOX_MANAGER_NETWORKS
    )


class ManagerNetworkBackend(DelegatingNetworkBackend):
    """Hold a connection to the address rule before any request, and its token, goes out on it."""

    async def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        """Dial, then refuse an answer from where no sandbox manager lives."""
        stream = await super().connect_tcp(host, port, *args, **kwargs)
        peer = stream.get_extra_info("server_addr")
        if not peer or never_sandbox_manager(str(peer[0])):
            await stream.aclose()
            raise httpcore.ConnectError("the name resolves to where no sandbox manager runs")
        return stream


def manager_transport() -> httpx.AsyncHTTPTransport:
    """The transport of every request to a sandbox manager, streams included; it uses no proxy."""
    return transport_dialling_with(ManagerNetworkBackend, verify=shared_tls_context())
