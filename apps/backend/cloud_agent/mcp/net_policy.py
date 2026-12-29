"""What an MCP connection may send, and the deployment's policy for the addresses it dials."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.outbound.addresses import EndpointRejected, normalize_url, protected_policy

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.outbound.addresses import EgressPolicy

#: Headers a user may not set: each re-targets the request, strips our credential, or directs an
#: intermediary.
FORBIDDEN_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "host",
        "accept-encoding",
        "connection",
        "content-length",
        "cookie",
        "cookie2",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "via",
    }
)

#: Forwarding headers let a caller claim an identity it does not have.
FORBIDDEN_HEADER_PREFIXES: tuple[str, ...] = ("x-forwarded-", "x-real-ip", "forwarded")

#: Names and values together, over all the headers a connection sets.
_MAX_HEADER_BYTES = 8192


def sanitize_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Strip headers a connection may not set, and bound what is left."""
    cleaned: dict[str, str] = {}
    total = 0
    for raw_name, value in headers.items():
        name = (raw_name or "").strip()
        lowered = name.lower()
        if not name or lowered in FORBIDDEN_HEADER_NAMES:
            continue
        if any(lowered.startswith(prefix) for prefix in FORBIDDEN_HEADER_PREFIXES):
            continue
        if not isinstance(value, str):
            raise EndpointRejected(f"header {name!r} must have a string value")
        if "\n" in value or "\r" in value:
            # Header injection.
            raise EndpointRejected(f"header {name!r} contains a line break")
        total += len(name) + len(value)
        if total > _MAX_HEADER_BYTES:
            raise EndpointRejected("this connection sets more header data than a request may carry")
        cleaned[name] = value
    return cleaned


def credential_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Validate credential headers, refusing forbidden names."""
    cleaned = sanitize_headers(headers)
    if len(cleaned) != len(headers):
        raise EndpointRejected("a credential cannot use a reserved or forwarding header")
    return cleaned


def resource_covers(resource: str | None, target: str) -> bool:
    """Whether an OAuth ``resource`` covers the URL being dialled: same origin, path prefix (RFC 8707)."""
    if not resource:
        return True
    try:
        declared = normalize_url(resource)
        actual = normalize_url(target)
    except EndpointRejected:
        return False
    if declared.origin != actual.origin:
        return False
    if declared.path in ("", "/"):
        return True
    return actual.path.startswith(declared.path.rstrip("/") + "/") or actual.path == declared.path


def policy_from_environment() -> EgressPolicy:
    """The deployment's MCP egress policy, from its two switches (default off) and protected blocks."""
    from cloud_agent.settings import boolean_setting

    return protected_policy(
        allow_private=boolean_setting("mcp_allow_private_targets"),
        allow_plain_http=boolean_setting("mcp_allow_plain_http"),
    )
