"""The archive relay: one request, from the sandbox manager, forwarded as the host.

The control plane behind it is a stand-in that records what reaches it; what
the control plane then does with a batch is tested with its own route, and the
whole path with the sandbox manager's client.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from cloud_agent_host import archive_relay
from cloud_agent_host.archive.sandbox_archive_presigned import (
    ARCHIVE_RELAY_PATH,
    MANAGER_TOKEN_HEADER,
)
from cloud_agent_shared.sandbox_archive_settings import MAX_SIGNED_OPERATIONS

TOKEN = "manager-token"
CREDENTIAL = "aht.host-credential"
BATCH = {"bucket": "archive-bucket", "operations": [{"action": "head_object", "key": "k"}]}
SIGNED = {"requests": [{"method": "HEAD", "url": "https://b/k", "headers": {}, "expires_in": 300}]}


class ControlPlane:
    """Records each request that reaches it and answers as told."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.answer: httpx.Response | Exception = httpx.Response(200, json=SIGNED)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def relay():
    control_plane = ControlPlane()
    credentials = [CREDENTIAL]
    app = archive_relay.create_app(
        control_plane_url="http://agent-control-plane:8000/",
        manager_token=TOKEN,
        load_credential=lambda: credentials[0],
        transport=httpx.MockTransport(control_plane),
    )
    with TestClient(app) as client:
        yield client, control_plane, credentials


def _post(client: TestClient, body: Any = BATCH, **headers: str) -> httpx.Response:
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return client.post(
        ARCHIVE_RELAY_PATH, content=content, headers={MANAGER_TOKEN_HEADER: TOKEN, **headers}
    )


def _error(response: httpx.Response) -> str:
    return response.json()["detail"]["error"]["type"]


def test_a_batch_is_forwarded_as_the_host_and_the_answer_returned(relay) -> None:
    client, control_plane, _credentials = relay

    response = _post(client, Authorization="Bearer someone-else", Cookie="session=x")

    assert response.status_code == 200
    assert response.json() == SIGNED
    assert response.headers["cache-control"] == "no-store"
    (forwarded,) = control_plane.seen
    assert (forwarded.method, str(forwarded.url)) == (
        "POST",
        "http://agent-control-plane:8000/v1/agent/host/archive-requests",
    )
    assert forwarded.headers["authorization"] == f"Bearer {CREDENTIAL}"
    assert json.loads(forwarded.content) == BATCH
    # Nothing the caller sent travels on but the batch.
    assert MANAGER_TOKEN_HEADER.lower() not in forwarded.headers
    assert "cookie" not in forwarded.headers


def test_the_credential_is_read_again_for_each_request(relay) -> None:
    client, control_plane, credentials = relay

    _post(client)
    credentials[0] = "aht.after-enrolling-again"
    _post(client)

    assert [request.headers["authorization"] for request in control_plane.seen] == [
        f"Bearer {CREDENTIAL}",
        "Bearer aht.after-enrolling-again",
    ]


# A non-ASCII value arrives as Latin-1 bytes, as a client may send it.
@pytest.mark.parametrize("token", [None, "wrong-token", "manager-tokén".encode("latin-1")])
def test_only_the_sandbox_managers_token_is_served(relay, token: str | bytes | None) -> None:
    client, control_plane, _credentials = relay
    headers = {} if token is None else {MANAGER_TOKEN_HEADER: token}

    response = client.post(ARCHIVE_RELAY_PATH, json=BATCH, headers=headers)

    assert (response.status_code, _error(response)) == (401, "unauthorized")
    assert control_plane.seen == []


def test_a_host_that_has_not_enrolled_has_nothing_signed(relay) -> None:
    client, control_plane, credentials = relay
    credentials[0] = ""

    response = _post(client)

    assert (response.status_code, _error(response)) == (503, "host_not_enrolled")
    assert control_plane.seen == []


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        [BATCH],
        {**BATCH, "host": "another-host"},
        {"bucket": "archive-bucket", "operations": []},
        {"bucket": "archive-bucket", "operations": [{"action": "list_objects_v2", "key": ""}]},
        {
            "bucket": "archive-bucket",
            "operations": [{"action": "head_object", "key": "k"}] * (MAX_SIGNED_OPERATIONS + 1),
        },
    ],
)
def test_only_a_batch_of_archive_operations_is_forwarded(relay, body: Any) -> None:
    client, control_plane, _credentials = relay

    response = _post(client, body)

    assert (response.status_code, _error(response)) == (400, "archive_request_malformed")
    assert control_plane.seen == []


def test_a_body_larger_than_any_batch_is_refused_unread(relay) -> None:
    client, control_plane, _credentials = relay

    response = _post(client, b"{" + b" " * archive_relay.MAX_REQUEST_BYTES + b"}")

    assert (response.status_code, _error(response)) == (413, "archive_request_too_large")
    assert control_plane.seen == []


@pytest.mark.parametrize(
    ("path", "method"),
    [
        (ARCHIVE_RELAY_PATH, "GET"),
        ("/v1/agent/host/heartbeat", "POST"),
        ("/openapi.json", "GET"),
    ],
)
def test_nothing_else_is_served(relay, path: str, method: str) -> None:
    client, control_plane, _credentials = relay

    response = client.request(method, path, json=BATCH, headers={MANAGER_TOKEN_HEADER: TOKEN})

    assert response.status_code in (404, 405)
    assert control_plane.seen == []


def test_the_control_planes_refusal_is_returned_as_it_came(relay) -> None:
    client, control_plane, _credentials = relay
    refusal = {"detail": {"error": {"type": "archive_request_refused", "message": "no"}}}
    control_plane.answer = httpx.Response(403, json=refusal)

    response = _post(client)

    assert (response.status_code, response.json()) == (403, refusal)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("refused"),
        httpx.Response(401, html="<html><body>Sign in</body></html>"),
        httpx.Response(403, html="<html><body>Forbidden</body></html>"),
        httpx.Response(404, html="<html><body>Not Found</body></html>"),
    ],
)
def test_a_control_plane_out_of_reach_is_a_bad_gateway(
    relay, answer: httpx.Response | Exception
) -> None:
    client, control_plane, _credentials = relay
    control_plane.answer = answer

    response = _post(client)

    assert (response.status_code, _error(response)) == (502, "control_plane_unreachable")


def test_an_answer_larger_than_any_is_not_returned(relay) -> None:
    client, control_plane, _credentials = relay
    control_plane.answer = httpx.Response(
        200, content=b"[" + b" " * archive_relay.MAX_ANSWER_BYTES + b"]"
    )

    response = _post(client)

    assert (response.status_code, _error(response)) == (502, "control_plane_answer_too_large")


@pytest.mark.parametrize(
    ("url", "token"),
    [("", TOKEN), ("agent-control-plane:8000", TOKEN), ("http://agent-control-plane:8000", "")],
)
def test_the_relay_does_not_start_without_its_configuration(url: str, token: str) -> None:
    with pytest.raises(ValueError):
        archive_relay.create_app(control_plane_url=url, manager_token=token)


def test_the_relay_reads_its_configuration_from_the_runners_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_PLANE_URL", "http://agent-control-plane:8000")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", TOKEN)

    app = archive_relay.create_app()

    assert [route.path for route in app.routes if hasattr(route, "methods")] == [ARCHIVE_RELAY_PATH]
