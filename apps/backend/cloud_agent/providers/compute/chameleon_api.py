"""The OpenStack requests a Chameleon site answers: identity, then its services.

Keystone trades an application credential for a token and a catalog naming the
other services: reservations (Blazar), servers (Nova), networks (Neutron) and
images (Glance). The token goes only to HTTPS endpoints on the site's own
domain. Errors are fixed text and stable codes: an OpenStack error body is read
only to classify it and never returned, since it could echo the request.
"""

from __future__ import annotations

import hashlib
import json
import re
import ssl
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, NamedTuple
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from cloud_agent.domain.chameleon import CHAMELEON_SITES
from cloud_agent.outbound.http_body import IDENTITY_ENCODING_HEADERS
from cloud_agent.outbound.network_failure import failure_causes
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.cloud_common import (
    STEP_TIMEOUT_S,
    Answer,
    exchange,
    validated_https_url,
)

if TYPE_CHECKING:
    from cloud_agent.ports.external.compute_provider import DiagnosticReason, SecretResolver

#: A token is used until this long before Keystone says it expires.
_TOKEN_MARGIN = timedelta(minutes=5)
#: The services this adapter calls, by their catalog type.
_SERVICES = ("reservation", "compute", "network", "image")


class _Refusal(NamedTuple):
    code: str
    reason: DiagnosticReason
    message: str
    retryable: bool = False


#: No other node type can help with a missing floating IP, so acquire stops early.
FLOATING_IP_UNAVAILABLE: Final = "floating_ip_unavailable"
#: Blazar's refusals of a resource it cannot reserve, raised before the lease
#: is stored. A lease also reserves a public IP: a site can have free hosts and
#: none of its reservable floating IPs, so that refusal is named apart.
_CAPACITY: tuple[tuple[str, _Refusal], ...] = (
    (
        r"\bnot enough floating ips? available\b",
        _Refusal(
            "capacity_unavailable",
            FLOATING_IP_UNAVAILABLE,
            "Chameleon has no public (floating) IP free for the lease: the site's reservable "
            "public IPs are all taken. Free nodes do not help; the server tries again later.",
            True,
        ),
    ),
    (
        r"\bnot enough [a-z ]{1,40}? available\b",
        _Refusal(
            "capacity_unavailable",
            "capacity_unavailable",
            "Chameleon has no matching node free for the lease",
            True,
        ),
    ),
)
#: Neutron's refusals of an on-demand floating IP (HTTP 409): its pool on the
#: network is empty, or the project's floating IP quota is used up.
_PUBLIC_POOL: tuple[tuple[str, _Refusal], ...] = (
    (
        r"\bno more ip addresses available\b"
        r"|\bquota exceeded for resources\b.{0,40}\bfloatingip\b",
        _Refusal(
            "capacity_unavailable",
            FLOATING_IP_UNAVAILABLE,
            "Chameleon has no public (floating) IP left to allocate on demand.",
            True,
        ),
    ),
)
#: Chameleon's usage enforcement refuses a lease or its extension with the
#: portal's own words, which name the project and its balance. Only an extension
#: sent too early is tried again: the window opens as the lease nears its end.
_ENFORCEMENT: tuple[tuple[str, _Refusal], ...] = (
    (
        r"\blease duration\b",
        _Refusal(
            "invalid_configuration",
            "lease_too_long",
            "The lease is longer than this Chameleon site allows. Shorten the initial "
            "duration or the renewal horizon.",
        ),
    ),
    (
        r"\bcan only be extended within\b",
        _Refusal(
            "invalid_configuration",
            "lease_extension_window",
            "Chameleon extends a lease only in its last {window}, so renewal tries again "
            "until then. Set Request before expiry to no more than that.",
            True,
        ),
    ),
    (
        r"\bwould spend\b.{1,80}\bSUs\b",
        _Refusal(
            "permission_denied",
            "allocation_exhausted",
            "Chameleon refused the lease: the project's allocation, or your budget in it, "
            "has too few SUs left. Recharge the allocation or shorten the lease.",
        ),
    ),
    (
        r"\bproject expiration date\b",
        _Refusal(
            "permission_denied",
            "allocation_expired",
            "Chameleon refused the lease: it would end after the project's allocation "
            "expires. Renew the allocation or shorten the lease.",
        ),
    ),
    (
        r"\bnot permitted to reserve\b",
        _Refusal(
            "permission_denied",
            "reservation_not_permitted",
            "Chameleon does not let this project reserve one of the node types, such as a "
            "GPU node. Remove it from the node types.",
        ),
    ),
)
#: The extension window a refusal names, in seconds.
_WINDOW = re.compile(r"\bwithin (\d{1,9}) seconds\b", re.IGNORECASE)
#: Chameleon's own, for a refusal that names none and for saying it before one.
EXTENSION_WINDOW_S = 48 * 3600


def _match(message: str, table: tuple[tuple[str, _Refusal], ...]) -> _Refusal | None:
    for pattern, refusal in table:
        if re.search(pattern, message, re.IGNORECASE):
            return refusal
    return None


