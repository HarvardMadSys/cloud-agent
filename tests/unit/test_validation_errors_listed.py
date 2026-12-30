"""A validation answer is bounded: no input, at most ``MAX_LISTED_ERRORS`` entries, long text cut.

The control plane's API and its MCP listener answer a request that failed
validation the same way, and so do the account and environment routes: where
each error is and why, never the input it refused. An answer lists at most
``MAX_LISTED_ERRORS`` errors, in the order validation found them, and then an
entry saying how many were found. A step of a location, which can be a name the
request chose, is cut after ``MAX_LOCATION_STEP_CHARS`` characters, a location
after ``MAX_LOCATION_STEPS`` steps, and a message after ``MAX_MESSAGE_CHARS``
characters; each ends with ``CUT`` where it was cut. These go through
``create_app`` and ``create_mcp_app``; nothing reaches a store, since
validation refuses first.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from tests.support.owners import use_session_secret
from tests.support.services import use_services

from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api._parameters import MAX_PERSON_BODY_ENTRIES
from cloud_agent.api._sensitive_routes import (
    CUT,
    MAX_LISTED_ERRORS,
    MAX_LOCATION_STEP_CHARS,
    MAX_LOCATION_STEPS,
    MAX_MESSAGE_CHARS,
)
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.app import create_app, create_mcp_app
from cloud_agent.domain.agent_access import AgentAccess

if TYPE_CHECKING:
    from collections.abc import Iterator

JSON = {"Content-Type": "application/json"}
ADMIN_TOKEN = "listed-errors-admin-token"
ADMIN = {**JSON, "Authorization": f"Bearer {ADMIN_TOKEN}"}
#: Longer than any step or message an answer gives whole.
LONG = "K" * 100_000

#: Per route: the request, and the fields a valid body needs.
ROUTES: dict[str, tuple[str, str, dict[str, str], dict[str, Any]]] = {
    "owner": (
        "POST",
        "/v1/agent/skills",
        {},
        {"name": "review", "description": "Review.", "instructions": "Read it."},
    ),
    "account": (
        "POST",
        "/v1/auth/login",
        {},
        {"identifier": "person@example.edu", "password": "Correct1Horse"},
    ),
    "environment": ("POST", "/v1/agent/environments", {}, {"name": "env", "revision": 0}),
    "administrator": (
        "PUT",
        "/admin/agent/settings",
        {"Authorization": f"Bearer {ADMIN_TOKEN}"},
        {"settings": {}},
    ),
}


class _Gateway:
    async def agent_access(self, user_id: str) -> AgentAccess:
        return AgentAccess(allowed=True, permissions=["agent.use"])


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    """One application for the module: no test here changes it."""
    with pytest.MonkeyPatch.context() as patch:
        use_session_secret(patch)
        patch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
        app = create_app()
        use_services(app)
        app.dependency_overrides[get_owner_directory] = _Gateway
        app.dependency_overrides[authenticate_agent_owner] = lambda: {
            "user_id": "user-owner",
            "role": "free",
            "authenticated": True,
        }
        app.dependency_overrides[authenticate_host] = lambda: "host-a"
        yield TestClient(app, raise_server_exceptions=False)


def _unknown(count: int) -> list[str]:
    return [f"unknown_{index}" for index in range(count)]


def _extra(key: str) -> dict[str, Any]:
    """The entry for an unknown key: where it is and the rule, not the value it held."""
    return {
        "loc": ["body", key],
        "msg": "Extra inputs are not permitted",
        "type": "extra_forbidden",
    }


def _refused(client: TestClient, route: str, unknown: int) -> Any:
    """The answer to a valid body of ``route`` with ``unknown`` keys added."""
    method, path, headers, fields = ROUTES[route]
    body = {**fields, **dict.fromkeys(_unknown(unknown), 0)}
    response = client.request(
        method, path, content=json.dumps(body).encode(), headers={**JSON, **headers}
    )
    assert response.status_code == 422, response.text
    return response


def _how_many(found: int) -> dict[str, Any]:
    return {
        "loc": [],
        "msg": f"Only the first {MAX_LISTED_ERRORS} of {found} errors are listed.",
        "type": "too_many_errors",
    }


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_an_answer_lists_every_error_up_to_the_limit_without_its_input(
    client: TestClient, route: str
) -> None:
    response = _refused(client, route, MAX_LISTED_ERRORS)

    assert response.json()["detail"] == [_extra(key) for key in _unknown(MAX_LISTED_ERRORS)]


@pytest.mark.parametrize("found", [MAX_LISTED_ERRORS + 1])
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_an_answer_with_more_errors_lists_the_first_and_how_many_were_found(
    client: TestClient, route: str, found: int
) -> None:
    response = _refused(client, route, found)

    *listed, how_many = response.json()["detail"]
    assert listed == [_extra(key) for key in _unknown(MAX_LISTED_ERRORS)]
    assert how_many == _how_many(found)
    assert len(response.content) < 160 * (MAX_LISTED_ERRORS + 1)


def test_errors_nested_in_a_body_are_listed_in_the_order_validation_found_them(
    client: TestClient,
) -> None:
    """Unknown keys in each item of a list, then beside it: the first are the items'."""
    per_item = MAX_LISTED_ERRORS // 2 + 1
    body: dict[str, Any] = {
        "name": "env",
        "revision": 0,
        "variables": [
            {"name": f"NAME_{item}", "value": "x", **dict.fromkeys(_unknown(per_item), 0)}
            for item in range(3)
        ],
        **{key: {"deeper": {"still": 0}} for key in _unknown(MAX_LISTED_ERRORS)},
    }

    response = client.post(
        "/v1/agent/environments",
        content=json.dumps(body).encode(),
        headers=JSON,
    )

    assert response.status_code == 422, response.text
    *listed, how_many = response.json()["detail"]
    in_items = [["body", "variables", item, key] for item in range(3) for key in _unknown(per_item)]
    assert [entry["loc"] for entry in listed] == in_items[:MAX_LISTED_ERRORS]
    assert all(set(entry) == {"loc", "msg", "type"} for entry in listed)
    assert how_many == _how_many(3 * per_item + MAX_LISTED_ERRORS)


