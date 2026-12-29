"""Every HTTP client the control plane sends to an outside address with.

Who names the address decides how it is dialled, so each caller says so. Its limits, its proxy and
whether it shares the process's TLS context are the caller's, and so is how long its pool lives.
"""

from __future__ import annotations

from enum import Enum, auto
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, TypedDict, Unpack

import httpx

from cloud_agent.outbound.pinned_dial import pinned_transport

if TYPE_CHECKING:
    import ssl
    from collections.abc import Callable, Mapping


class AddressPolicy(Enum):
    """Who names the address a client sends to."""

    #: A constant, or a setting of the operator, who may name a server on the private network.
    CODE_NAMED = auto()
    #: A person, or a server that a person named. Only an address that ``outbound.addresses``
    #: checked in the same task is dialled, at the addresses it checked, and through no proxy.
    USER_NAMED = auto()


class ClientOptions(TypedDict, total=False):
    """What a caller may choose of its client. httpx's defaults stand for what it leaves out."""

    base_url: str
    cookies: CookieJar
    event_hooks: Mapping[str, list[Callable[..., Any]]]
    headers: Mapping[str, str]
    limits: httpx.Limits
    timeout: httpx.Timeout | float
    trust_env: bool
    #: The process's shared context (``outbound.tls``). Without it the client builds its own.
    verify: ssl.SSLContext


def outbound_client(
    policy: AddressPolicy,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    **options: Unpack[ClientOptions],
) -> httpx.AsyncClient:
    """A client for addresses named as ``policy`` says. It follows no redirect.

    ``transport`` replaces the network in a test.
    """
    if policy is AddressPolicy.USER_NAMED:
        # httpx ignores a client's TLS context and limits when it is given a transport.
        dial = {name: options.pop(name) for name in ("verify", "limits") if name in options}
        transport = transport or pinned_transport(**dial)
    return httpx.AsyncClient(transport=transport, follow_redirects=False, **options)


def outbound_sync_client(
    *, transport: httpx.BaseTransport | None = None, timeout: httpx.Timeout | float
) -> httpx.Client:
    """A client for a worker thread, for an address the code names. It follows no redirect."""
    return httpx.Client(transport=transport, follow_redirects=False, timeout=timeout)


def no_cookies() -> CookieJar:
    """A jar that keeps nothing.

    A client that serves several people, or several pages, would send one answer's cookie with a
    later request.
    """
    return CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
