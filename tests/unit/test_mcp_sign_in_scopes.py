"""What a sign-in asks an issuer for, and what follows when the issuer refuses it."""

from __future__ import annotations

import itertools
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from tests.support.observers import open_streams
from tests.unit.test_mcp_connections_api import _OWNER, _client
from tests.unit.test_mcp_sign_in_again import (
    _URL,
    Issuer,
    _connection,
    issuer as issuer,
    store as store,
)

from cloud_agent.api._stream_slots import MCP_SIGN_IN_SLOTS
from cloud_agent.mcp import oauth, transports

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from tests.unit.test_mcp_connections_api import FakeStore


class ScopedIssuer(Issuer):
    """As the Python SDK's server: a client may ask only for the scopes it registered."""

    def __init__(self) -> None:
        super().__init__()
        #: What the server's metadata names, and what the issuer's does.
        self.resource_scopes: list[str] = ["user"]
        self.issuer_scopes: list[str] | None = None
        #: The scopes a client may be registered for; ``None`` for any.
        self.valid_scopes: set[str] | None = None
        self.default_scopes = ""
        self.allowed: dict[str, set[str]] = {}
        #: Every scope parameter that reached the authorization page.
        self.asked: list[str | None] = []
        self.prompts: list[str | None] = []
        #: What its owner ticks on the consent page; ``None`` for everything asked for.
        self.consents_to: list[str] | None = None
        self.refuses_prompt = False
        self.metadata_extra: dict[str, Any] = {}
        self.registrations_asked = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/.well-known/oauth-protected-resource"):
            document = {"resource": _URL, "authorization_servers": [self.url]}
            return httpx.Response(200, json={**document, "scopes_supported": self.resource_scopes})
        if request.url.path != "/register":
            return super().__call__(request)
        self.registrations_asked += 1
        named = json.loads(request.content).get("scope")
        if (
            named is not None
            and self.valid_scopes is not None
            and not set(named.split()) <= self.valid_scopes
        ):
            return httpx.Response(400, json={"error": "invalid_client_metadata"})
        answer = super().__call__(request)
        if answer.status_code == 201:
            allowed = self.default_scopes if named is None else named
            self.allowed[answer.json()["client_id"]] = set(allowed.split())
        return answer

    def _metadata(self) -> dict[str, Any]:
        found = {**super()._metadata(), **self.metadata_extra}
        if self.issuer_scopes is not None:
            found["scopes_supported"] = self.issuer_scopes
        return found

    def _token(self, form: dict[str, list[str]]) -> httpx.Response:
        answer = super()._token(form)
        if answer.status_code == 200 and self.consents_to is not None:
            body = {**answer.json(), "scope": " ".join(self.consents_to)}
            return httpx.Response(200, json=body)
        return answer

    def authorize(self, url: str) -> dict[str, str]:
        """The query the browser comes back with from the authorization page."""
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        self.asked.append(query.get("scope"))
        self.prompts.append(query.get("prompt"))
        back = {"state": query["state"]}
        if self.refuses_prompt and "prompt" in query:
            return {**back, "error": "invalid_request"}
        if not set(query.get("scope", "").split()) <= self.allowed[query["client_id"]]:
            return {**back, "error": "invalid_scope"}
        return {**back, "code": "consented-code"}


@pytest.fixture()
def scoped(monkeypatch: pytest.MonkeyPatch, issuer: Issuer) -> ScopedIssuer:
    built = ScopedIssuer()
    monkeypatch.setattr(
        transports,
        "pinned_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(built), timeout=timeout),
    )
    return built


def _sign_in(client: TestClient, scoped: ScopedIssuer, connection_id: int) -> dict[str, str]:
    """Press Sign in and follow the browser until it is back at the app."""
    started = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
    assert started.status_code == 200, started.text
    url = started.json()["authorization_url"]
    for _ in range(5):
        back = scoped.authorize(url)
        answer = client.get(
            f"/v1/agent/mcp/oauth/callback/{connection_id}", params=back, follow_redirects=False
        )
        url = answer.headers["location"]
        if urlsplit(url).path == "/settings/plugins":
            return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
    raise AssertionError("the browser goes round in circles")


