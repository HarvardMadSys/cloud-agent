"""Plain words for a request that failed on the network.

A dial or a read that fails raises operating-system and library wording:
``[Errno 111] Connect call failed ('203.0.113.7', 443)``, ``[Errno -2] Name or
service not known``, ``All connection attempts failed``, ``[SSL:
CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate
(_ssl.c:1006)``. A connection's owner reads it on the connection's card and in a
failed tool call, where it looks like a crash, differs by platform, and buries
the one fact they can act on. :func:`network_failure` inspects the exception and
every exception it was raised from to choose a fixed phrase, and never quotes
them. Callers raise their own error *from* the original, so a log that records
the traceback keeps every detail; a failure no phrase covers is logged here.
"""

from __future__ import annotations

import errno
import socket
import ssl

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
_CUT_OFF = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def _causes(error: BaseException) -> list[BaseException]:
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


def _certificate_problem(causes: list[BaseException]) -> str | None:
    """What is wrong with the server's certificate, when that is why the dial failed."""
    verification = next(
        (cause for cause in causes if isinstance(cause, ssl.SSLCertVerificationError)), None
    )
    # httpx can carry an OpenSSL failure as text alone, without the SSL error.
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
        return "its certificate has expired"
    if code in _CERTIFICATE_NAME_MISMATCH:
        return "its certificate is not valid for that name"
    if code in _CERTIFICATE_UNTRUSTED or (
        code is None and any("self-signed" in t or "unknown ca" in t for t in reported)
    ):
        return "its certificate is self-signed or from an authority this platform does not trust"
    return "its certificate could not be verified"


def _lookup_problem(failure: socket.gaierror) -> str:
    """Why a name did not turn into an address."""
    if failure.errno in _NO_SUCH_NAME:
        return "that name does not exist or has no address"
    if failure.errno == socket.EAI_AGAIN:
        return "the name could not be looked up right now; try again later"
    return "the name could not be looked up"


def network_failure(error: BaseException) -> str:
    """Why ``error`` stopped a request, in fixed plain words.

    The phrase follows a caller's own lead -- "the server could not be reached:
    ...", "mcp.example.com could not be resolved: ..." -- so it starts in lower
    case and names no subject of its own. The order matters where two readings
    meet: a certificate failure is checked first, because the handshake that
    refused it also ended the connection, and a connect timeout before other TLS
    errors, because a handshake cut short by the timeout leaves an SSL error
    behind that is no certificate problem.

    One reply is refused rather than lost: a compressed body, which the
    platform's own reader (:mod:`cloud_agent.mcp.http_body`) refuses before any
    decoder runs, in words of its own that are kept.
    """
    if isinstance(error, httpx.DecodingError):
        return str(error)
    causes = _causes(error)
    certificate = _certificate_problem(causes)
    if certificate is not None:
        return certificate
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
    logger.info(
        "agent_mcp_network_failure",
        extra={"event": "agent_mcp_network_failure"},
        exc_info=error,
    )
    return "the network connection failed"


__all__ = ["network_failure"]
