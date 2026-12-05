"""One TLS client context per process, for the HTTP clients built per session or stream.

httpx builds an ``ssl.SSLContext`` for every transport it creates, and building
one loads and parses the whole CA bundle: milliseconds of event-loop CPU each
time. Each MCP session, OAuth metadata fetch, sandbox manager request with no
pooled client to borrow, and sandbox manager terminal or archive stream builds
a client of its own, so each paid that cost to build the same context again.

:func:`shared_tls_context` builds it once per process, with httpx's own
``create_ssl_context()`` and its defaults: the CA bundle httpx would load
(``SSL_CERT_FILE`` or ``SSL_CERT_DIR`` when set, else certifi's), certificates
required and host names checked. Those clients pass it as ``verify=``, so they
verify exactly what a context of their own verified. Each still has its own
transport, connection pool and address pinning; only the context is shared.

Nothing changes the context once it is built, and nothing may: a client that
needs a client certificate, another CA, other ciphers or HTTP/2 builds a context
of its own. httpcore does set the ALPN protocols on the context before every
handshake, from its pool's HTTP/2 setting. Every client given this one speaks
HTTP/1.1 only, so that write is always ``["http/1.1"]``, the value httpcore
would set on a context of the client's own. httpcore offers no session to
resume, so no TLS session passes between clients either, and the control plane
serves from one event loop per process, so the context is never used from two
threads at once.

The bundle is read once per process: a CA bundle changed on disk, or a new
``SSL_CERT_FILE``, takes effect at the next restart rather than at the next
client.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    import ssl


@functools.cache
def shared_tls_context() -> ssl.SSLContext:
    """The process's TLS client context, built on first use exactly as httpx builds one."""
    return httpx.create_ssl_context()


__all__ = ["shared_tls_context"]
