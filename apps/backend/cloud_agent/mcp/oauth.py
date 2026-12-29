"""OAuth for remote MCP servers: discovery, registration, PKCE and refresh."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from cloud_agent.mcp.transports import TransportError
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    EndpointRejected,
    normalize_url,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

#: RFC 9728.
PROTECTED_RESOURCE_WELL_KNOWN = "/.well-known/oauth-protected-resource"
#: RFC 8414 and OpenID Connect.
AS_METADATA_WELL_KNOWN = "/.well-known/oauth-authorization-server"
OIDC_METADATA_WELL_KNOWN = "/.well-known/openid-configuration"

#: How long a started flow stays resumable, a login with a second factor included.
FLOW_LIFETIME = timedelta(minutes=15)

#: The answers that say that an address has no document. Any other refusal may pass.
_NOT_HERE = frozenset({404, 410})

#: What an issuer that keeps refresh tokens for those who ask gives one for (OpenID Connect
#: Core, section 11).
OFFLINE_ACCESS = "offline_access"

RegistrationKind = Literal["preregistered", "dcr"]


class OAuthError(RuntimeError):
    """Raised when a flow cannot proceed, with a diagnosis a user can act on."""

    def __init__(self, message: str, *, kind: str = "needs_authorization") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ProtectedResourceMetadata:
    """What a resource publishes about itself and its authorization servers."""

    resource: str
    authorization_servers: tuple[str, ...] = ()
    scopes_supported: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuthorizationServerMetadata:
    """The subset of authorization-server metadata this client uses."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None
    scopes_supported: tuple[str, ...] = ()
    code_challenge_methods_supported: tuple[str, ...] = ("S256",)
    token_endpoint_auth_methods_supported: tuple[str, ...] = ("none",)
    #: Empty when the server does not say.
    prompt_values_supported: tuple[str, ...] = ()

    def allows_public_clients(self) -> bool:
        """Whether a client with no secret may use the token endpoint."""
        return "none" in self.token_endpoint_auth_methods_supported

    def secret_method(self) -> str | None:
        """How a client with a secret may authenticate, if this platform can do it."""
        for method in ("client_secret_basic", "client_secret_post"):
            if method in self.token_endpoint_auth_methods_supported:
                return method
        return None


def protected_resource_metadata_urls(resource_url: str) -> tuple[str, ...]:
    """Candidate metadata URLs for a resource: under its path (RFC 9728), then at the root."""
    endpoint = normalize_url(resource_url)
    root = f"{endpoint.origin}{PROTECTED_RESOURCE_WELL_KNOWN}"
    path = endpoint.path.rstrip("/")
    return (f"{root}{path}", root) if path else (root,)


def authorization_server_metadata_urls(issuer: str) -> tuple[str, ...]:
    """Candidate metadata URLs for an issuer, keeping its path (RFC 8414)."""
    try:
        parts = urlsplit(issuer)
    except ValueError as exc:
        raise OAuthError(
            "the authorization server's address is not a valid URL", kind="protocol_incompatible"
        ) from exc
    base = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    candidates = (
        f"{base}{AS_METADATA_WELL_KNOWN}{path}",
        f"{base}{OIDC_METADATA_WELL_KNOWN}{path}",
    )
    # OpenID Connect Discovery puts its document under the issuer's path, not before it.
    return (*candidates, f"{base}{path}{OIDC_METADATA_WELL_KNOWN}") if path else candidates


def parse_protected_resource_metadata(
    payload: Mapping[str, Any], *, expect: str
) -> ProtectedResourceMetadata:
    """Read a protected-resource document, checking it describes ``expect``."""
    resource = str(payload.get("resource") or "").strip()
    if not resource:
        raise OAuthError("the resource metadata does not name a resource")
    if not _same_resource(resource, expect):
        raise OAuthError(f"the metadata at this address describes {resource!r}, not {expect!r}")
    return ProtectedResourceMetadata(
        resource=resource,
        authorization_servers=_string_tuple(payload.get("authorization_servers")),
        scopes_supported=_string_tuple(payload.get("scopes_supported")),
    )