def _fixed_client(store: FakeStore, scoped: ScopedIssuer, allowed: set[str], **row: Any) -> int:
    """A connection with a client its owner registered at the issuer by hand."""
    scoped.known.add("the-owners")
    scoped.allowed["the-owners"] = allowed
    return _connection(
        store, auth_config={"client_id": "the-owners"}, registration="preregistered", **row
    )


def test_a_client_is_registered_for_the_scopes_it_asks_for(scoped, store) -> None:
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user"]
    assert store.connections[connection_id]["scopes"] == ["user"]


def test_a_client_with_no_scope_to_ask_for_names_none(scoped, store) -> None:
    """An empty list would register one that may ask for nothing."""
    scoped.resource_scopes, scoped.default_scopes = [], "basic"
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == [None]
    assert scoped.allowed["automatic-1"] == {"basic"}


@pytest.mark.parametrize("server_names_them", [False, True])
def test_an_issuer_that_registers_none_of_the_scopes_chooses_them(
    scoped, store, server_names_them
) -> None:
    """But a server that names the scopes it needs would refuse the token that comes of it."""
    scoped.valid_scopes, scoped.default_scopes = {"basic"}, "basic"
    if not server_names_them:
        scoped.resource_scopes, scoped.issuer_scopes = [], ["user"]
    connection_id = _connection(store)
    with _client(store) as client:
        result = _sign_in(client, scoped, connection_id)
    if server_names_them:
        assert (result["mcp_authorized"], result["mcp_message"]) == ("0", "invalid_scope")
    assert scoped.asked == (["user"] if server_names_them else ["user", None])


@pytest.mark.parametrize(
    ("status", "tries"),
    [
        (400, 2),
        (401, 1),
        (429, 1),
    ],
)
def test_only_a_registration_called_invalid_is_sent_again(scoped, store, status, tries) -> None:
    scoped.registration_answer = httpx.Response(status)
    connection_id = _connection(store)
    with _client(store) as client:
        answer = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
    assert answer.status_code == 400
    assert scoped.registrations_asked == tries


@pytest.mark.parametrize("consents_to", [["user"], None], ids=["granted-less", "granted-all"])
def test_signing_in_again_asks_for_a_scope_the_server_added(scoped, store, consents_to) -> None:
    connection_id = _connection(store)
    scoped.consents_to = consents_to
    with _client(store) as client:
        _sign_in(client, scoped, connection_id)
        scoped.resource_scopes = ["user", "write"]
        for _ in range(2):  # Its owner may leave the scope out each time, and still be signed in.
            assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user", "user write", "user write"]
    assert store.connections[connection_id]["scopes"] == (consents_to or ["user", "write"])


def test_a_client_that_is_kept_is_asked_for_what_it_was_granted(scoped, store) -> None:
    """The issuer registers no other one now, and this one was not registered for more."""
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, scoped, connection_id)
        scoped.resource_scopes = ["user", "write"]
        scoped.registration_answer = httpx.Response(429)
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user", "user"]


def test_a_client_that_is_kept_still_asks_for_a_refresh_token(scoped, store) -> None:
    """Many issuers leave ``offline_access`` out of the scopes they say they granted."""
    scoped.issuer_scopes, scoped.consents_to = ["user", "offline_access"], ["user"]
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, scoped, connection_id)
        scoped.registration_answer = httpx.Response(429)
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user offline_access"] * 2


def test_what_was_granted_before_is_asked_for_with_offline_access(scoped, store) -> None:
    scoped.resource_scopes, scoped.consents_to = ["user", "write"], ["user"]
    scoped.issuer_scopes = ["user", "write", "offline_access"]
    allowed = {"user", "offline_access"}
    connection_id = _fixed_client(store, scoped, allowed, scopes=["user"])
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user write offline_access", "user write", "user offline_access"]
    assert scoped.prompts == ["consent", None, "consent"]


def test_a_client_registered_by_hand_for_less_still_signs_in(scoped, store) -> None:
    scoped.resource_scopes = ["user", "write"]
    connection_id = _fixed_client(store, scoped, {"user"}, scopes=["user"])
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user write", "user"]
    assert store.connections[connection_id]["scopes"] == ["user"]


