"""The OpenStack requests a Chameleon site answers: identity, then its services.

Split from :mod:`cloud_agent.providers.compute.chameleon`. A Chameleon site is
an OpenStack cloud. Its identity service (Keystone) trades an application
credential for a token and a catalog naming the other services: reservations
(Blazar), servers (Nova), networks (Neutron) and images (Glance). Every request
carries the token to an HTTPS endpoint on the site's own domain, never follows
a redirect, and keeps a bounded body. Errors are fixed text and stable codes:
an OpenStack error body is read only to classify it and never returned, since
it could echo the request.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import ssl
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from cloud_agent.domain.chameleon import CHAMELEON_SITES
from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.ports.external.compute_provider import ProviderError

if TYPE_CHECKING:
    from cloud_agent.ports.external.compute_provider import SecretResolver

#: The largest body kept from a successful response, enforced as it arrives.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
#: An error body is read only for the short message that classifies it.
_MAX_ERROR_BYTES = 16 * 1024
#: httpx's limit on each step of a request: connecting, and each read or write.
STEP_TIMEOUT_S = 60.0
#: One request from connect to its last body byte.
_REQUEST_DEADLINE_S = 180.0
#: A token is used until this long before Keystone says it expires.
_TOKEN_MARGIN = timedelta(minutes=5)
#: The services this adapter calls, by their catalog type.
SERVICES = ("reservation", "compute", "network", "image")
#: Blazar's refusals of a resource it cannot reserve, raised before the lease
#: is stored: ``NotEnoughHostsAvailable`` or ``NotEnoughFloatingIPAvailable``.
_CAPACITY = re.compile(r"\bnot enough [a-z ]{1,40}? available\b", re.IGNORECASE)
#: A lease also reserves a public IP: a site can have free hosts and none of
#: its reservable floating IPs, so this refusal is named apart.
_FLOATING_IP_SHORTAGE = re.compile(r"\bnot enough floating ips? available\b", re.IGNORECASE)
#: A floating IP refusal: no other node type can help, so acquire stops early.
FLOATING_IP_UNAVAILABLE = "floating_ip_unavailable"
#: Neutron's refusals of an on-demand floating IP (HTTP 409): its pool on the
#: network is empty, or the project's floating IP quota is used up.
_PUBLIC_POOL_EMPTY = re.compile(
    r"\bno more ip addresses available\b|\bquota exceeded for resources\b.{0,40}\bfloatingip\b",
    re.IGNORECASE,
)
#: Chameleon's usage enforcement refuses a lease or its extension through
#: Blazar's external service filter, which answers 400 with the portal's own
#: words; upstream Blazar's lease-length filter answers 400 as well. Each such
#: refusal maps to a code, a reason, fixed text and whether to try again, so
#: the body itself, which names the project and its balance, is never
#: returned. Only an extension sent too early is tried again: the window
#: opens as the lease nears its end, and renewal sends one request per end.
_ENFORCEMENT: tuple[tuple[re.Pattern[str], str, str, str, bool], ...] = (
    (
        re.compile(r"\blease duration\b", re.IGNORECASE),
        "invalid_configuration",
        "lease_too_long",
        "The lease is longer than this Chameleon site allows. Shorten the initial "
        "duration or the renewal horizon.",
        False,
    ),
    (
        re.compile(r"\bcan only be extended within\b", re.IGNORECASE),
        "invalid_configuration",
        "lease_extension_window",
        "Chameleon extends a lease only in its last {window}, so renewal tries again "
        "until then. Set Request before expiry to no more than that.",
        True,
    ),
    (
        re.compile(r"\bwould spend\b.{1,80}\bSUs\b", re.IGNORECASE),
        "permission_denied",
        "allocation_exhausted",
        "Chameleon refused the lease: the project's allocation, or your budget in it, "
        "has too few SUs left. Recharge the allocation or shorten the lease.",
        False,
    ),
    (
        re.compile(r"\bproject expiration date\b", re.IGNORECASE),
        "permission_denied",
        "allocation_expired",
        "Chameleon refused the lease: it would end after the project's allocation "
        "expires. Renew the allocation or shorten the lease.",
        False,
    ),
    (
        re.compile(r"\bnot permitted to reserve\b", re.IGNORECASE),
        "permission_denied",
        "reservation_not_permitted",
        "Chameleon does not let this project reserve one of the node types, such as a "
        "GPU node. Remove it from the node types.",
        False,
    ),
)
#: The extension window an enforcement refusal names, in seconds; Chameleon's
#: is 48 hours.
_WINDOW = re.compile(r"\bwithin (\d{1,9}) seconds\b", re.IGNORECASE)
_DEFAULT_WINDOW_S = 48 * 3600


def enforcement_refusal(message: str) -> tuple[str, str, str, bool] | None:
    """The code, reason, fixed text and retry for a usage-enforcement refusal, if it is one."""
    for pattern, code, reason, text, retryable in _ENFORCEMENT:
        if pattern.search(message):
            named = _WINDOW.search(message)
            seconds = int(named.group(1)) if named else _DEFAULT_WINDOW_S
            window = f"{seconds / 3600:g} hours ({seconds // 60} minutes)"
            return code, reason, text.format(window=window), retryable
    return None


def chameleon_site_url(value: str) -> str:
    """One of Chameleon's bare-metal identity URLs, or "" for any other address.

    That URL decides where the credential secret is sent, so only the sites
    the provider supports may receive it.
    """
    url = validated_auth_url(value)
    return url if url in {site for _, site in CHAMELEON_SITES} else ""


def validated_auth_url(value: str) -> str:
    """The identity URL with no trailing slash, or "" when it may not carry a secret."""
    try:
        url = urlsplit(value.strip())
        valid = (
            url.scheme == "https"
            and bool(url.hostname)
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
        )
        _ = url.port
    except ValueError:
        valid = False
    return value.strip().rstrip("/") if valid else ""


def _site_domain(host: str) -> str:
    """The domain a site's services share: its identity host less the first label."""
    labels = host.lower().split(".")
    return ".".join(labels[1:]) if len(labels) > 2 else host.lower()