def parse_authorization_server_metadata(
    payload: Mapping[str, Any], *, expected_issuer: str
) -> AuthorizationServerMetadata:
    """Read an authorization-server document, checking its issuer matches.

    The check stops a document that redirects the whole flow to an attacker's endpoints.
    """
    issuer = str(payload.get("issuer") or "").strip().rstrip("/")
    if not issuer:
        raise OAuthError("the authorization server metadata does not name an issuer")
    if issuer != expected_issuer.rstrip("/"):
        raise OAuthError(
            f"the metadata at this address names issuer {issuer!r}, not {expected_issuer!r}"
        )
    authorization_endpoint = str(payload.get("authorization_endpoint") or "")
    token_endpoint = str(payload.get("token_endpoint") or "")
    if not authorization_endpoint or not token_endpoint:
        raise OAuthError(
            "the authorization server metadata is missing an authorization or token endpoint"
        )
    _validate_authorization_endpoint(authorization_endpoint)
    return AuthorizationServerMetadata(
        issuer=issuer,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        registration_endpoint=_optional_string(payload.get("registration_endpoint")),
        scopes_supported=_string_tuple(payload.get("scopes_supported")),
        code_challenge_methods_supported=_string_tuple(
            payload.get("code_challenge_methods_supported")
        )
        or ("plain",),
        token_endpoint_auth_methods_supported=_string_tuple(
            payload.get("token_endpoint_auth_methods_supported")
        )
        or ("client_secret_basic",),
        prompt_values_supported=_string_tuple(payload.get("prompt_values_supported")),
    )


def _validate_authorization_endpoint(endpoint: str) -> None:
    """Accept only unambiguous HTTPS destinations: the browser navigates here, past the egress checks."""
    try:
        if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in endpoint):
            raise EndpointRejected("whitespace and control characters are not allowed")
        if "\\" in endpoint:
            raise EndpointRejected("backslashes are not allowed")
        normalized = normalize_url(endpoint)
        parts = urlsplit(endpoint)
        if normalized.scheme != "https":
            raise EndpointRejected("an absolute HTTPS URL is required")
        if parts.username is not None or parts.password is not None:
            raise EndpointRejected("URL credentials are not allowed")
        if "#" in endpoint:
            raise EndpointRejected("URL fragments are not allowed")
    except EndpointRejected as exc:
        raise OAuthError(
            f"the authorization server has an invalid authorization endpoint: {exc}",
            kind="protocol_incompatible",
        ) from exc


def _same_resource(left: str, right: str) -> bool:
    """Match the resource identity, including Slack's official transport alias."""
    try:
        resource = normalize_url(left).url.rstrip("/")
        endpoint = normalize_url(right).url.rstrip("/")
        if resource == endpoint:
            return True
        # Slack's /mcp resource metadata names its origin as the audience. Bound to that pair: a
        # generic origin match could cross tenants.
        return (
            resource == "https://mcp.slack.com"
            and endpoint == "https://mcp.slack.com/mcp"
            and not urlsplit(left).fragment
            and not urlsplit(right).fragment
        )
    except EndpointRejected:
        return False


def _string_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(item) for item in raw if isinstance(item, (str, int, float)))


def _optional_string(raw: Any) -> str | None:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


@dataclass(frozen=True)
class ClientIdentity:
    """Who the platform is, as far as the authorization server is concerned."""

    client_id: str
    registration: RegistrationKind
    #: Present only for a confidential client. It never leaves the platform.
    client_secret: str | None = None
    auth_method: str = "none"


