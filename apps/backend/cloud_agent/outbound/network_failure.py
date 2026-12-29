"""Plain words for a request that failed on the network."""

from __future__ import annotations

import errno
import socket
import ssl
from typing import Literal

import httpx

from cloud_agent.logging_utils import get_logger

logger = get_logger(__name__)

#: OpenSSL's verify results for the certificate problems an owner can name.
_CERTIFICATE_EXPIRED = 10
_CERTIFICATE_NAME_MISMATCH = frozenset({62, 64})
#: Self-signed (18, 19), or signed by an authority the platform does not trust (20, 21).
_CERTIFICATE_UNTRUSTED = frozenset({18, 19, 20, 21})
#: A lookup that answered: the name has no address. Any other failure is the lookup's own.
_NO_SUCH_NAME = frozenset({socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)})
_NO_ROUTE = frozenset({errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN, errno.ENETDOWN})
_CERTIFICATE_PROBLEMS = {
    "expired": "its certificate has expired",
    "name_mismatch": "its certificate is not valid for that name",
    "untrusted": "its certificate is self-signed or from an authority this platform does not trust",
    "unverified": "its certificate could not be verified",
}
_CUT_OFF = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def failure_causes(error: BaseException) -> list[BaseException]:
    """The error and every exception it was raised from or while handling, once each."""
    found: list[BaseException] = []
    seen: set[int] = set()
    pending = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        found.append(current)
        pending.extend(
            cause for cause in (current.__cause__, current.__context__) if cause is not None
        )
        # A name with several addresses fails with one error per address tried.
        pending.extend(getattr(current, "exceptions", ()))
    return found


def certificate_problem(
    causes: list[BaseException],
) -> Literal["expired", "name_mismatch", "untrusted", "unverified"] | None:
    """What is wrong with the peer's certificate, or None when it was not the cause."""
    verification = next(
        (cause for cause in causes if isinstance(cause, ssl.SSLCertVerificationError)), None
    )
    # httpx can carry an OpenSSL failure as text alone.
    reported = [
        text
        for text in (str(cause).lower() for cause in causes)
        if "certificate" in text
        and any(phrase in text for phrase in ("verify", "expired", "self-signed", "unknown ca"))
    ]
    if verification is None and not reported:
        return None
    code = verification.verify_code if verification is not None else None
    if code == _CERTIFICATE_EXPIRED or (code is None and any("expired" in t for t in reported)):
        return "expired"
    if code in _CERTIFICATE_NAME_MISMATCH:
        return "name_mismatch"
    if code in _CERTIFICATE_UNTRUSTED or (
        code is None and any("self-signed" in t or "unknown ca" in t for t in reported)
    ):
        return "untrusted"
    return "unverified"


def _lookup_problem(failure: socket.gaierror) -> str:
    if failure.errno in _NO_SUCH_NAME:
        return "that name does not exist or has no address"
    if failure.errno == socket.EAI_AGAIN:
        return "the name could not be looked up right now; try again later"
    return "the name could not be looked up"


def network_failure(error: BaseException, *, log: bool = True) -> str:
    """Why ``error`` stopped a request, in fixed plain words that never quote it.

    The order matters where two readings meet: a refused certificate also ended the
    connection, and a handshake cut short by a connect timeout leaves an SSL error.

    An error with no words here is logged with its message, unless ``log`` is false: the message
    may name an address that has to stay out of the log.
    """
    if isinstance(error, httpx.DecodingError):
        return str(error)
    causes = failure_causes(error)
    certificate = certificate_problem(causes)
    if certificate is not None:
        return _CERTIFICATE_PROBLEMS[certificate]
    lookup = next((cause for cause in causes if isinstance(cause, socket.gaierror)), None)
    if lookup is not None:
        return _lookup_problem(lookup)
    if any(isinstance(cause, ConnectionRefusedError) for cause in causes):
        return "the connection was refused; check that the server is running at that address"
    if any(isinstance(cause, httpx.ConnectTimeout | httpx.PoolTimeout) for cause in causes):
        return "the connection was not accepted in time"
    if any(isinstance(cause, OSError) and cause.errno in _NO_ROUTE for cause in causes):
        return "there is no network route to that address"
    if any(isinstance(cause, _CUT_OFF) for cause in causes):
        return "the connection was closed unexpectedly"
    if any(isinstance(cause, httpx.TimeoutException | TimeoutError) for cause in causes):
        return "no answer arrived in time"
    if any(isinstance(cause, httpx.RemoteProtocolError) for cause in causes):
        return "the server ended the connection without a complete answer"
    if any(
        isinstance(cause, ssl.SSLError)
        and not isinstance(cause, ssl.SSLWantReadError | ssl.SSLWantWriteError)
        for cause in causes
    ):
        return "a secure connection could not be set up; check that the address's port serves HTTPS"
    if log:
        logger.info(
            "agent_mcp_network_failure",
            extra={"event": "agent_mcp_network_failure"},
            exc_info=error,
        )
    return "the network connection failed"