def same_site(endpoint: str, auth_url: str) -> bool:
    """Whether a catalog endpoint is HTTPS on the identity service's own site."""
    try:
        url, auth = urlsplit(endpoint), urlsplit(auth_url)
        _ = url.port
    except ValueError:
        return False
    host, auth_host = (url.hostname or "").lower(), (auth.hostname or "").lower()
    if url.scheme != "https" or not host or url.username or url.password:
        return False
    return host == auth_host or host.endswith("." + _site_domain(auth_host))


@dataclass(frozen=True)
class Session:
    """A token and the service endpoints it may be sent to."""

    token: str
    endpoints: dict[str, str]
    project_id: str
    expires_at: datetime
    #: The account the token was issued for, to replace a revoked token.
    credential_ref: str | None = None


def _error_message(body: bytes) -> str:
    """The short public message of an OpenStack error body, or "".

    Services nest it differently: ``{"error": {"message": ...}}`` (Keystone),
    ``{"NeutronError": {"message": ...}}``, ``{"badRequest": {"message": ...}}``
    (Nova) or ``{"error_message": ...}`` (Blazar). Only classification reads it.
    """
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError):
        return ""
    if not isinstance(value, dict):
        return ""
    for key in ("error_message", "message", "description"):
        if isinstance(value.get(key), str):
            return " ".join(value[key].split())[:500]
    for nested in value.values():
        if isinstance(nested, dict):
            for key in ("message", "faultstring", "description"):
                if isinstance(nested.get(key), str):
                    return " ".join(nested[key].split())[:500]
    return ""


def operation_name(service: str, method: str, path: str) -> str:
    """Name a request without its identifiers or query values."""
    parts = [
        part
        for part in path.split("?", 1)[0].strip("/").split("/")
        if part and not re.fullmatch(r"[0-9a-fA-F-]{32,36}|v[0-9.]+", part)
    ]
    resource = parts[0] if parts else "root"
    if len(parts) > 1 and parts[-1] == "tokens":
        resource = "tokens"
    return f"{service}.{resource}.{method.lower()}"