def test_offline_access_is_asked_for_with_consent_where_the_issuer_lists_it(scoped, store) -> None:
    """Such an issuer gives no refresh token without it (SEP-2207)."""
    scoped.issuer_scopes = ["user", "offline_access"]
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert (scoped.asked, scoped.prompts) == (["user offline_access"], ["consent"])


@pytest.mark.parametrize("why", ["scope", "prompt"])
def test_an_issuer_that_refuses_offline_access_is_asked_without(scoped, store, why) -> None:
    scoped.issuer_scopes = ["user", "write", "offline_access"]
    scoped.resource_scopes = ["user", "write"]
    allowed = {"user", "write"} | ({"offline_access"} if why == "prompt" else set())
    scoped.refuses_prompt = why == "prompt"
    connection_id = _fixed_client(store, scoped, allowed, scopes=["user"])
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked == ["user write offline_access", "user write"]
    assert scoped.prompts == ["consent", None]


def test_asking_again_keeps_to_the_prompts_the_issuer_takes(scoped, store) -> None:
    scoped.resource_scopes = ["user", "write"]
    scoped.issuer_scopes = ["user", "write", "offline_access"]
    scoped.metadata_extra = {"prompt_values_supported": ["login"]}
    allowed = {"user", "offline_access"}
    connection_id = _fixed_client(store, scoped, allowed, scopes=["user"])
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
    assert scoped.asked[-1] == "user offline_access"
    assert scoped.prompts == [None, None, None]


@pytest.mark.parametrize("error", ["invalid_request", "invalid_scope"])
def test_a_refusal_that_asking_for_less_does_not_mend_is_shown(scoped, store, error) -> None:
    connection_id = _connection(store)
    scoped.authorize = lambda url: {  # type: ignore[method-assign]
        "error": error,
        "state": parse_qs(urlsplit(url).query)["state"][0],
    }
    with _client(store) as client:
        result = _sign_in(client, scoped, connection_id)
    assert (result["mcp_authorized"], result["mcp_message"]) == ("0", error)


@pytest.mark.parametrize("why", ["another-issuer", "bad-address", "unreachable", "busy"])
def test_the_refusal_is_shown_where_the_browser_cannot_be_sent_back(scoped, store, why) -> None:
    scoped.issuer_scopes = ["user", "offline_access"]
    connection_id = _fixed_client(store, scoped, {"user"})
    slots = []
    refuse = scoped.authorize

    def authorize(url: str) -> dict[str, str]:
        if why == "another-issuer":
            scoped.url = "https://elsewhere.example.com"
        elif why == "bad-address":
            scoped.metadata_extra = {"authorization_endpoint": "http://auth.example.com/x"}
        elif why == "unreachable":
            scoped.metadata_extra = {"token_endpoint": ""}
        else:
            slots.extend(MCP_SIGN_IN_SLOTS.acquire(_OWNER) for _ in range(2))
        return refuse(url)

    scoped.authorize = authorize  # type: ignore[method-assign]
    with _client(store) as client:
        result = _sign_in(client, scoped, connection_id)
    for slot in slots:
        slot.release()
    assert (result["mcp_authorized"], result["mcp_message"]) == ("0", "invalid_scope")
    assert open_streams(MCP_SIGN_IN_SLOTS, _OWNER) == 0


def _steps(named: list[str], granted: list[str], **options: Any) -> list[str]:
    """Everything asked for in turn by an issuer that refuses it all."""
    asked, steps = tuple(named), []
    while asked is not None:
        steps.append(" ".join(asked))
        asked = oauth.fewer_scopes(
            asked, error="invalid_scope", named=named, granted=granted, **options
        )
        assert len(steps) < 10
    return steps


