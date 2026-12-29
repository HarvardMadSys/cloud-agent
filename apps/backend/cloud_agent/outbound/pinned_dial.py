"""Transports that decide where a connection is opened: at the addresses a policy checked."""

from __future__ import annotations

import time
from typing import Any

import httpcore
import httpx

from cloud_agent.outbound.addresses import UncheckedTarget, pinned_addresses


def pinned_transport(**kwargs: Any) -> httpx.AsyncHTTPTransport:
    """An HTTP transport whose pool dials the address the policy checked.

    Without it the dial is a second lookup, which a rebinding name answers
    differently. TLS still verifies the original host name.
    """
    return transport_dialling_with(_PinnedNetworkBackend, **kwargs)


def transport_dialling_with(
    dialler: type[DelegatingNetworkBackend], **kwargs: Any
) -> httpx.AsyncHTTPTransport:
    """An HTTP transport whose pool opens its connections through ``dialler``.

    httpx has no hook for its pool's network backend, so it is replaced, and
    missing internals raise. An explicit transport also ignores ``HTTP_PROXY``, a
    destination nothing validated.
    """
    transport = httpx.AsyncHTTPTransport(**kwargs)
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if pool is None or backend is None:
        raise RuntimeError("httpx no longer exposes the connection pool this address check needs")
    pool._network_backend = dialler(backend)
    return transport


class DelegatingNetworkBackend(httpcore.AsyncNetworkBackend):
    """A pool's own network backend, for a subclass to check what it dials."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Dial as the wrapped backend does."""
        return await self._inner.connect_tcp(
            host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Open a unix socket; nothing here resolves, so nothing is checked."""
        return await self._inner.connect_unix_socket(
            path, timeout=timeout, socket_options=socket_options
        )

    async def sleep(self, seconds: float) -> None:
        """Delegate a retry backoff to the wrapped backend."""
        await self._inner.sleep(seconds)


class _PinnedNetworkBackend(DelegatingNetworkBackend):
    """Dial a checked name at its checked addresses, and refuse any other."""

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Try each validated address in the resolver's order, within one connect budget."""
        pinned = pinned_addresses(host)
        if not pinned:
            raise UncheckedTarget(
                f"{host} was not checked before it was dialled, so it will not be dialled"
            )
        deadline = None if timeout is None else time.monotonic() + timeout
        failure: Exception | None = None
        for address in pinned:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            try:
                return await self._inner.connect_tcp(
                    address,
                    port,
                    timeout=remaining,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Exception as exc:
                failure = exc
        if failure is None:
            raise UncheckedTarget(f"{host} could not be reached within its connect budget")
        raise failure