def _failure(error: BaseException, endpoint: str) -> str:
    """Why no byte reached the site, in fixed phrases naming its endpoint only."""
    pending: list[BaseException] = [error]
    causes: list[BaseException] = []
    while pending:
        current = pending.pop()
        if current in causes:
            continue
        causes.append(current)
        pending.extend(c for c in (current.__cause__, current.__context__) if c is not None)
    if any(isinstance(cause, ssl.SSLCertVerificationError) for cause in causes):
        return (
            f"Chameleon could not be reached: the certificate at {endpoint} could not be verified."
        )
    if isinstance(error, httpx.ConnectTimeout | httpx.PoolTimeout):
        return (
            f"Chameleon could not be reached: {endpoint} did not accept a connection within "
            f"{STEP_TIMEOUT_S:g} seconds."
        )
    return f"Chameleon could not be reached at {endpoint}."


class ChameleonApi:
    """Authenticated, bounded requests to one Chameleon site's services."""

    def __init__(
        self, *, resolver: SecretResolver, client: httpx.AsyncClient | None = None
    ) -> None:
        self._resolver = resolver
        self._client = client
        self._sessions: dict[str, Session] = {}

    async def session(self, credential_ref: str) -> Session:
        """A current token for this account, from cache while it is valid.

        The cache key covers the site, credential ID and secret, so an
        administrator's rotation or a changed site takes effect at once.
        """
        auth_url = chameleon_site_url(await self._resolver.resolve(f"{credential_ref}:auth_url"))
        credential_id = (
            await self._resolver.resolve(f"{credential_ref}:application_credential_id")
        ).strip()
        secret = await self._resolver.resolve(credential_ref)
        if not auth_url or not credential_id or not secret.strip() or "\n" in secret:
            raise ProviderError(
                "credential_invalid", "Chameleon credential is missing or malformed"
            )
        key = hashlib.sha256("\0".join((auth_url, credential_id, secret)).encode()).hexdigest()
        cached = self._sessions.get(key)
        if cached is not None and cached.expires_at - _TOKEN_MARGIN > datetime.now(UTC):
            return cached
        body = {
            "auth": {
                "identity": {
                    "methods": ["application_credential"],
                    "application_credential": {"id": credential_id, "secret": secret},
                }
            }
        }
        response = await self._send("identity", "POST", auth_url + "/auth/tokens", None, body)
        session = replace(self._parse_token(response, auth_url), credential_ref=credential_ref)
        # One account's tokens replace each other; nothing else is kept.
        self._sessions = {
            k: v for k, v in self._sessions.items() if v.expires_at > datetime.now(UTC)
        }
        self._sessions[key] = session
        return session

    @staticmethod
    def _parse_token(response: httpx.Response, auth_url: str) -> Session:
        token = response.headers.get("x-subject-token", "")
        data = json_object(response, "identity", "POST", "/auth/tokens")
        detail = data.get("token")
        if not token or not isinstance(detail, dict):
            raise ProviderError("invalid_response", "Chameleon returned no token")
        try:
            expires_at = datetime.fromisoformat(str(detail["expires_at"]).replace("Z", "+00:00"))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
        except (KeyError, ValueError):
            raise ProviderError("invalid_response", "Chameleon token has no expiry") from None
        endpoints: dict[str, str] = {}
        for service in detail.get("catalog") or []:
            if not isinstance(service, dict) or service.get("type") not in SERVICES:
                continue
            for endpoint in service.get("endpoints") or []:
                if (
                    isinstance(endpoint, dict)
                    and endpoint.get("interface") == "public"
                    and isinstance(endpoint.get("url"), str)
                    and same_site(endpoint["url"], auth_url)
                ):
                    endpoints.setdefault(str(service["type"]), endpoint["url"].rstrip("/"))
        # Blazar's catalog entry usually names its API version; requests need it.
        reservation = endpoints.get("reservation")
        if reservation and not re.search(r"/v1(?:/|$)", reservation):
            endpoints["reservation"] = reservation + "/v1"
        missing = [service for service in SERVICES if service not in endpoints]
        if missing:
            raise ProviderError(
                "provider_unavailable",
                "This Chameleon site does not offer "
                + ", ".join(missing)
                + " on its own HTTPS address. Check the account's site.",
            )
        project = detail.get("project")
        project_id = str(project.get("id")) if isinstance(project, dict) else ""
        return Session(
            token=token, endpoints=endpoints, project_id=project_id, expires_at=expires_at
        )

    async def call(
        self,
        session: Session,
        service: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send one request to a service the token's catalog names.

        Keystone can revoke a token before it expires. A 401 is answered once
        with a fresh token for the same account; a second 401 stands.
        """
        try:
            return await self._send(
                service, method, session.endpoints[service] + path, session.token, payload
            )
        except ProviderError as exc:
            if exc.code != "credential_invalid" or session.credential_ref is None:
                raise
            self._sessions = {k: v for k, v in self._sessions.items() if v.token != session.token}
            fresh = await self.session(session.credential_ref)
            return await self._send(
                service, method, fresh.endpoints[service] + path, fresh.token, payload
            )

    async def _send(
        self,
        service: str,
        method: str,
        url: str,
        token: str | None,
        payload: dict[str, Any] | None,
    ) -> httpx.Response:
        path = urlsplit(url).path
        name = operation_name(service, method, path)
        headers = {"Accept": "application/json", **IDENTITY_ENCODING_HEADERS}
        if token is not None:
            headers["X-Auth-Token"] = token
        endpoint = urlsplit(url).netloc
        try:
            async with asyncio.timeout(_REQUEST_DEADLINE_S):
                if self._client is not None:
                    response = await self._exchange(self._client, method, url, headers, payload)
                else:
                    async with httpx.AsyncClient() as client:
                        response = await self._exchange(client, method, url, headers, payload)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # No byte left this process: even a mutation is safe to send again.
            raise ProviderError(
                "temporarily_unavailable",
                _failure(exc, endpoint),
                retryable=True,
                diagnostics={"provider_operation": name, "provider_reason_code": "connect_failed"},
            ) from None
        except (httpx.RequestError, TimeoutError):
            mutation = method != "GET" and token is not None
            raise ProviderError(
                "result_unknown" if mutation else "temporarily_unavailable",
                "Chameleon request outcome is unknown"
                if mutation
                else f"Chameleon at {endpoint} did not return a complete response.",
                retryable=not mutation,
                diagnostics={
                    "provider_operation": name,
                    "provider_reason_code": "request_outcome_unknown"
                    if mutation
                    else "request_failed",
                },
            ) from None
        return self._checked(response, name, method, token is None)

    @staticmethod
    def _checked(
        response: httpx.Response, name: str, method: str, authenticating: bool
    ) -> httpx.Response:
        status = response.status_code
        message = _error_message(response.content) if status >= 400 else ""
        diagnostics: dict[str, str | int | bool] = {
            "provider_operation": name,
            "http_status": status,
        }
        request_id = response.headers.get("x-openstack-request-id", "")
        if re.fullmatch(r"req-[0-9a-f-]{36}", request_id):
            # OpenStack names a request "req-" and a UUID; diagnostics keep UUIDs.
            with suppress(ValueError):
                diagnostics["provider_request_id"] = str(UUID(request_id[4:]))
        refusal = enforcement_refusal(message) if status in {400, 403} else None
        if refusal is not None:
            code, reason, text, retryable = refusal
            diagnostics["provider_reason_code"] = reason
            raise ProviderError(code, text, retryable=retryable, diagnostics=diagnostics)
        if status in {401, 403}:
            diagnostics["provider_reason_code"] = "authorization_denied"
            raise ProviderError(
                "credential_invalid" if status == 401 else "permission_denied",
                "Chameleon rejected this application credential. Create a new application "
                "credential at the account's site and save it on this Chameleon account."
                if status == 401 or authenticating
                else "Chameleon denied access",
                diagnostics=diagnostics,
            )
        if status == 404:
            diagnostics["provider_reason_code"] = "resource_not_found"
            raise ProviderError(
                "not_found", "Chameleon resource was not found", diagnostics=diagnostics
            )
        if _FLOATING_IP_SHORTAGE.search(message):
            diagnostics["provider_reason_code"] = FLOATING_IP_UNAVAILABLE
            raise ProviderError(
                "capacity_unavailable",
                "Chameleon has no public (floating) IP free for the lease: the site's "
                "reservable public IPs are all taken. Free nodes do not help; the server "
                "tries again later.",
                retryable=True,
                diagnostics=diagnostics,
            )
        if name == "network.floatingips.post" and _PUBLIC_POOL_EMPTY.search(message):
            diagnostics["provider_reason_code"] = FLOATING_IP_UNAVAILABLE
            raise ProviderError(
                "capacity_unavailable",
                "Chameleon has no public (floating) IP left to allocate on demand.",
                retryable=True,
                diagnostics=diagnostics,
            )
        if _CAPACITY.search(message):
            diagnostics["provider_reason_code"] = "capacity_unavailable"
            raise ProviderError(
                "capacity_unavailable",
                "Chameleon has no matching node free for the lease",
                retryable=True,
                diagnostics=diagnostics,
            )
        if status == 429:
            diagnostics["provider_reason_code"] = "rate_limited"
            raise ProviderError(
                "rate_limited",
                "Chameleon request limit reached",
                retryable=True,
                diagnostics=diagnostics,
            )
        if status >= 500:
            diagnostics["provider_reason_code"] = "provider_server_error"
            # A server error after a mutation may follow a committed change.
            mutation = method != "GET" and not authenticating
            raise ProviderError(
                "result_unknown" if mutation else "temporarily_unavailable",
                "Chameleon could not confirm the request",
                retryable=not mutation,
                diagnostics=diagnostics,
            )
        if status >= 300:
            diagnostics["provider_reason_code"] = (
                "invalid_request" if status in {400, 409, 422} else "http_rejected"
            )
            raise ProviderError(
                "request_rejected", "Chameleon rejected the request", diagnostics=diagnostics
            )
        return response

    @staticmethod
    async def _exchange(
        client: httpx.AsyncClient,
        method: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any] | None,
    ) -> httpx.Response:
        async with client.stream(
            method,
            url,
            headers=headers,
            json=payload,
            follow_redirects=False,
            timeout=STEP_TIMEOUT_S,
        ) as streamed:
            status = streamed.status_code
            limit = MAX_RESPONSE_BYTES if status < 300 else _MAX_ERROR_BYTES
            body = bytearray()
            too_large = False
            async for chunk in iter_response_bytes(streamed):
                if len(body) + len(chunk) > limit:
                    too_large = status < 300
                    body.clear()
                    break
                body.extend(chunk)
            kept: dict[str, str] = {}
            for header in ("content-type", "x-subject-token", "x-openstack-request-id"):
                value = streamed.headers.get(header)
                if value:
                    kept[header] = value[:4096]
            response = httpx.Response(
                status, headers=kept, content=bytes(body), request=streamed.request
            )
            if too_large:
                response.extensions["chameleon_response_too_large"] = True
            return response


def json_object(response: httpx.Response, service: str, method: str, path: str) -> dict[str, Any]:
    """The response's JSON object, or a safe ``invalid_response``."""
    reason = "invalid_json_response"
    if response.extensions.get("chameleon_response_too_large") is True:
        reason = "response_too_large"
    else:
        with suppress(ValueError, UnicodeError):
            value = json.loads(response.content)
            if isinstance(value, dict):
                return value
            reason = "invalid_response_shape"
    raise ProviderError(
        "invalid_response",
        "Chameleon returned an unreadable response",
        diagnostics={
            "provider_operation": operation_name(service, method, path),
            "http_status": response.status_code,
            "provider_reason_code": reason,
        },
    )
