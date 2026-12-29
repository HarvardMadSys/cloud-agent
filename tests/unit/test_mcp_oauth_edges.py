"""Discovery, registration and token parsing, branch by branch."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from cloud_agent.mcp import oauth
from cloud_agent.outbound.addresses import EgressPolicy

_RESOURCE = "https://mcp.example.com/mcp"
_ISSUER = "https://auth.example.com"


class _Fetcher:
    """A metadata server with a scripted answer per URL."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.requested: list[str] = []

    async def __call__(self, url: str, *, policy: EgressPolicy) -> dict[str, Any]:
        """Return the scripted document, or raise what the script says."""
        del policy
        self.requested.append(url)
        answer = self.answers.get(url)
        if answer is None:
            raise RuntimeError(f"nothing scripted for {url}")
        if isinstance(answer, Exception):
            raise answer
        return answer


def _policy() -> EgressPolicy:
    return EgressPolicy()


def _resource_metadata(*servers: str, resource: str = _RESOURCE) -> dict[str, Any]:
    return {"resource": resource, "authorization_servers": list(servers)}


def _server_metadata(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "issuer": _ISSUER,
        "authorization_endpoint": f"{_ISSUER}/authorize",
        "token_endpoint": f"{_ISSUER}/token",
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }
    document.update(overrides)
    return document


class TestBrowserAuthorizationEndpoint:
    """Discovery must never turn server metadata into executable navigation."""

    @pytest.mark.parametrize(
        "endpoint",
        [
            "javascript:alert(document.domain)",
            "data:text/html,<script>alert(1)</script>",
            "http://localhost:8080/authorize",
            "//login.example.com/authorize",
            "https:///authorize",
            "https://login.example.com:65536/authorize",
            "https://[invalid]/authorize",
            "https://user:password@login.example.com/authorize",
            "https://@login.example.com/authorize",
            "https://login.example.com/authorize#fragment",
            "https://login.example.com\\authorize",
            "https://login.example.com/authorize\x00",
        ],
    )
    def test_discovery_refuses_unsafe_browser_destinations(self, endpoint: str) -> None:
        """Scheme checks also cover malformed URLs and parser ambiguities."""
        with pytest.raises(oauth.OAuthError, match="invalid authorization endpoint") as raised:
            oauth.parse_authorization_server_metadata(
                _server_metadata(authorization_endpoint=endpoint), expected_issuer=_ISSUER
            )
        assert raised.value.kind == "protocol_incompatible"

    @pytest.mark.parametrize(
        "endpoint",
        [
            "https://login.other.example:8443/oauth/authorize?audience=mcp%3Aread",
            "https://[::1]:8443/authorize",
        ],
    )
    def test_cross_origin_https_and_existing_queries_remain_valid(self, endpoint: str) -> None:
        """Provider discovery does not imply that the login shares the issuer origin."""
        metadata = oauth.parse_authorization_server_metadata(
            _server_metadata(
                authorization_endpoint=endpoint, token_endpoint="http://connector.internal/token"
            ),
            expected_issuer=_ISSUER,
        )
        flow = oauth.OAuthFlow(
            state="state",
            pkce=oauth.PkcePair.generate(),
            client=oauth.ClientIdentity(client_id="client", registration="preregistered"),
            metadata=metadata,
            resource=_RESOURCE,
            redirect_uri="http://127.0.0.1:13002/api/v1/agent/mcp/oauth/callback/7",
        )
        result = flow.authorization_url()
        assert result.startswith(endpoint + ("&" if urlsplit(endpoint).query else "?"))
        query = parse_qs(urlsplit(result).query)
        assert query["client_id"] == ["client"]
        assert query["state"] == ["state"]
        assert query["redirect_uri"] == [flow.redirect_uri]
        assert metadata.token_endpoint == "http://connector.internal/token"

    def test_url_construction_rechecks_metadata_that_bypassed_discovery(self) -> None:
        """An old or directly constructed metadata object is not a browser capability."""
        metadata = oauth.parse_authorization_server_metadata(
            _server_metadata(), expected_issuer=_ISSUER
        )
        flow = oauth.OAuthFlow(
            state="state",
            pkce=oauth.PkcePair.generate(),
            client=oauth.ClientIdentity(client_id="client", registration="preregistered"),
            metadata=replace(metadata, authorization_endpoint="javascript:alert(1)"),
            resource=_RESOURCE,
            redirect_uri="https://agents.example.com/callback",
        )
        with pytest.raises(oauth.OAuthError, match="invalid authorization endpoint"):
            flow.authorization_url()