def choose_registration(
    metadata: AuthorizationServerMetadata,
    *,
    preregistered_client_id: str | None = None,
    preregistered_client_secret: str | None = None,
) -> ClientIdentity:
    """Pick a pre-registered client, or else dynamic registration."""
    if preregistered_client_id:
        if preregistered_client_secret:
            method = metadata.secret_method()
            if method is None:
                raise OAuthError(
                    "this authorization server does not support client secret authentication "
                    "with Basic credentials or form parameters for the registered client.",
                    kind="client_registration_required",
                )
        elif metadata.allows_public_clients():
            method = "none"
        else:
            raise OAuthError(
                "this authorization server requires a client secret. Provide the registered "
                "client's secret in the connection's auth settings.",
                kind="client_registration_required",
            )
        return ClientIdentity(
            client_id=preregistered_client_id,
            registration="preregistered",
            client_secret=preregistered_client_secret,
            auth_method=method,
        )
    if metadata.registration_endpoint:
        # Many servers list only the methods with a secret, and issue one at registration.
        method = "none" if metadata.allows_public_clients() else metadata.secret_method()
        if method is None:
            raise OAuthError(
                "this server registers clients only for a way of signing in that the platform "
                "does not support.",
                kind="protocol_incompatible",
            )
        return ClientIdentity(client_id="", registration="dcr", auth_method=method)
    credentials = "client id" if metadata.allows_public_clients() else "client id and secret"
    raise OAuthError(
        "this server does not support automatic client registration. Provide a "
        f"{credentials} for it in the connection's auth settings.",
        kind="client_registration_required",
    )


def registration_request_body(
    *,
    client_name: str,
    redirect_uris: Sequence[str],
    scopes: Sequence[str],
    auth_method: str,
) -> dict[str, Any]:
    """The body for a dynamic client registration request."""
    body: dict[str, Any] = {
        "client_name": client_name,
        "redirect_uris": list(redirect_uris),
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": auth_method,
    }
    if scopes:
        # An empty list registers a client that may ask for no scope at all.
        body["scope"] = " ".join(scopes)
    return body


def parse_registration_response(payload: Mapping[str, Any], *, asked_for: str) -> ClientIdentity:
    """Read a dynamic registration response to a request that asked for this method.

    The issuer may choose another one, and names it (RFC 7591 section 3.2.1).
    """
    client_id = str(payload.get("client_id") or "")
    if not client_id:
        raise OAuthError("the registration response did not contain a client id")
    secret = payload.get("client_secret")
    default = "none"
    if secret:
        default = "client_secret_basic" if asked_for == "none" else asked_for
    method = str(payload.get("token_endpoint_auth_method") or default)
    return ClientIdentity(
        client_id=client_id,
        registration="dcr",
        client_secret=str(secret) if secret else None,
        auth_method=method,
    )


@dataclass(frozen=True)
class PkcePair:
    """A PKCE verifier and its S256 challenge."""

    verifier: str
    challenge: str

    @classmethod
    def generate(cls) -> PkcePair:
        """Create a fresh pair from a high-entropy verifier."""
        verifier = secrets.token_urlsafe(64)[:128]
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return cls(verifier=verifier, challenge=challenge)


def new_state() -> str:
    """A single-use, high-entropy state value."""
    return secrets.token_urlsafe(32)


def state_hash(state: str) -> str:
    """The stored form of a state value, which a database read cannot replay."""
    return hashlib.sha256(state.encode()).hexdigest()


