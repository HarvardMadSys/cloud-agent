"""A refused body is answered 422, whatever it holds.

FastAPI's own validation answer repeated the input it refused. Starlette
writes JSON as UTF-8, which has no surrogates, and refuses NaN and Infinity,
which Python's JSON reader takes: a body cut inside an emoji turned its own
refusal into a 500, and so did such a number, or an input nested deeper than
Python's recursion limit, which repeating it recursed into. Every answer now
says only where each error is and why, never the input, but a location is
made of the body's own keys, so it can still hold such a surrogate. These go
through ``create_app``; nothing reaches a store, since validation refuses
first.
"""

from __future__ import annotations

import json
import logging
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
#: What a skill needs besides the name each test below gets wrong.
SKILL = '"description": "Review.", "instructions": "Read it."'
#: The answer for a skill whose name is not a string, without the name.
NAME_NOT_A_STRING = {
    "detail": [
        {"loc": ["body", "name"], "msg": "Input should be a valid string", "type": "string_type"}
    ]
}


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
    assert set(error) == {"loc", "msg", "type"}


def test_an_input_nested_past_python_s_recursion_limit_is_answered_without_it(
    client: TestClient,
) -> None:
    """Repeating the input recursed once per level, past Python's thousand frames."""
    # Well within the ten thousand levels Python's JSON reader follows.
    depth = 5_000
    body = '{"name": ' + "[" * depth + "]" * depth + ", " + SKILL + "}"

    response = client.post("/v1/agent/skills", content=body.encode(), headers=JSON)

    assert response.status_code == 422, response.text
    assert response.json() == NAME_NOT_A_STRING


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_a_number_json_has_no_spelling_for_is_answered_without_it(
    client: TestClient, number: str
) -> None:
    """Python's JSON reader takes each, ``1e400`` as infinity, and Starlette writes none."""
    body = '{"name": ' + number + ", " + SKILL + "}"

    response = client.post("/v1/agent/skills", content=body.encode(), headers=JSON)

    assert response.status_code == 422, response.text
    assert response.json() == NAME_NOT_A_STRING


def test_an_input_json_cannot_write_is_answered_without_a_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """No answer repeats an input, so one JSON cannot write needs no other answer."""
    body = '{"name": NaN, ' + SKILL + "}"

    with caplog.at_level(logging.WARNING, logger="cloud_agent.app"):
        response = client.post("/v1/agent/skills", content=body.encode(), headers=JSON)

    assert response.status_code == 422, response.text
    assert response.json() == NAME_NOT_A_STRING
    assert [r for r in caplog.records if r.name == "cloud_agent.app"] == []


def test_an_input_the_answer_could_write_is_not_repeated_either(client: TestClient) -> None:
    body = '{"name": [[[]]], ' + SKILL + "}"

    response = client.post("/v1/agent/skills", content=body.encode(), headers=JSON)

    assert response.status_code == 422, response.text
    assert response.json() == NAME_NOT_A_STRING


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