class TestDiscovery:
    """Finding the authorization server, or saying why not."""

    async def test_a_known_issuer_serves_while_the_resource_document_cannot_be_read(self) -> None:
        fetcher = _Fetcher(
            {f"{_ISSUER}/.well-known/oauth-authorization-server": _server_metadata()}
        )
        resource, server = await oauth.discover_authorization_server(
            fetcher, resource_url=_RESOURCE, policy=_policy(), issuer=_ISSUER
        )
        assert resource is None
        assert server.issuer == _ISSUER
        assert fetcher.requested == [
            *oauth.protected_resource_metadata_urls(_RESOURCE),
            f"{_ISSUER}/.well-known/oauth-authorization-server",
        ]

    @pytest.mark.parametrize(
        ("listed", "used"),
        [(["https://new.example.com"], 0), (["https://new.example.com", f"{_ISSUER}/"], 1)],
        ids=["replaced", "still-listed"],
    )
    async def test_a_known_issuer_is_kept_only_while_the_server_lists_it(
        self, listed: list[str], used: int
    ) -> None:
        fetcher = _Fetcher(
            {
                oauth.protected_resource_metadata_urls(_RESOURCE)[0]: _resource_metadata(*listed),
                **{
                    oauth.authorization_server_metadata_urls(issuer)[0]: _server_metadata(
                        issuer=issuer
                    )
                    for issuer in listed
                },
            }
        )
        _, server = await oauth.discover_authorization_server(
            fetcher, resource_url=_RESOURCE, policy=_policy(), issuer=_ISSUER
        )
        assert server.issuer == listed[used].rstrip("/")

    async def test_google_drive_discovers_its_cross_origin_issuer_and_scopes(self) -> None:
        """Drive's issuer has a trailing slash and advertises confidential clients."""
        resource_url = "https://drivemcp.googleapis.com/mcp/v1"
        scopes = ["https://www.googleapis.com/auth/drive.readonly"]
        fetcher = _Fetcher(
            {
                "https://drivemcp.googleapis.com/.well-known/oauth-protected-resource/mcp/v1": {
                    "resource": resource_url,
                    "authorization_servers": ["https://accounts.google.com/"],
                    "scopes_supported": scopes,
                },
                "https://accounts.google.com/.well-known/oauth-authorization-server": {
                    "issuer": "https://accounts.google.com",
                    "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                    "token_endpoint": "https://oauth2.googleapis.com/token",
                    "code_challenge_methods_supported": ["plain", "S256"],
                    "token_endpoint_auth_methods_supported": [
                        "client_secret_post",
                        "client_secret_basic",
                    ],
                },
            }
        )
        resource, server = await oauth.discover_authorization_server(
            fetcher, resource_url=resource_url, policy=_policy()
        )
        identity = oauth.choose_registration(
            server, preregistered_client_id="google-client", preregistered_client_secret="secret"
        )
        assert identity.auth_method == "client_secret_basic"
        assert oauth.default_scopes(resource, server) == tuple(scopes)

    async def test_slack_discovers_the_origin_resource_for_its_mcp_transport(self) -> None:
        """Slack publishes root metadata and uses its origin as the token audience."""
        resource_url = "https://mcp.slack.com/mcp"
        announced = "https://mcp.slack.com/.well-known/oauth-protected-resource"
        fetcher = _Fetcher(
            {
                announced: {
                    "resource": "https://mcp.slack.com",
                    "authorization_servers": ["https://mcp.slack.com"],
                    "scopes_supported": ["search:read.public"],
                },
                "https://mcp.slack.com/.well-known/oauth-authorization-server": {
                    "issuer": "https://mcp.slack.com",
                    "authorization_endpoint": "https://slack.com/oauth/v2_user/authorize",
                    "token_endpoint": "https://slack.com/api/oauth.v2.user.access",
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post"],
                },
            }
        )
        resource, server = await oauth.discover_authorization_server(
            fetcher,
            resource_url=resource_url,
            policy=_policy(),
        )
        assert resource is not None
        assert resource.resource == "https://mcp.slack.com"
        assert server.issuer == "https://mcp.slack.com"
        assert oauth.default_scopes(resource, server) == ("search:read.public",)
        assert fetcher.requested[:2] == [
            "https://mcp.slack.com/.well-known/oauth-protected-resource/mcp",
            announced,
        ]

    @pytest.mark.parametrize(
        ("resource", "endpoint"),
        [
            ("https://mcp.slack.com.example.com", "https://mcp.slack.com/mcp"),
            ("http://mcp.slack.com", "https://mcp.slack.com/mcp"),
            ("https://mcp.slack.com:8443", "https://mcp.slack.com/mcp"),
            ("https://mcp.slack.com#other", "https://mcp.slack.com/mcp"),
            ("https://mcp.slack.com", "https://mcp.slack.com/mcp?tenant=other"),
            ("https://mcp.example.com", "https://mcp.example.com/mcp"),
        ],
    )
    def test_slacks_resource_alias_does_not_accept_other_origins_or_resources(
        self, resource: str, endpoint: str
    ) -> None:
        """The compatibility rule cannot broaden generic resource identity checks."""
        with pytest.raises(oauth.OAuthError, match="describes"):
            oauth.parse_protected_resource_metadata(
                {"resource": resource, "authorization_servers": ["https://mcp.slack.com"]},
                expect=endpoint,
            )

    async def test_metadata_describing_another_resource_is_refused(self) -> None:
        """A document at this address about somebody else's server is a
        misconfiguration at best, and a redirect at worst."""
        url = "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
        fetcher = _Fetcher({url: _resource_metadata(_ISSUER, resource="https://other/mcp")})
        with pytest.raises(oauth.OAuthError):
            await oauth.discover_authorization_server(
                fetcher, resource_url=_RESOURCE, policy=_policy()
            )

    async def test_resource_metadata_naming_no_authorization_server_is_refused(self) -> None:
        """It has to say who authorizes it; an empty list is not a lead."""
        fetcher = _Fetcher(
            {
                "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": (
                    _resource_metadata()
                )
            }
        )
        with pytest.raises(oauth.OAuthError):
            await oauth.discover_authorization_server(
                fetcher, resource_url=_RESOURCE, policy=_policy()
            )

    async def test_no_discoverable_metadata_is_a_diagnosis_not_a_crash(self) -> None:
        """Every candidate fails, and the user is told that rather than shown a
        stack trace from the last one."""
        fetcher = _Fetcher({})
        with pytest.raises(oauth.OAuthError) as raised:
            await oauth.discover_authorization_server(
                fetcher, resource_url=_RESOURCE, policy=_policy()
            )
        assert raised.value.kind == "protocol_incompatible"

    async def test_a_server_without_s256_pkce_is_refused_before_the_browser(self) -> None:
        """Better at the connection than after a login the platform cannot finish."""
        fetcher = _Fetcher(
            {
                "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": (
                    _resource_metadata(_ISSUER)
                ),
                f"{_ISSUER}/.well-known/oauth-authorization-server": _server_metadata(
                    code_challenge_methods_supported=["plain"]
                ),
            }
        )
        with pytest.raises(oauth.OAuthError) as raised:
            await oauth.discover_authorization_server(
                fetcher, resource_url=_RESOURCE, policy=_policy()
            )
        assert "S256" in str(raised.value)

    async def test_an_issuer_with_a_path_keeps_it_in_the_metadata_url(self) -> None:
        """Dropping it fetches the tenant-less document, and the issuer check
        then refuses a document that was never about this tenant."""
        urls = oauth.authorization_server_metadata_urls("https://auth.example.com/tenant1")
        assert urls[0] == (
            "https://auth.example.com/.well-known/oauth-authorization-server/tenant1"
        )
        # Where OpenID Connect Discovery puts it, which many tenant issuers answer alone.
        assert urls[2] == "https://auth.example.com/tenant1/.well-known/openid-configuration"