def _refusal(name: str, method: str, status: int, message: str) -> _Refusal:
    """What an unsuccessful status and its message mean, in fixed words."""
    authenticating = name.startswith("identity.")
    if status in {400, 403} and (enforced := _match(message, _ENFORCEMENT)):
        named = _WINDOW.search(message)
        seconds = int(named.group(1)) if named else EXTENSION_WINDOW_S
        window = f"{seconds / 3600:g} hours ({seconds // 60} minutes)"
        return enforced._replace(message=enforced.message.format(window=window))
    if status in {401, 403}:
        return _Refusal(
            "credential_invalid" if status == 401 else "permission_denied",
            "authorization_denied",
            "Chameleon rejected this application credential. Create a new application "
            "credential at the account's site and save it on this Chameleon account."
            if status == 401 or authenticating
            else "Chameleon denied access",
        )
    if status == 404:
        return _Refusal("not_found", "resource_not_found", "Chameleon resource was not found")
    pool = _PUBLIC_POOL if name == "network.floatingips.post" else ()
    if shortage := _match(message, pool + _CAPACITY):
        return shortage
    if status == 429:
        return _Refusal("rate_limited", "rate_limited", "Chameleon request limit reached", True)
    if status >= 500:
        # A server error after a mutation may follow a committed change.
        safe = method == "GET" or authenticating
        return _Refusal(
            "temporarily_unavailable" if safe else "result_unknown",
            "provider_server_error",
            "Chameleon could not confirm the request",
            safe,
        )
    return _Refusal(
        "request_rejected",
        "invalid_request" if status in {400, 409, 422} else "http_rejected",
        "Chameleon rejected the request",
    )


def chameleon_site_url(value: str) -> str:
    """One of Chameleon's bare-metal identity URLs, or "" for any other address.

    That URL decides where the credential secret is sent.
    """
    url = validated_https_url(value)
    return url if url in {site for _, site in CHAMELEON_SITES} else ""


def same_site(endpoint: str, auth_url: str) -> bool:
    """Whether a catalog endpoint is HTTPS on the identity service's own site.

    A site's services share its identity host's domain, less the first label.
    """
    try:
        url = urlsplit(endpoint)
        _ = url.port
    except ValueError:
        return False
    host, auth_host = url.hostname or "", urlsplit(auth_url).hostname or ""
    if url.scheme != "https" or not host or url.username or url.password:
        return False
    domain = auth_host.partition(".")[2] if auth_host.count(".") > 1 else auth_host
    return host == auth_host or host.endswith("." + domain)


@dataclass(frozen=True)
class Session:
    """A token and the service endpoints it may be sent to."""

    #: The account the token was issued for, to replace a revoked token.
    credential_ref: str
    token: str
    endpoints: dict[str, str]
    project_id: str
    expires_at: datetime


def _error_message(body: bytes) -> str:
    """The short public message of an OpenStack error body, or "".

    Services nest it differently: ``{"error": {"message": ...}}`` (Keystone),
    ``{"NeutronError": {"message": ...}}``, ``{"badRequest": {"message": ...}}``
    (Nova) or ``{"error_message": ...}`` (Blazar). Only classification reads it.
    """
    try:
        value = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(value, dict):
        return ""
    for holder in (value, *value.values()):
        if isinstance(holder, dict):
            for key in ("error_message", "message", "faultstring", "description"):
                if isinstance(holder.get(key), str):
                    return " ".join(holder[key].split())[:500]
    return ""


def operation_name(service: str, method: str, path: str) -> str:
    """Name a request without its identifiers or query values."""
    parts = [
        part
        for part in path.split("?", 1)[0].strip("/").split("/")
        if part and not re.fullmatch(r"[0-9a-fA-F-]{32,36}|v[0-9.]+", part)
    ]
    resource = parts[0] if parts else "root"
    if parts[1:] and parts[-1] == "tokens":
        resource = "tokens"
    return f"{service}.{resource}.{method.lower()}"


def _connection_failure(error: BaseException, endpoint: str) -> str:
    """Why no byte reached the site, in fixed phrases naming its endpoint only."""
    if any(isinstance(cause, ssl.SSLCertVerificationError) for cause in failure_causes(error)):
        return (
            f"Chameleon could not be reached: the certificate at {endpoint} could not be verified."
        )
    if isinstance(error, httpx.ConnectTimeout | httpx.PoolTimeout):
        return (
            f"Chameleon could not be reached: {endpoint} did not accept a connection within "
            f"{STEP_TIMEOUT_S:g} seconds."
        )
    return f"Chameleon could not be reached at {endpoint}."


