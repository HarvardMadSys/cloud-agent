"""Which address a request came from: a client's own, a proxy's, or one a caller chose.

The socket peer is a proxy's whenever something sits in front of the control
plane. Two kinds of proxy are believed when they say in ``X-Forwarded-For``
who their client was:

- the shipped edge (``deploy/control-plane/edge.nginx.conf``), which
  overwrites that header with the address it derived. It is recognised by
  its Compose service name, :data:`EDGE_SERVICE`: the peer must be an address
  that name resolves to on the deployment's network. Without the edge the
  name resolves to nothing, and nothing is believed this way;
- with ``AGENT_TRUST_PROXY_HEADERS`` on, every peer, for a deployment whose
  own proxy is the only way to the API.

Anything else that reaches the API directly, such as a host through its
tunnel or the web app's server, is recorded as the peer it is, and chooses
no address of its own by sending the header.

An address in a loopback, private or link-local range is a proxy's or a
whole local network's, not one client's (:func:`is_local`). The per-address
abuse limits never key a window on one, or every client behind that proxy
would share one window that anyone could fill.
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

#: The shipped edge's Compose service name, which Docker's resolver answers on
#: the deployment's network for as long as the edge runs.
EDGE_SERVICE = "edge"
#: How long a resolution of the edge's name is used before it is made again:
#: a restarted edge may come back on another address.
EDGE_REFRESH_S = 30.0
#: Where a proxy, a tunnel's end or a local network connects from: the ranges
#: the edge itself takes forwarded addresses from.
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

#: An ``X-Forwarded-For`` entry that carries the caller's port as well:
#: ``198.51.100.7:40001``, or ``[2001:db8::7]:40001``. A bracketed address may
#: come without one.
_ENTRY_WITH_PORT = re.compile(r"\[(?P<bracketed>[^\]]+)\](?::[0-9]+)?|(?P<host>[^:\[\]]+):[0-9]+")


def forwarded_address(entry: str) -> str | None:
    """The IP address an ``X-Forwarded-For`` entry names, in one spelling; ``None`` if none.

    Without its port, compressed and in lower case, and an IPv4 address mapped
    into IPv6 (``::ffff:198.51.100.7``) as the IPv4 address: one caller is
    recorded one way, as the abuse limits already key it (``client_bucket``).
    """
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

    A lookup never waits for the resolver: a request is matched against the
    last answer, and a stale one starts a single refresh in a thread of its
    own. Until the first answer, and for a moment after the edge comes back
    on a new address, its requests are matched against none and count as the
    local peer they are, never as a client of their own choosing.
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


#: This process's view of the shipped edge.
EDGE = EdgePeers()


__all__ = [
    "EDGE",
    "EDGE_REFRESH_S",
    "EDGE_SERVICE",
    "LOCAL_NETWORKS",
    "EdgePeers",
    "forwarded_address",
    "is_local",
]