class TestRegistration:
    """Which mechanism is chosen, in the order the design specifies."""

    def _metadata(self, **overrides: Any) -> oauth.AuthorizationServerMetadata:
        return oauth.parse_authorization_server_metadata(
            _server_metadata(**overrides), expected_issuer=_ISSUER
        )

    async def test_dynamic_registration_is_used_when_nothing_better_is_offered(self) -> None:
        """Public clients only: a server that wants a secret needs a person to
        supply one, not a registration we cannot complete."""
        metadata = self._metadata(registration_endpoint=f"{_ISSUER}/register")
        identity = oauth.choose_registration(metadata)
        assert identity.registration == "dcr"

    async def test_a_client_is_registered_with_a_secret_where_none_is_not_listed(self) -> None:
        """The issuer hands out the secret, so nobody has to supply one."""
        metadata = self._metadata(
            registration_endpoint=f"{_ISSUER}/register",
            token_endpoint_auth_methods_supported=["private_key_jwt", "client_secret_post"],
        )
        identity = oauth.choose_registration(metadata)
        assert (identity.registration, identity.auth_method) == ("dcr", "client_secret_post")

    async def test_a_server_that_takes_only_signed_clients_is_refused(self) -> None:
        """A client registered there could not authenticate, nor could one a person supplies."""
        metadata = self._metadata(
            registration_endpoint=f"{_ISSUER}/register",
            token_endpoint_auth_methods_supported=["private_key_jwt"],
        )
        with pytest.raises(oauth.OAuthError, match="does not support") as raised:
            oauth.choose_registration(metadata)
        assert raised.value.kind == "protocol_incompatible"

    @pytest.mark.parametrize(
        ("asked_for", "secret", "used"),
        [
            ("client_secret_post", "s", "client_secret_post"),
            ("none", "s", "client_secret_basic"),
            ("none", None, "none"),
        ],
    )
    def test_a_registration_that_names_no_method_keeps_to_what_was_asked(
        self, asked_for: str, secret: str | None, used: str
    ) -> None:
        payload = {"client_id": "c", "client_secret": secret}
        client = oauth.parse_registration_response(payload, asked_for=asked_for)
        assert client.auth_method == used

    @pytest.mark.parametrize("method", ["client_secret_basic"])
    def test_a_preregistered_confidential_client_needs_its_secret(self, method: str) -> None:
        """Refuse a browser flow that cannot exchange the returned code."""
        with pytest.raises(oauth.OAuthError, match="requires a client secret") as raised:
            oauth.choose_registration(
                self._metadata(token_endpoint_auth_methods_supported=[method]),
                preregistered_client_id="our-client",
            )
        assert raised.value.kind == "client_registration_required"

    @pytest.mark.parametrize("methods", [["none"]])
    def test_a_preregistered_secret_requires_a_supported_secret_method(
        self, methods: list[str]
    ) -> None:
        """A provided secret does not imply permission to use Basic or POST."""
        with pytest.raises(oauth.OAuthError, match="does not support") as raised:
            oauth.choose_registration(
                self._metadata(token_endpoint_auth_methods_supported=methods),
                preregistered_client_id="our-client",
                preregistered_client_secret="our-secret",
            )
        assert raised.value.kind == "client_registration_required"

    def test_a_preregistered_public_client_uses_none_when_advertised(self) -> None:
        """Metadata can support a client without a secret."""
        identity = oauth.choose_registration(self._metadata(), preregistered_client_id="public")
        assert identity.auth_method == "none"
        assert identity.client_secret is None

    def test_a_confidential_server_without_registration_requests_both_credentials(self) -> None:
        """Slack and Google expect an existing app's client id and secret."""
        with pytest.raises(oauth.OAuthError, match="client id and secret") as raised:
            oauth.choose_registration(
                self._metadata(token_endpoint_auth_methods_supported=["client_secret_post"])
            )
        assert raised.value.kind == "client_registration_required"

    def test_slack_uses_post_client_authentication(self) -> None:
        """Slack's metadata allows POST secrets, so a token request uses it."""
        metadata = oauth.parse_authorization_server_metadata(
            {
                "issuer": "https://mcp.slack.com",
                "authorization_endpoint": "https://slack.com/oauth/v2_user/authorize",
                "token_endpoint": "https://slack.com/api/oauth.v2.user.access",
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post"],
            },
            expected_issuer="https://mcp.slack.com",
        )
        client = oauth.choose_registration(
            metadata,
            preregistered_client_id="slack-client",
            preregistered_client_secret="slack-secret",
        )
        flow = oauth.OAuthFlow(
            state="state",
            pkce=oauth.PkcePair.generate(),
            client=client,
            metadata=metadata,
            resource="https://mcp.slack.com",
            redirect_uri="https://agent.example.com/callback",
        )
        request = oauth.TokenRequest(
            url=metadata.token_endpoint, data={"client_id": client.client_id}, client=client
        )
        assert client.auth_method == "client_secret_post"
        assert parse_qs(urlsplit(flow.authorization_url()).query)["resource"] == [
            "https://mcp.slack.com"
        ]
        assert request.form() == {"client_id": "slack-client", "client_secret": "slack-secret"}
        assert "authorization" not in request.headers()

    def test_a_registration_response_without_a_client_id_is_refused(self) -> None:
        """There is nothing to authorize as, so the flow cannot start."""
        with pytest.raises(oauth.OAuthError):
            oauth.parse_registration_response({"client_secret": "s"}, asked_for="none")


