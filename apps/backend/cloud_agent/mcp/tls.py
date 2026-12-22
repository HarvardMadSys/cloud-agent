"""One TLS client context per process: building one parses the whole CA bundle on the event loop.

Nothing may change the shared context: a client that needs a client certificate,
another CA or HTTP/2 builds its own. A CA bundle changed on disk takes effect at
the next restart.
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
