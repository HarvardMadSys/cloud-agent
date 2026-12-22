"""Which address a request came from: a client's own, a proxy's, or one a caller chose.

Two kinds of peer are believed about their client in ``X-Forwarded-For``: the shipped
edge, recognised by the addresses its Compose service name resolves to, and any peer
with ``AGENT_TRUST_PROXY_HEADERS`` on. Anything else is recorded as the peer it is.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

EDGE_SERVICE = "edge"
#: A restarted edge may come back on another address.
EDGE_REFRESH_S = 30.0
#: Where a proxy, a tunnel's end or a local network connects from.
LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

#: An ``X-Forwarded-For`` entry with the caller's port, or a bracketed address.
_ENTRY_WITH_PORT = re.compile(r"\[(?P<bracketed>[^\]]+)\](?::[0-9]+)?|(?P<host>[^:\[\]]+):[0-9]+")


def forwarded_address(entry: str) -> str | None:
    """The IP address an ``X-Forwarded-For`` entry names, in one spelling; ``None`` if none."""
    with_port = _ENTRY_WITH_PORT.fullmatch(entry)
    address = entry if with_port is None else with_port["bracketed"] or with_port["host"]
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def is_local(address: str) -> bool:
    """Whether ``address`` is a loopback, private or link-local one: no one client's own."""
    normalized = forwarded_address(address)
    if normalized is None:
        return False
    ip = ipaddress.ip_address(normalized)
    return any(ip in network for network in LOCAL_NETWORKS)


def _resolve(name: str) -> frozenset[str]:
    """Every address ``name`` resolves to, in one spelling each."""
    found = set()
    for *_rest, sockaddr in socket.getaddrinfo(name, None, type=socket.SOCK_STREAM):
        address = forwarded_address(str(sockaddr[0]))
        if address is not None:
            found.add(address)
    return frozenset(found)


class EdgePeers:
    """The addresses the edge's service name resolves to, refreshed off the request path.

    Until the first answer, the edge's requests count as the local peer they are.
    """

    def __init__(
        self,
        name: str = EDGE_SERVICE,
        *,
        resolve: Callable[[str], frozenset[str]] = _resolve,
        refresh_s: float = EDGE_REFRESH_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Watch ``name``; ``resolve`` answers it, at most every ``refresh_s`` seconds."""
        self._name = name
        self._resolve = resolve
        self._refresh_s = refresh_s
        self._clock = clock
        self._lock = threading.Lock()
        self._addresses: frozenset[str] = frozenset()
        self._refreshed_at: float | None = None
        self._refreshing = False

    def include(self, address: str) -> bool:
        """Whether ``address``, in one spelling, is one of the edge's, as last resolved."""
        self._refresh_if_stale()
        return address in self._addresses

    def _refresh_if_stale(self) -> None:
        now = self._clock()
        with self._lock:
            fresh = self._refreshed_at is not None and now - self._refreshed_at < self._refresh_s
            if fresh or self._refreshing:
                return
            self._refreshing = True
        threading.Thread(target=self.refresh, name="edge-peer-refresh", daemon=True).start()

    def refresh(self) -> None:
        """Resolve the name now: what lookups match against until the next refresh."""
        try:
            found = self._resolve(self._name)
        except OSError:
            # No edge on this network, or no resolver: nothing is the edge.
            found = frozenset()
        with self._lock:
            self._addresses = found
            self._refreshed_at = self._clock()
            self._refreshing = False


EDGE = EdgePeers()