@dataclass(frozen=True)
class OAuthFlow:
    """One started authorization."""

    state: str
    pkce: PkcePair
    client: ClientIdentity
    metadata: AuthorizationServerMetadata
    resource: str
    redirect_uri: str
    scopes: tuple[str, ...] = ()

    def authorization_url(self) -> str:
        """Build the URL the user's browser is sent to."""
        _validate_authorization_endpoint(self.metadata.authorization_endpoint)
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.client.client_id,
            "redirect_uri": self.redirect_uri,
            "state": self.state,
            "code_challenge": self.pkce.challenge,
            "code_challenge_method": "S256",
            # RFC 8707: one server's token cannot be replayed against another's endpoint.
            "resource": self.resource,
        }
        if self.scopes:
            params["scope"] = " ".join(self.scopes)
        if self.metadata.issuer.rstrip("/") == "https://accounts.google.com":
            # Google returns a refresh token only for offline access, and again only with consent.
            params["access_type"] = "offline"
            params["prompt"] = "consent"
        elif OFFLINE_ACCESS in self.scopes and self._takes_consent_prompt():
            # OpenID Connect ignores the scope without it.
            params["prompt"] = "consent"
        separator = "&" if urlsplit(self.metadata.authorization_endpoint).query else "?"
        return f"{self.metadata.authorization_endpoint}{separator}{urlencode(params)}"

    def _takes_consent_prompt(self) -> bool:
        """Whether the issuer has not ruled out the prompt, or chosen one in its own address."""
        known = self.metadata.prompt_values_supported
        query = parse_qs(urlsplit(self.metadata.authorization_endpoint).query)
        return (not known or "consent" in known) and "prompt" not in query


@dataclass(frozen=True)
class TokenRequest:
    """One token-endpoint request, with the client authentication it needs."""

    url: str
    data: Mapping[str, str]
    client: ClientIdentity

    def form(self) -> dict[str, str]:
        """The form body, with the client secret in it unless Basic was negotiated: never both."""
        body = dict(self.data)
        if self.client.client_secret and not self.uses_basic_auth():
            body["client_secret"] = self.client.client_secret
        return body

    def uses_basic_auth(self) -> bool:
        """Whether this client authenticates with an ``Authorization`` header."""
        return bool(self.client.client_secret) and self.client.auth_method == "client_secret_basic"

    def headers(self) -> dict[str, str]:
        """The request headers, including Basic credentials when negotiated."""
        headers = {
            "content-type": "application/x-www-form-urlencoded",
            "accept": "application/json",
        }
        if self.uses_basic_auth():
            # RFC 6749 section 2.3.1: percent-encoded before being joined.
            credentials = f"{quote(self.client.client_id, safe='')}:{quote(self.client.client_secret or '', safe='')}"
            encoded = base64.b64encode(credentials.encode()).decode()
            headers["authorization"] = f"Basic {encoded}"
        return headers


@dataclass(frozen=True)
class TokenSet:
    """What a token response gave us."""

    access_token: str
    refresh_token: str | None = None
    expires_at: datetime | None = None
    scopes: tuple[str, ...] = ()


def parse_token_response(payload: Mapping[str, Any]) -> TokenSet:
    """Read a token response into the shape the credential row stores."""
    access_token = str(payload.get("access_token") or "")
    if not access_token:
        raise OAuthError("the token response did not contain an access token")
    refresh = payload.get("refresh_token")
    scope = payload.get("scope")
    return TokenSet(
        access_token=access_token,
        refresh_token=str(refresh) if refresh else None,
        expires_at=_expiry(payload.get("expires_in")),
        scopes=tuple(scope.split()) if isinstance(scope, str) else (),
    )


def _expiry(expires_in: Any) -> datetime | None:
    """When a token that lasts ``expires_in`` seconds expires; ``None`` if that names no date.

    Never a failure: the issuer may already have replaced the refresh token this answer holds.
    Some issuers send the number as text.
    """
    if not isinstance(expires_in, (int, float, str)):
        return None
    try:
        seconds = float(expires_in)
        return datetime.now(UTC) + timedelta(seconds=seconds) if seconds > 0 else None
    except (ValueError, OverflowError):
        return None


def apply_refresh(previous: str, response: TokenSet, *, rotates: bool) -> tuple[str, bool]:
    """The refresh token to keep after a refresh, and whether the issuer rotates them.

    A response that omits one means "keep the one you have", from any issuer
    (RFC 6749 section 6). So rotation is recorded only once a *different* token
    came back, and an omission is never refused: an issuer that did invalidate
    the stored token says so at the next refresh.
    """
    current = response.refresh_token or previous
    return current, rotates or current != previous