@dataclass(frozen=True)
class Reply:
    """A successful answer, its JSON checked only when it is read."""

    name: str
    answer: Answer
    #: Whether it answers a read or a sign-in, which may be sent again when nobody can read it.
    read: bool

    @property
    def status(self) -> int:
        """The HTTP status."""
        return self.answer.status

    def json(self) -> dict[str, Any]:
        """The response's JSON object, or a safe ``invalid_response``."""
        reason: DiagnosticReason = "response_too_large"
        if not self.answer.too_large:
            reason = "invalid_json_response"
            with suppress(ValueError):
                value = json.loads(self.answer.body)
                if isinstance(value, dict):
                    return value
                reason = "invalid_response_shape"
        raise ProviderError(
            "invalid_response",
            "Chameleon returned an unreadable response",
            retryable=self.read,
            diagnostics={
                "provider_operation": self.name,
                "http_status": self.status,
                "provider_reason_code": reason,
            },
        )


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
        now = datetime.now(UTC)
        cached = self._sessions.get(key)
        if cached is not None and cached.expires_at - _TOKEN_MARGIN > now:
            return cached
        body = {
            "auth": {
                "identity": {
                    "methods": ["application_credential"],
                    "application_credential": {"id": credential_id, "secret": secret},
                }
            }
        }
        reply = await self._send("identity", "POST", auth_url + "/auth/tokens", None, body)
        session = self._parse_token(reply, auth_url, credential_ref)
        # One account's tokens replace each other; nothing else is kept.
        self._sessions = {k: v for k, v in self._sessions.items() if v.expires_at > now}
        self._sessions[key] = session
        return session

    @staticmethod
    def _parse_token(reply: Reply, auth_url: str, credential_ref: str) -> Session:
        token = reply.answer.headers.get("x-subject-token", "")
        detail = reply.json().get("token")
        if not token or not isinstance(detail, dict):
            raise ProviderError(
                "invalid_response", "Chameleon returned no token", retryable=reply.read
            )
        try:
            expires_at = datetime.fromisoformat(str(detail.get("expires_at")))
        except ValueError:
            raise ProviderError(
                "invalid_response", "Chameleon token has no expiry", retryable=reply.read
            ) from None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        endpoints: dict[str, str] = {}
        for service in detail.get("catalog") or []:
            if not isinstance(service, dict) or service.get("type") not in _SERVICES:
                continue
            for endpoint in service.get("endpoints") or []:
                if (
                    isinstance(endpoint, dict)
                    and endpoint.get("interface") == "public"
                    and isinstance(endpoint.get("url"), str)
                    and same_site(endpoint["url"], auth_url)
                ):
                    endpoints.setdefault(service["type"], endpoint["url"].rstrip("/"))
        missing = [service for service in _SERVICES if service not in endpoints]
        if missing:
            raise ProviderError(
                "provider_unavailable",
                "This Chameleon site does not offer "
                + ", ".join(missing)
                + " on its own HTTPS address. Check the account's site.",
            )
        # Blazar's catalog entry usually names its API version; requests need it.
        if not re.search(r"/v1(?:/|$)", endpoints["reservation"]):
            endpoints["reservation"] += "/v1"
        project = detail.get("project")
        return Session(
            credential_ref=credential_ref,
            token=token,
            endpoints=endpoints,
            project_id=str(project.get("id")) if isinstance(project, dict) else "",
            expires_at=expires_at,
        )

    async def call(
        self,
        session: Session,
        service: str,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Reply:
        """Send one request to a service the token's catalog names.

        Keystone can revoke a token before it expires. A 401 is answered once
        with a fresh token for the same account; a second 401 stands.
        """
        try:
            return await self._send(
                service, method, session.endpoints[service] + path, session.token, payload
            )
        except ProviderError as exc:
            if exc.code != "credential_invalid":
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
    ) -> Reply:
        parsed = urlsplit(url)
        name = operation_name(service, method, parsed.path)
        headers = {"Accept": "application/json", **IDENTITY_ENCODING_HEADERS}
        if token is not None:
            headers["X-Auth-Token"] = token
        diagnostics: dict[str, str | int | bool] = {"provider_operation": name}
        try:
            answer = await exchange(self._client, method, url, headers, payload)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # No byte left this process: even a mutation is safe to send again.
            raise ProviderError(
                "temporarily_unavailable",
                _connection_failure(exc, parsed.netloc),
                retryable=True,
                diagnostics={**diagnostics, "provider_reason_code": "connect_failed"},
            ) from None
        except (httpx.RequestError, TimeoutError):
            if method != "GET" and token is not None:
                raise ProviderError(
                    "result_unknown",
                    "Chameleon request outcome is unknown",
                    diagnostics={**diagnostics, "provider_reason_code": "request_outcome_unknown"},
                ) from None
            raise ProviderError(
                "temporarily_unavailable",
                f"Chameleon at {parsed.netloc} did not return a complete response.",
                retryable=True,
                diagnostics={**diagnostics, "provider_reason_code": "request_failed"},
            ) from None
        if answer.status < 300:
            return Reply(name, answer, read=method == "GET" or token is None)
        refusal = _refusal(name, method, answer.status, _error_message(answer.body))
        diagnostics |= {"http_status": answer.status, "provider_reason_code": refusal.reason}
        # OpenStack names a request "req-" and a UUID; diagnostics keep UUIDs.
        request_id = answer.headers.get("x-openstack-request-id", "")
        if re.fullmatch(r"req-[0-9a-f-]{36}", request_id):
            with suppress(ValueError):
                diagnostics["provider_request_id"] = str(UUID(request_id[4:]))
        raise ProviderError(
            refusal.code, refusal.message, retryable=refusal.retryable, diagnostics=diagnostics
        )