class TestTokenResponses:
    """What an answer means when a field the flow would like is absent."""

    def test_the_scope_the_issuer_returned_replaces_the_one_we_asked_for(self) -> None:
        """An issuer may narrow a request, and the narrower set is what the
        token can actually do."""
        tokens = oauth.parse_token_response(
            {"access_token": "a", "scope": "read write", "expires_in": 60}
        )
        assert tokens.scopes == ("read", "write")

    def test_a_rotating_issuer_that_sent_a_new_token_records_that_it_rotates(self) -> None:
        """Receiving one is the evidence; the flag has to follow it, or the next
        refresh keeps a token that is already dead."""
        response = oauth.TokenSet(access_token="new", refresh_token="newer")
        assert oauth.apply_refresh("old", response, rotates=False) == ("newer", True)

    def test_an_issuer_that_never_rotates_survives_a_refresh_that_omits_the_token(self) -> None:
        """The sequence the flag exists to get right, for the issuer that does not rotate."""
        for sent in ("same", None):
            response = oauth.TokenSet(access_token="a2", refresh_token=sent)
            assert oauth.apply_refresh("same", response, rotates=False) == ("same", False)


class TestScopesAndRevocation:
    """What is asked for, and what is given back."""

    def test_an_explicit_request_wins(self) -> None:
        """The owner's choice is not a default to be improved on."""
        server = oauth.parse_authorization_server_metadata(
            _server_metadata(scopes_supported=["a", "b"]), expected_issuer=_ISSUER
        )
        resource = oauth.parse_protected_resource_metadata(
            {**_resource_metadata(_ISSUER), "scopes_supported": ["c"]}, expect=_RESOURCE
        )
        assert oauth.default_scopes(resource, server, requested=["d"]) == ("d",)

    def test_asking_for_nothing_is_a_valid_outcome(self) -> None:
        """Several servers read an absent scope as their own default, and
        inventing one would over-ask."""
        server = oauth.parse_authorization_server_metadata(
            _server_metadata(), expected_issuer=_ISSUER
        )
        assert oauth.default_scopes(None, server) == ()

    @pytest.mark.parametrize(
        ("issuer", "expects_offline"),
        [
            ("https://accounts.google.com/", True),
            ("https://accounts.google.com.example.com", False),
        ],
    )
    def test_google_authorization_requests_a_refresh_token(
        self, issuer: str, expects_offline: bool
    ) -> None:
        """Google requires offline access and renewed consent for persistent grants."""
        flow = oauth.OAuthFlow(
            state="state",
            pkce=oauth.PkcePair.generate(),
            client=oauth.ClientIdentity(client_id="client", registration="preregistered"),
            metadata=oauth.AuthorizationServerMetadata(
                issuer=issuer,
                authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
                token_endpoint="https://oauth2.googleapis.com/token",
            ),
            resource="https://drivemcp.googleapis.com/mcp/v1",
            redirect_uri="https://agent.example.com/callback",
        )
        params = parse_qs(urlsplit(flow.authorization_url()).query)
        assert params["code_challenge_method"] == ["S256"]
        assert params["resource"] == [flow.resource]
        if expects_offline:
            assert params["access_type"] == ["offline"]
            assert params["prompt"] == ["consent"]
        else:
            assert "access_type" not in params
            assert "prompt" not in params