def default_scopes(
    resource_metadata: ProtectedResourceMetadata | None,
    server_metadata: AuthorizationServerMetadata,
    requested: Sequence[str] = (),
) -> tuple[str, ...]:
    """The scopes to ask for: the connection's own, or the resource's, or the server's."""
    if requested:
        return tuple(requested)
    if resource_metadata and resource_metadata.scopes_supported:
        return resource_metadata.scopes_supported
    return server_metadata.scopes_supported


def scopes_to_ask_for(
    resource_metadata: ProtectedResourceMetadata | None,
    server_metadata: AuthorizationServerMetadata,
    granted: Sequence[str] = (),
) -> tuple[str, ...]:
    """The scopes of a sign-in: what the server names now, not what an earlier one was granted.

    A server may have added a scope since. ``granted`` counts only where it names none.
    ``offline_access`` is added where the issuer lists it: such an issuer gives a refresh token
    only for it (SEP-2207), and without one the connection ends with its first access token.
    """
    scopes = default_scopes(resource_metadata, server_metadata) or tuple(granted)
    if scopes and OFFLINE_ACCESS in server_metadata.scopes_supported:
        scopes = tuple(dict.fromkeys((*scopes, OFFLINE_ACCESS)))
    return scopes


def scopes_granted_before(granted: Sequence[str], named: Sequence[str]) -> tuple[str, ...]:
    """``granted``, with ``offline_access`` where ``named`` holds it.

    Many issuers leave that one out of the scopes they say they granted.
    """
    offline = [scope for scope in named if scope == OFFLINE_ACCESS]
    return tuple(dict.fromkeys((*granted, *offline))) if granted else ()


def registrable_scopes(
    metadata: AuthorizationServerMetadata, scopes: Sequence[str], granted: Sequence[str]
) -> tuple[tuple[str, ...], ...]:
    """The scopes to register a client for, each tried once the issuer called the one before invalid.

    A server may name a scope that its issuer does not allow. So after all of ``scopes`` come those
    that the issuer lists too, or else the ones it granted before, and then none by name, for which
    the issuer chooses the client's itself.
    """
    listed = tuple(scope for scope in scopes if scope in metadata.scopes_supported)
    if not listed or len(listed) == len(scopes):
        listed = scopes_granted_before(granted, scopes)
    return tuple(dict.fromkeys((tuple(scopes), listed, ())))


def fewer_scopes(
    asked: Sequence[str],
    *,
    error: str,
    named: Sequence[str],
    granted: Sequence[str],
    may_name_none: bool,
) -> tuple[str, ...] | None:
    """What to ask for once the issuer refused ``asked`` with ``error``; ``None`` for nothing else.

    A client registered by hand may be allowed less than the server names. Tried in turn: what the
    metadata names, the same without ``offline_access``, what was granted before, the same without
    ``offline_access``, and, with ``may_name_none``, no scope by name, which leaves the choice to
    the issuer. A refusal moves on in this order, so asking again comes to an end.
    """

    def online(scopes: Sequence[str]) -> tuple[str, ...]:
        return tuple(scope for scope in scopes if scope != OFFLINE_ACCESS)

    before = scopes_granted_before(granted, named)
    steps = {
        frozenset(step): tuple(step)
        for step in (named, online(named), before, online(before), ())
        if step or may_name_none
    }
    order, refused = list(steps), frozenset(asked)
    if refused not in steps:
        return None
    later = order[order.index(refused) + 1 :]
    if error == "invalid_request" and OFFLINE_ACCESS in refused:
        # It may mean the prompt that goes with the scope.
        later = [step for step in later if OFFLINE_ACCESS not in step]
    elif error != "invalid_scope":
        return None
    return steps[later[0]] if later else None


