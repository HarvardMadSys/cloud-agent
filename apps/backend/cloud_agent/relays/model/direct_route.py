"""One provider that the model relay reaches inside the deployment's own network.

A provider on the same machine is otherwise reached through its public address, and so through
whatever stands in front of it, such as a proxy that limits the requests of one address. The
operator may name where that provider listens inside, in ``AGENT_MODEL_RELAY_DIRECT_ROUTE``.

It is an environment variable and not an administrator setting because saved keys go there: whoever
runs the machine decides it, and no web session can send them elsewhere. Only requests to the one
origin it names take the route. Every other Base URL, and what an owner may save, keep the rule of
public addresses only.

The address is reached by plain HTTP, since a certificate would name the public host. So it must
be a private one: a mistake here never sends a key over the internet in the clear.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass

import httpx

from cloud_agent.domain.model_sign_in import https_origin
from cloud_agent.outbound.addresses import (
    PRIVATE_NETWORKS,
    EndpointRejected,
    checked_endpoint,
    normalize_url,
    pinned_addresses,
    protected_policy,
)

ENV_DIRECT_ROUTE = "AGENT_MODEL_RELAY_DIRECT_ROUTE"
_FORM = (
    f"{ENV_DIRECT_ROUTE} must be <the provider's https:// origin>=<its http:// address inside>, "
    "each a scheme, a host and a port without a path"
)


class DirectRouteInvalid(ValueError):
    """The variable is set and cannot be used. The message does not repeat its value."""


@dataclass(frozen=True)
class DirectRoute:
    """Requests to ``provider``'s origin go to ``address`` instead."""

    #: The host and port of the provider's public HTTPS origin.
    provider: tuple[str, int]
    #: The origin that is dialled, without a path.
    address: str

    def serves(self, base_url: str) -> bool:
        """Whether requests to ``base_url`` take this route."""
        return https_origin(base_url) == self.provider

    async def origin(self) -> httpx.URL:
        """Where to send a request, its host resolved and pinned for this task's dial.

        Raises :class:`EndpointRejected` when the name has no address, or one that is not private,
        or that is never dialled: a metadata service, or a range this deployment protects.
        """
        policy = protected_policy(allow_private=True, allow_plain_http=True)
        endpoint = await checked_endpoint(self.address, policy)
        if not all(map(_private, pinned_addresses(endpoint.host))):
            raise EndpointRejected(f"{endpoint.host} is not inside the deployment's network")
        return httpx.URL(endpoint.url)


def _private(address: str) -> bool:
    parsed = ipaddress.ip_address(address)
    return any(parsed in network for network in PRIVATE_NETWORKS)


def _origin_only(value: str, scheme: str) -> str:
    """``value`` if it is an origin of that scheme and nothing more."""
    try:
        endpoint = normalize_url(value)
    except EndpointRejected:
        raise DirectRouteInvalid(_FORM) from None
    if endpoint.scheme != scheme or endpoint.url != f"{endpoint.origin}/":
        raise DirectRouteInvalid(_FORM)
    return endpoint.origin


def configured_direct_route() -> DirectRoute | None:
    """The route the environment names; ``None`` without one.

    Raises :class:`DirectRouteInvalid` for a value that names none, so that a mistake shows when
    the relay starts and not as requests that quietly take the public way.
    """
    value = os.environ.get(ENV_DIRECT_ROUTE, "").strip()
    if not value:
        return None
    public, separator, inside = value.partition("=")
    provider = https_origin(_origin_only(public, "https")) if separator else None
    if provider is None:
        raise DirectRouteInvalid(_FORM)
    return DirectRoute(provider=provider, address=_origin_only(inside, "http"))