@pytest.mark.parametrize(
    "expires_in", [1e300, float("inf"), float("nan"), 10**400, "inf", "soon", [3600], None, 0]
)
def test_a_lifetime_that_names_no_date_keeps_the_tokens(expires_in: Any) -> None:
    """The issuer may already have replaced the refresh token this answer carries."""
    tokens = oauth.parse_token_response(
        {"access_token": "a", "refresh_token": "r", "expires_in": expires_in}
    )
    assert (tokens.access_token, tokens.refresh_token, tokens.expires_at) == ("a", "r", None)


def test_a_lifetime_sent_as_text_is_read() -> None:
    before = datetime.now(UTC)
    expires_at = oauth.parse_token_response({"access_token": "a", "expires_in": "3600"}).expires_at
    assert expires_at is not None
    assert timedelta(0) <= expires_at - before - timedelta(hours=1) < timedelta(minutes=1)


async def test_an_issuer_that_is_no_url_is_refused_in_words() -> None:
    """A server's resource document names the issuer, so it can be anything."""
    fetcher = _Fetcher(
        {
            "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {
                "resource": "https://mcp.example.com/mcp",
                "authorization_servers": ["https://[x"],
            }
        }
    )
    with pytest.raises(oauth.OAuthError, match="not a valid URL"):
        await oauth.discover_authorization_server(
            fetcher, resource_url="https://mcp.example.com/mcp", policy=_policy()
        )