@pytest.mark.parametrize(
    ("named", "granted", "expected"),
    [
        (["a"], [], ["a", ""]),
        (["a", "offline_access"], [], ["a offline_access", "a", ""]),
        (["a", "offline_access"], ["a"], ["a offline_access", "a", ""]),
        (["a", "b"], ["a", "offline_access"], ["a b", "a offline_access", "a", ""]),
        (
            ["a", "b", "offline_access"],
            ["a"],
            ["a b offline_access", "a b", "a offline_access", "a", ""],
        ),
    ],
)
def test_asking_for_less_comes_to_an_end(named, granted, expected) -> None:
    assert _steps(named, granted, may_name_none=True) == expected
    assert _steps(named, granted, may_name_none=False) == expected[:-1]


def test_every_sequence_of_refusals_ends() -> None:
    """Whichever error the issuer gives each time, and whatever was granted before."""
    every = ("a", "b", oauth.OFFLINE_ACCESS)
    sets = [held for size in range(4) for held in itertools.combinations(every, size)]

    def follow(asked: tuple[str, ...] | None, seen: list[frozenset[str]], **known: Any) -> None:
        if asked is None:
            return
        assert frozenset(asked) not in seen, (asked, seen, known)
        for error in ("invalid_scope", "invalid_request"):
            again = oauth.fewer_scopes(asked, error=error, **known)
            follow(again, [*seen, frozenset(asked)], **known)

    for named, granted, none in itertools.product(sets, sets, (True, False)):
        for first in sets:
            follow(first, [], named=named, granted=granted, may_name_none=none)


def test_a_refused_prompt_does_not_go_back_to_what_was_refused_before() -> None:
    known = {"named": ("b",), "granted": ("b", "offline_access")}
    asked = ("b", "offline_access")
    for none, expected in ((True, ()), (False, None)):
        again = oauth.fewer_scopes(asked, error="invalid_request", may_name_none=none, **known)
        assert again == expected


@pytest.mark.parametrize("issuer_lists_its_own", [True, False])
def test_a_scope_the_issuer_does_not_allow_leaves_the_others(
    scoped, store, issuer_lists_its_own
) -> None:
    """The server begins to name it, and its owner could sign in before."""
    scoped.valid_scopes = {"user"}
    scoped.issuer_scopes = ["user"] if issuer_lists_its_own else None
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
        scoped.resource_scopes = ["user", "new"]
        assert _sign_in(client, scoped, connection_id)["mcp_authorized"] == "1"
        assert scoped.asked == ["user", "user"]
        # And for an owner who never signed in, where the issuer says what it allows.
        if issuer_lists_its_own:
            assert _sign_in(client, scoped, _connection(store))["mcp_authorized"] == "1"


def test_a_refusal_with_a_state_nobody_started_is_shown(scoped, store) -> None:
    connection_id = _connection(store)
    with _client(store) as client:
        client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
        answer = client.get(
            f"/v1/agent/mcp/oauth/callback/{connection_id}",
            params={"state": "guessed", "error": "invalid_scope"},
            follow_redirects=False,
        )
    assert "mcp_message=invalid_scope" in answer.headers["location"]
    assert store.oauth_flow is not None


@pytest.mark.parametrize(
    ("endpoint", "values", "expected"),
    [
        ("https://auth.example.com/authorize", [], "consent"),
        ("https://auth.example.com/authorize", ["login", "consent"], "consent"),
        ("https://auth.example.com/authorize", ["login"], None),
        ("https://auth.example.com/authorize?prompt=login", [], "login"),
    ],
)
def test_the_prompt_is_left_out_where_the_issuer_rules_it_out(endpoint, values, expected) -> None:
    metadata = oauth.parse_authorization_server_metadata(
        {
            "issuer": "https://auth.example.com",
            "authorization_endpoint": endpoint,
            "token_endpoint": "https://auth.example.com/token",
            "prompt_values_supported": values,
        },
        expected_issuer="https://auth.example.com",
    )
    flow = oauth.OAuthFlow(
        state="state",
        pkce=oauth.PkcePair.generate(),
        client=oauth.ClientIdentity(client_id="client", registration="dcr"),
        metadata=metadata,
        resource=_URL,
        redirect_uri="https://agents.example.com/callback",
        scopes=("user", "offline_access"),
    )
    query = parse_qs(urlsplit(flow.authorization_url()).query)
    assert query.get("prompt", [None]) == [expected]
