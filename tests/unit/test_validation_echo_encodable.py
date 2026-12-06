"""A 422 that echoes half a surrogate pair is still answered as a 422.

FastAPI's validation answer repeats the input it refused, and Starlette writes
JSON as UTF-8, which has no surrogates: a body cut inside an emoji used to
turn its own refusal into a 500. The answers that repeat only where each error
is met the same surrogate in a key, since a location is made of the body's own
keys. These go through ``create_app``; nothing reaches a store, since
validation refuses first.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.app import create_app

JSON = {"Content-Type": "application/json"}
#: A body whose one key is the first half of an emoji's surrogate pair, as JSON
#: escapes it. The body check refuses the key, and the location it gives is the
#: key itself.
HALF_PAIR_KEY = json.dumps({"\ud83d": "x"}).encode()


class _Gateway:
    async def agent_access(self, user_id: str) -> dict[str, object]:
        return {"user_id": user_id, "allowed": True, "permissions": ["agent.use"]}


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_owner_directory] = _Gateway
    app.dependency_overrides[authenticate_agent_owner] = lambda: {
        "user_id": "user-owner",
        "role": "free",
        "authenticated": True,
    }
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        (
            "/v1/agent/skills",
            {"name": "review \ud83d", "description": "Review.", "instructions": "Read it."},
            "name",
        ),
        ("/v1/agent/threads/athr_0123456789abcdef/messages", {"prompt": "and \ud83d"}, "prompt"),
    ],
)
def test_a_refused_field_holding_half_a_surrogate_pair_is_answered_422(
    client: TestClient, path: str, body: dict[str, str], field: str
) -> None:
    response = client.post(
        path,
        content=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422, response.text
    (error,) = response.json()["detail"]
    assert error["loc"] == ["body", field]
    assert error["input"] == body[field].replace("\ud83d", "\ufffd")


def _refused_half_pair_key(
    client: TestClient, method: str, path: str, headers: dict[str, str] | None = None
) -> Any:
    """The answer to :data:`HALF_PAIR_KEY`, which must be a 422 no cache keeps."""
    response = client.request(
        method, path, content=HALF_PAIR_KEY, headers={**JSON, **(headers or {})}
    )
    assert response.status_code == 422, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_an_administrator_s_key_holding_half_a_surrogate_pair_is_answered_422(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer that keeps settings and credentials out says only where and why."""
    monkeypatch.setenv("ADMIN_TOKEN", "validation-echo-admin-token")
    answer = _refused_half_pair_key(
        client,
        "PUT",
        "/admin/agent/settings",
        {"Authorization": "Bearer validation-echo-admin-token"},
    )

    (error,) = answer["detail"]
    assert set(error) == {"loc", "msg", "type"}
    assert error["loc"] == ["body", "\ufffd"]


def test_an_environment_key_holding_half_a_surrogate_pair_is_answered_422(
    client: TestClient,
) -> None:
    answer = _refused_half_pair_key(client, "POST", "/v1/agent/environments")

    (error,) = answer["detail"]
    assert set(error) == {"loc", "msg", "type"}
    assert error["loc"] == ["body", "\ufffd"]


def test_a_rewrite_key_holding_half_a_surrogate_pair_is_answered_422(client: TestClient) -> None:
    answer = _refused_half_pair_key(client, "POST", "/v1/agent/prompts/rewrite")

    assert answer["detail"]["error"]["fields"] == ["\ufffd"]


def test_a_model_connection_key_holding_half_a_surrogate_pair_is_answered_422(
    client: TestClient,
) -> None:
    answer = _refused_half_pair_key(client, "POST", "/v1/agent/model-connections")

    assert [field["field"] for field in answer["error"]["fields"]] == ["\ufffd"]