def same_issuer(left: str, right: str | None) -> bool:
    """Whether two issuers are one, whichever of them was written with a trailing slash."""
    return right is not None and left.rstrip("/") == right.rstrip("/")


async def _resource_metadata(
    fetch: Callable[..., Awaitable[Mapping[str, Any]]],
    challenge: Callable[..., Awaitable[str | None]] | None,
    *,
    resource_url: str,
    policy: EgressPolicy,
) -> tuple[ProtectedResourceMetadata | None, RuntimeError | None, bool]:
    """What the resource publishes about itself, or the last failure and whether it has nothing.

    It has nothing when each address says so and a refused request names no other one. After any
    other failure there may be a document that names another authorization server.
    """

    async def read(url: str) -> ProtectedResourceMetadata:
        payload = await fetch(url, policy=policy)
        return parse_protected_resource_metadata(payload, expect=resource_url)

    failure: RuntimeError | None = None
    absent = True
    well_known = protected_resource_metadata_urls(resource_url)
    for candidate in well_known:
        try:
            return await read(candidate), None, False
        except RuntimeError as exc:
            failure = exc
            absent = absent and isinstance(exc, TransportError) and exc.status in _NOT_HERE
    if challenge is None:
        return None, failure, absent
    try:
        named = await challenge(resource_url, policy=policy)
        if named is None:
            return None, failure, absent
        if named not in well_known:
            return await read(named), None, False
    except RuntimeError as exc:
        failure = exc
    return None, failure, False


async def discover_authorization_server(
    fetch: Callable[..., Awaitable[Mapping[str, Any]]],
    *,
    resource_url: str,
    policy: EgressPolicy,
    issuer: str | None = None,
    challenge: Callable[..., Awaitable[str | None]] | None = None,
) -> tuple[ProtectedResourceMetadata | None, AuthorizationServerMetadata]:
    """Find the authorization server that one MCP endpoint names now.

    ``issuer`` is the one its last sign-in used: kept while the endpoint still lists it, and used
    when the endpoint's own metadata cannot be read.
    ``fetch`` reads one metadata document (``transports.fetch_metadata``), and ``challenge`` asks
    the endpoint where its own one is (``transports.named_resource_metadata``).
    """
    last_error: Exception | None
    resource_metadata, last_error, absent = await _resource_metadata(
        fetch, challenge, resource_url=resource_url, policy=policy
    )
    if resource_metadata is not None:
        servers = resource_metadata.authorization_servers
        if not servers:
            raise OAuthError(
                "this server publishes resource metadata but names no authorization server"
            )
        issuer = next((server for server in servers if same_issuer(server, issuer)), servers[0])
    elif issuer is None:
        if not absent:
            raise OAuthError(
                f"could not find this server's authorization server metadata: {last_error}",
                kind="protocol_incompatible",
            )
        # MCP before 2025-06-18: a server is its own authorization server, at its origin.
        issuer = normalize_url(resource_url).origin

    for candidate in authorization_server_metadata_urls(issuer):
        try:
            payload = await fetch(candidate, policy=policy)
            metadata = parse_authorization_server_metadata(payload, expected_issuer=issuer)
        except RuntimeError as exc:
            last_error = exc
            continue
        if "S256" not in metadata.code_challenge_methods_supported:
            raise OAuthError(
                "this authorization server does not accept S256 PKCE, which this platform "
                "requires for a browser-based flow",
                kind="protocol_incompatible",
            )
        return resource_metadata, metadata
    raise OAuthError(
        f"could not read the authorization server metadata for {issuer}: {last_error}",
        kind="protocol_incompatible",
    )


def redirect_uri(base_url: str, provider: str) -> str:
    """The exact callback one connection will use, which must equal the registered one."""
    return f"{base_url.rstrip('/')}/v1/agent/mcp/oauth/callback/{provider}"