def test_a_refused_value_is_not_repeated_however_large(client: TestClient) -> None:
    """Each entry for a body missing its fields says where and why, not what the body held."""
    # As many keys as a person's body may hold in all, counting the one that
    # holds the rest: one more is refused whole, before validation.
    body = {"unknown": dict.fromkeys(_unknown(MAX_PERSON_BODY_ENTRIES - 1), 0)}

    response = client.post("/v1/agent/skills", content=json.dumps(body).encode(), headers=JSON)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == [
        {"loc": ["body", field], "msg": "Field required", "type": "missing"}
        for field in ("name", "description", "instructions")
    ] + [_extra("unknown")]


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_body_past_the_entry_bound_is_refused_whole(client: TestClient, route: str) -> None:
    """Each kind of route answers one entry for the whole body, and none per key."""
    response = _refused(client, route, MAX_PERSON_BODY_ENTRIES)

    assert response.json()["detail"] == [
        {
            "loc": ["body"],
            "msg": f"Body should hold at most {MAX_PERSON_BODY_ENTRIES:,} keys and list items in all",
            "type": "too_long",
        }
    ]


def test_a_long_key_is_cut_in_every_location_that_names_it(client: TestClient) -> None:
    errors = MAX_LISTED_ERRORS - 1
    body = {"text": "x", "server_secrets": {LONG: {f"name_{i}": 0 for i in range(errors)}}}

    response = client.post(
        "/v1/agent/mcp/connections/import", content=json.dumps(body).encode(), headers=JSON
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert [entry["loc"] for entry in detail] == [
        ["body", "server_secrets", LONG[:MAX_LOCATION_STEP_CHARS] + CUT, f"name_{i}"]
        for i in range(errors)
    ]
    assert len(response.content) < errors * (MAX_LOCATION_STEP_CHARS + 200)


def test_a_deep_location_keeps_its_first_steps(client: TestClient) -> None:
    """A location can be as deep as the body it names."""
    depth = 3 * MAX_LOCATION_STEPS
    value: Any = "\x00"
    for _ in range(depth):
        value = {"k": value}

    response = client.post(
        "/v1/agent/skills", content=json.dumps({"name": value}).encode(), headers=JSON
    )

    assert response.status_code == 422, response.text
    (entry,) = response.json()["detail"]
    assert entry["loc"] == [*["body", "name", *["k"] * depth][:MAX_LOCATION_STEPS], CUT]
    assert set(entry) == {"loc", "msg", "type"}


def test_a_long_message_is_cut(client: TestClient) -> None:
    """A message can name what it refused, here the kind of an operation."""
    body = {"bucket": "archives", "operations": [{"action": LONG}]}

    response = client.post(
        "/v1/agent/host/archive-requests", content=json.dumps(body).encode(), headers=JSON
    )

    assert response.status_code == 422, response.text
    (entry,) = response.json()["detail"]
    assert entry["loc"] == ["body", "operations", 0]
    assert len(entry["msg"]) == MAX_MESSAGE_CHARS + len(CUT)
    assert entry["msg"].endswith("K" + CUT)
    assert len(response.content) < MAX_MESSAGE_CHARS + 200


def test_the_mcp_listener_answers_the_same_way() -> None:
    """Its parameters are checked as the API's are, and refused in the same bounded answer."""
    client = TestClient(create_mcp_app(), raise_server_exceptions=False)
    found = MAX_LISTED_ERRORS + 1

    response = client.get("/healthz?" + "&".join(["a=%00"] * found))

    assert response.status_code == 422, response.text
    *listed, how_many = response.json()["detail"]
    assert {(tuple(entry["loc"]), entry["type"]) for entry in listed} == {
        (("query", "a"), "string_pattern_mismatch")
    }
    assert all(set(entry) == {"loc", "msg", "type"} for entry in listed)
    assert len(listed) == MAX_LISTED_ERRORS
    assert how_many == _how_many(found)
