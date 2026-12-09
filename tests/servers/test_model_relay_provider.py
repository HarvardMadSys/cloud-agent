"""What the model relay sends a provider and hands back: the key, the models, a 401, the headers."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from tests.servers.test_model_relay import (
    _KEY,
    _OWNER_KEY,
    _SECRET,
    _app,
    _Caller,
    _owner_keys,  # noqa: F401  (the fixture: an owner's key and the sign-in secret)
    _OwnerStore,
    _placeholder,
    _Provider,
    _secrets,  # noqa: F401  (the fixture: the relay's secrets for every test here)
    _send,
    _Store,
    _upstream,
    _verified,
)
from tests.support.model_connections import CHAT_COMPLETIONS_ONLY

from cloud_agent.api import _model_relay_key
from cloud_agent.api._model_relay_key import key_refused
from cloud_agent.application.model_connection_stream import CheckStop

pytestmark = pytest.mark.asyncio

_COUNT = "/v1/messages/count_tokens"


# -- the key goes as the path's API takes it ------------------------------------


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/v1/chat/completions", {}),
        ("/v1/responses", {}),
        ("/v1/messages", {"beta": "true"}),
        (_COUNT, {"beta": "true"}),
    ],
)
@pytest.mark.parametrize("carried", ["authorization", "x-api-key"])
async def test_the_key_goes_as_the_paths_api_takes_it_whatever_the_client_used(
    path, params, carried
) -> None:
    """As the connection's check sent it: ``x-api-key`` to Anthropic, a bearer token elsewhere.

    A client cannot have the key sent another way, which the provider might
    refuse with a 401 that would read as the key's.
    """
    store, provider = _Store(), _Provider()
    placeholder = _placeholder()
    credential = f"Bearer {placeholder}" if carried == "authorization" else placeholder
    response = await _send(
        store,
        provider,
        path=path,
        bearer=None,
        headers={carried: credential, "anthropic-version": "2023-06-01"},
        params=params,
    )
    assert response.status_code == 200
    [sent] = provider.requests
    if path.startswith("/v1/messages"):
        assert sent.headers["x-api-key"] == _KEY
        assert "authorization" not in sent.headers
    else:
        assert sent.headers["authorization"] == f"Bearer {_KEY}"
        assert "x-api-key" not in sent.headers


_BEARER = ("authorization", f"Bearer {_KEY}")
_API_KEY = ("x-api-key", _KEY)


@pytest.mark.parametrize(
    ("base_url", "path", "carried", "sent"),
    [
        # Where both APIs list at one path, the key goes as the client carried
        # its placeholder: Claude Code lists with x-api-key, an OpenAI client
        # with a bearer token, and a provider may take only its own API's.
        ("https://provider.example/v1", "/v1/models", "x-api-key", _API_KEY),
        ("https://provider.example/v1", "/v1/models", "authorization", _BEARER),
        ("https://provider.example/api/v1", "/api/v1/models", "x-api-key", _API_KEY),
        # Anywhere else, as the path's API takes it, however it was carried.
        ("https://provider.example/anthropic", "/anthropic/models", "x-api-key", _BEARER),
        ("https://provider.example/anthropic", "/anthropic/models", "authorization", _BEARER),
        ("https://provider.example/anthropic", "/anthropic/v1/models", "x-api-key", _API_KEY),
        ("https://provider.example/anthropic", "/anthropic/v1/models", "authorization", _API_KEY),
    ],
)
async def test_a_listing_carries_the_key_as_its_api_takes_it(base_url, path, carried, sent) -> None:
    header, value = sent
    store, provider = _Store(), _Provider()
    assert store.connection is not None
    store.connection["base_url"] = base_url
    placeholder = _placeholder()
    credential = f"Bearer {placeholder}" if carried == "authorization" else placeholder
    response = await _send(store, provider, "GET", path, bearer=None, headers={carried: credential})
    assert response.status_code == 200
    [sent] = provider.requests
    assert sent.headers[header] == value
    assert {"authorization", "x-api-key"} & set(sent.headers) == {header}


@pytest.mark.usefixtures("_owner_keys")
async def test_an_owners_key_goes_as_the_paths_api_takes_it_too() -> None:
    store, provider = _OwnerStore(), _Provider()
    response = await _send(
        store,
        provider,
        path="/v1/messages",
        headers={"anthropic-version": "2023-06-01"},
        json={"model": "model-1", "max_tokens": 8, "messages": []},
    )
    assert response.status_code == 200
    [sent] = provider.requests
    assert sent.headers["x-api-key"] == _OWNER_KEY and "authorization" not in sent.headers
    assert sent.headers["x-application-secret"] == _SECRET


# -- a count of tokens names a model the connection serves ---------------------------


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"model": "model-9", "messages": []}, 403),
        ({"model": "model-1", "fallbacks": ["model-9"], "messages": []}, 403),
        ({"model": "model-1", "models": ["model-9"], "messages": []}, 403),
        ({"model": "model-1", "Model": "model-9", "messages": []}, 403),
        ({"messages": []}, 400),
        ('{"model": "model-1", "model": "model-9", "messages": []}', 400),
        ("not json", 400),
    ],
)
async def test_a_token_count_is_checked_for_its_model_as_an_inference_call_is(body, status) -> None:
    store, provider = _Store(), _Provider()
    content = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    response = await _send(
        store,
        provider,
        path=_COUNT,
        content=content,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == status
    assert response.json()["type"] == "error"
    assert provider.requests == []


async def test_a_token_count_for_a_served_model_goes_on_and_is_never_recorded() -> None:
    store, provider = _Store(), _Provider(body={"input_tokens": 12})
    response = await _send(store, provider, path=_COUNT, params={"beta": "true"})
    assert response.status_code == 200 and response.json() == {"input_tokens": 12}
    assert len(provider.requests) == 1
    assert store.charges == []


async def test_a_token_count_the_provider_had_is_not_recorded_when_it_fails_after() -> None:
    """Unlike an inference call, which is recorded by estimate."""
    store = _Store()

    async def handle(request: httpx.Request) -> httpx.Response:
        await request.aread()
        raise RuntimeError("lost after sending")

    async with _upstream(handle) as upstream:
        with pytest.raises(RuntimeError, match="lost after sending"):
            await _send(store, _Provider(), path=_COUNT, upstream=upstream)
    assert store.charges == []


async def test_a_token_count_whose_caller_left_is_not_recorded() -> None:
    store, reached = _Store(), asyncio.Event()

    async def silent(request: httpx.Request) -> httpx.Response:
        reached.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async with _upstream(silent) as upstream:
        caller = _Caller(_app(store, upstream), path=_COUNT)
        await asyncio.wait_for(reached.wait(), 5)
        caller.left.set()
        assert await caller.ended() is None
    assert store.charges == []


# -- only a model an agent can use is served --------------------------------------


def _unverified() -> dict[str, Any]:
    return {}


def _verified_on_an_earlier_revision() -> dict[str, Any]:
    return _verified("model-1", revision=0)


def _verified_with_nothing_an_agent_speaks() -> dict[str, Any]:
    protocols = {
        protocol: {**result, "status": "unsupported"}
        for protocol, result in CHAT_COMPLETIONS_ONLY["protocols"].items()
    }
    return {"model-1": {"protocols": protocols, "revision": 1}}


_UNUSABLE = [_unverified, _verified_on_an_earlier_revision, _verified_with_nothing_an_agent_speaks]


@pytest.mark.parametrize("checks", _UNUSABLE)
@pytest.mark.parametrize("path", ["/v1/chat/completions", "/v1/responses", "/v1/messages", _COUNT])
async def test_a_listed_model_no_agent_can_use_is_refused(checks, path) -> None:
    store, provider = _Store(), _Provider()
    assert store.connection is not None
    store.connection["model_checks"] = {**_verified("model-2"), **checks()}
    response = await _send(store, provider, path=path)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "model_not_allowed"
    assert provider.requests == [] and store.charges == []
    # The connection's other model, which an agent can use, is still served.
    served = await _send(store, provider, path=path, json={"model": "model-2", "messages": []})
    assert served.status_code == 200


async def test_a_model_verified_on_one_api_is_served() -> None:
    """An agent can use it: on Chat Completions directly, or through the helper."""
    store, provider = _Store(), _Provider()
    assert store.connection is not None
    store.connection["model_checks"] = {"model-1": {**CHAT_COMPLETIONS_ONLY, "revision": 1}}
    assert (await _send(store, provider)).status_code == 200


@pytest.mark.parametrize("checks", _UNUSABLE)
@pytest.mark.usefixtures("_owner_keys")
async def test_a_model_on_an_owners_connection_no_agent_can_use_is_refused(checks) -> None:
    store, provider = _OwnerStore(), _Provider()
    assert store.connection is not None
    store.connection["model_checks"] = checks()
    response = await _send(store, provider)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "model_not_allowed"
    assert provider.requests == []


# -- a 401 marks the key only when it is the key ---------------------------------------


class _Refusing:
    """A provider that refuses every relayed request with 401, and answers its listing as told.

    ``listing`` is the status each way of asking for the listing gets, in
    order; ``None`` is a provider that cannot be reached for it.
    """

    def __init__(self, *listing: int | None) -> None:
        self.requests: list[httpx.Request] = []
        self._listing = list(listing)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            return _streamed(401, {"error": {"message": f"not with {_KEY}"}})
        status = self._listing.pop(0)
        if status is None:
            raise httpx.ConnectError("no route", request=request)
        return _streamed(status, {"data": [{"id": "model-1"}]})


def _streamed(status: int, body: dict[str, Any]) -> httpx.Response:
    """An answer as from the network, which the relay streams back unread."""
    return httpx.Response(
        status,
        headers={"content-type": "application/json"},
        stream=httpx.ByteStream(json.dumps(body).encode()),
    )


async def _refused(store: _Store, provider: _Refusing, **kwargs: Any) -> httpx.Response:
    async with _upstream(provider.handle) as upstream:
        return await _send(store, _Provider(), upstream=upstream, **kwargs)


@pytest.mark.parametrize("listing", [(200,), (401, 200), (404, 200)])
async def test_a_401_the_key_does_not_explain_marks_nothing(listing) -> None:
    """The request was refused, not the key: a model, a beta, anything the sandbox sent."""
    store, provider = _Store(), _Refusing(*listing)
    response = await _refused(store, provider)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_refused_request"
    assert _KEY not in response.text
    assert store.key_refused == [] and store.charges == []


@pytest.mark.parametrize("listing", [(401, 401), (401, 404), (404, 401)])
async def test_a_key_the_provider_refuses_on_its_own_listing_is_marked(listing) -> None:
    store, provider = _Store(), _Refusing(*listing)
    response = await _refused(store, provider)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_refused_credential"
    assert store.key_refused == [True] and store.charges == []


@pytest.mark.parametrize("listing", [(None,), (401, None), (500, 503), (403, 403)])
async def test_a_listing_that_cannot_tell_marks_nothing(listing) -> None:
    store, provider = _Store(), _Refusing(*listing)
    response = await _refused(store, provider)
    assert response.json()["error"]["code"] == "provider_refused_request"
    assert store.key_refused == []


async def test_the_key_is_checked_with_nothing_the_sandbox_sent() -> None:
    store, provider = _Store(), _Refusing(401, 401)
    await _refused(
        store,
        provider,
        path="/v1/messages",
        params={"beta": "true"},
        headers={
            "anthropic-version": "2099-01-01",
            "anthropic-beta": "a-beta-that-changes-authentication",
            "user-agent": "agent-cli/1.2",
        },
        json={"model": "model-1", "max_tokens": 8, "messages": []},
    )
    relayed, *listings = provider.requests
    assert relayed.headers["anthropic-beta"] == "a-beta-that-changes-authentication"
    assert [(str(listing.url), listing.method) for listing in listings] == [
        ("https://provider.example/v1/models", "GET"),
        ("https://provider.example/v1/models", "GET"),
    ]
    first, second = listings
    assert first.headers["authorization"] == f"Bearer {_KEY}"
    assert second.headers["x-api-key"] == _KEY
    assert second.headers["anthropic-version"] == "2023-06-01"
    for listing in listings:
        assert listing.content == b""
        assert "anthropic-beta" not in listing.headers
        assert "agent-cli" not in listing.headers.get("user-agent", "")


async def test_the_key_check_dials_through_the_endpoint_guard() -> None:
    guarded: list[str] = []

    async def guard(base_url: str) -> None:
        guarded.append(base_url)
        if len(guarded) > 1:
            raise CheckStop("blocked_address")

    store, provider = _Store(), _Refusing()
    response = await _refused(store, provider, guard=guard)
    # The relayed request passed the guard; the key's check was stopped by it.
    assert guarded == ["https://provider.example/v1", "https://provider.example/v1"]
    assert [request.method for request in provider.requests] == ["POST"]
    assert response.json()["error"]["code"] == "provider_refused_request"
    assert store.key_refused == []


@pytest.mark.usefixtures("_owner_keys")
async def test_the_key_check_carries_the_sign_in_providers_secret_as_every_request_does() -> None:
    store, provider = _Store(), _Refusing(401, 401)
    await _refused(store, provider)
    relayed, *listings = provider.requests
    assert [listing.method for listing in listings] == ["GET", "GET"]
    for request in (relayed, *listings):
        assert request.headers.get_list("x-application-secret") == [_SECRET]


@pytest.mark.usefixtures("_owner_keys")
async def test_an_owners_401_is_still_theirs_to_read_and_checks_nothing() -> None:
    store, provider = _OwnerStore(), _Refusing()
    response = await _refused(store, provider)
    assert response.status_code == 401
    assert [request.method for request in provider.requests] == ["POST"]


async def test_a_burst_of_401s_asks_the_provider_about_the_key_once() -> None:
    """While one check is asked, every other 401 waits for its answer; then the answer stands."""
    store, provider, burst = _Store(), _Refusing(401, 401), 4
    refused_all = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            # The check is still being asked when the burst's last request is refused.
            await refused_all.wait()
        answer = await provider.handle(request)
        if [sent.method for sent in provider.requests].count("POST") == burst:
            refused_all.set()
        return answer

    async with _upstream(handle) as upstream:
        transport = httpx.ASGITransport(app=_app(store, upstream))
        async with httpx.AsyncClient(transport=transport, base_url="http://relay") as relay:

            async def send() -> httpx.Response:
                return await relay.post(
                    "/v1/chat/completions",
                    headers={"authorization": f"Bearer {_placeholder()}"},
                    json={"model": "model-1", "messages": []},
                )

            async with asyncio.timeout(10):
                answers = await asyncio.gather(*(send() for _ in range(burst)))
                answers.append(await send())

    methods = [request.method for request in provider.requests]
    # One check, asked both ways a connection check asks; the request after it asks none.
    assert methods.count("GET") == 2
    assert methods.count("POST") == burst + 1
    for answer in answers:
        assert answer.json()["error"]["code"] == "provider_refused_credential"


async def test_a_checks_answer_is_kept_for_its_key_and_only_a_while() -> None:
    now = [0.0]
    checks = _model_relay_key.KeyChecks(ttl_s=60, clock=lambda: now[0])
    asked: list[str] = []

    def check(answer: bool | None) -> Any:
        async def ask() -> bool | None:
            asked.append("asked")
            return answer

        return ask

    key = _model_relay_key.check_key("conn_1", "https://provider.example/v1", _KEY)
    assert await checks.refused(key, check(True)) is True
    now[0] = 59.0
    assert await checks.refused(key, check(False)) is True
    assert len(asked) == 1
    # A key saved since, or a Base URL, is asked about at once.
    for other in (
        _model_relay_key.check_key("conn_1", "https://provider.example/v1", "another-key"),
        _model_relay_key.check_key("conn_1", "https://elsewhere.example/v1", _KEY),
        _model_relay_key.check_key("conn_2", "https://provider.example/v1", _KEY),
    ):
        assert await checks.refused(other, check(False)) is False
    assert len(asked) == 4
    now[0] = 60.0
    assert await checks.refused(key, check(None)) is None
    assert len(asked) == 5
    assert _KEY not in key


async def test_a_caller_that_leaves_leaves_the_check_to_the_others() -> None:
    checks = _model_relay_key.KeyChecks()
    started, release = asyncio.Event(), asyncio.Event()
    asked: list[str] = []

    async def ask() -> bool | None:
        asked.append("asked")
        started.set()
        await release.wait()
        return True

    first = asyncio.create_task(checks.refused("key", ask))
    await started.wait()
    second = asyncio.create_task(checks.refused("key", ask))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await second is True
    assert asked == ["asked"]
    assert await checks.refused("key", ask) is True
    assert asked == ["asked"]


async def _answer(*statuses: int | None, wait: float = 0.0) -> tuple[bool | None, list[str]]:
    """What ``key_refused`` makes of a provider answering its listing with ``statuses``."""
    asked: list[str] = []
    answers = list(statuses)

    async def handle(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if wait:
            await asyncio.sleep(wait)
        status = answers.pop(0)
        if status is None:
            raise httpx.ReadTimeout("no answer", request=request)
        return httpx.Response(status, json={"data": []})

    async def allowed(_base_url: str) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        refused = await key_refused(
            client, allowed, base_url="https://provider.example/api", api_key=_KEY
        )
    return refused, asked


async def test_a_key_listed_with_is_not_refused_and_is_asked_no_further() -> None:
    assert await _answer(200) == (False, ["https://provider.example/api/models"])


async def test_each_way_of_listing_is_asked_until_one_answers() -> None:
    refused, asked = await _answer(401, 200)
    assert refused is False
    assert asked == [
        "https://provider.example/api/models",
        "https://provider.example/api/v1/models",
    ]


async def test_a_provider_that_never_answers_the_listing_cannot_tell(monkeypatch) -> None:
    assert (await _answer(None))[0] is None
    monkeypatch.setattr(_model_relay_key, "KEY_CHECK_TIMEOUT_S", 0.05)
    assert (await _answer(200, wait=5))[0] is None


# -- of an answer's headers, only those a CLI reads go back ----------------------------

#: What the agent CLIs read of an answer: its type, its request ids, when to
#: try again, and the rate limits.
_READ_BY_A_CLI = {
    "content-type": "application/json",
    "request-id": "req_011",
    "x-request-id": "req_1",
    "x-oai-request-id": "oai_1",
    "cf-ray": "8f00aa-IAD",
    "retry-after": "7",
    "retry-after-ms": "7000",
    "x-should-retry": "true",
    "openai-model": "model-1-2026-01-01",
    "x-reasoning-included": "true",
    "x-models-etag": "etag-1",
    "anthropic-ratelimit-requests-remaining": "99",
    "anthropic-ratelimit-unified-status": "allowed",
    "x-ratelimit-remaining-tokens": "1000",
    "x-ratelimit-reset-requests": "1s",
}
#: What the provider says of itself and of the deployment's key.
_THE_PROVIDERS_OWN = {
    "set-cookie": "session=deployment; Path=/",
    "openai-organization": "org-deployment",
    "openai-project": "proj_deployment",
    "anthropic-organization-id": "a1b2c3d4-0000-0000-0000-000000000000",
    "x-litellm-key-spend": "12.5",
    "x-litellm-model-api-base": "https://internal.example/v1",
    "location": "https://elsewhere.example/",
    "www-authenticate": 'Bearer realm="provider"',
    "server": "gateway/1.0",
    "via": "1.1 internal-proxy",
    "x-codex-turn-state": "opaque",
}


@pytest.mark.parametrize("status", [200, 302, 400, 429, 500])
async def test_of_an_answers_headers_only_those_a_cli_reads_go_back(status) -> None:
    store = _Store()
    provider = _Provider(status, headers={**_READ_BY_A_CLI, **_THE_PROVIDERS_OWN})
    response = await _send(store, provider)

    assert response.status_code == status
    for name, value in _READ_BY_A_CLI.items():
        assert response.headers[name] == value
    for name in _THE_PROVIDERS_OWN:
        assert name not in response.headers


@pytest.mark.usefixtures("_owner_keys")
async def test_an_answer_on_an_owners_connection_keeps_only_those_too() -> None:
    store = _OwnerStore()
    provider = _Provider(headers={**_READ_BY_A_CLI, **_THE_PROVIDERS_OWN})
    response = await _send(store, provider)
    assert response.status_code == 200
    assert set(_THE_PROVIDERS_OWN).isdisjoint(response.headers)
    assert response.headers["retry-after"] == "7"
