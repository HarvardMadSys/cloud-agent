"""A person's JSON body is held to a number of keys and list items, nested ones included.

A body past the bound is refused as a whole, in one entry at ``body`` that
repeats none of it, before FastAPI validates the body or the route runs. A body
at the bound is validated and served as any other, and a host's body is not
counted at all.
"""

from __future__ import annotations

import json
import tracemalloc
from collections import deque
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import RootModel, model_validator

from cloud_agent.api import _parameters
from cloud_agent.api._local_auth import LocalAuthRoute
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api._parameters import MAX_PERSON_BODY_ENTRIES, refuse_unstorable_parameters
from cloud_agent.app import install_admin_no_store

if TYPE_CHECKING:
    from collections.abc import Iterator

#: An owner's route, and an account route.
_PERSON_PATHS = ["/owner", "/account"]
_SHAPES = ["one object", "one list", "nested rows"]
_REFUSAL = f"Body should hold at most {MAX_PERSON_BODY_ENTRIES:,} keys and list items in all"

#: What happened to each request's body, in order: validated, then served.
_STEPS: list[str] = []


class _Body(RootModel[dict[str, Any]]):
    """Any JSON object, noting when FastAPI validates one."""

    @model_validator(mode="before")
    @classmethod
    def _noted(cls, value: Any) -> Any:
        _STEPS.append("validated")
        return value


async def _serve(body: _Body) -> dict[str, int]:
    _STEPS.append("served")
    return {"keys": len(body.root)}


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI(dependencies=[Depends(refuse_unstorable_parameters)])
    install_admin_no_store(app)
    app.dependency_overrides[authenticate_agent_owner] = lambda: {"user_id": "owner"}
    app.post("/owner", dependencies=[Depends(authenticate_agent_owner)])(_serve)
    app.post("/host")(_serve)
    accounts = APIRouter(route_class=LocalAuthRoute)
    accounts.post("/account")(_serve)
    app.include_router(accounts)
    return TestClient(app)


@pytest.fixture
def steps() -> Iterator[list[str]]:
    _STEPS.clear()
    yield _STEPS
    _STEPS.clear()


def _holding(entries: int, shape: str) -> dict[str, Any]:
    """A JSON object holding exactly ``entries`` keys and list items, nested ones included."""
    if shape == "one object":
        return {f"k{index}": index for index in range(entries)}
    if shape == "one list":
        return {"items": list(range(entries - 1))}
    # Rows of nine keys in one list, and a list of what is left over: no object
    # or list holds more than a tenth of the count.
    rows, rest = divmod(entries - 2, 10)
    return {
        "rows": [{f"k{key}": key for key in range(9)} for _ in range(rows)],
        "rest": list(range(rest)),
    }


def _post(client: TestClient, path: str, body: Any) -> Any:
    return client.post(
        path, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )


def _assert_refused_whole(response: Any) -> None:
    assert response.status_code == 422
    [entry] = response.json()["detail"]
    assert entry["loc"] == ["body"]
    assert entry["type"] == "too_long"
    assert entry["msg"] == _REFUSAL
    assert "input" not in entry


@pytest.mark.parametrize("path", _PERSON_PATHS)
@pytest.mark.parametrize("shape", _SHAPES)
def test_a_persons_body_past_the_bound_is_refused_before_validation(
    client: TestClient, steps: list[str], path: str, shape: str
):
    response = _post(client, path, _holding(MAX_PERSON_BODY_ENTRIES + 1, shape))

    _assert_refused_whole(response)
    assert steps == []


@pytest.mark.parametrize("path", _PERSON_PATHS)
def test_a_persons_body_far_past_the_bound_is_refused_in_one_entry(
    client: TestClient, steps: list[str], path: str
):
    response = _post(client, path, _holding(MAX_PERSON_BODY_ENTRIES * 11, "one object"))

    _assert_refused_whole(response)
    assert steps == []


_ORDINARY = {"prompt": "fix it", "skill_ids": ["a", "b"], "goal": {"objective": "naïve"}}


@pytest.mark.parametrize("path", _PERSON_PATHS)
@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_ORDINARY, id="an ordinary body"),
        *(
            pytest.param(_holding(MAX_PERSON_BODY_ENTRIES, shape), id=f"{shape} at the bound")
            for shape in _SHAPES
        ),
    ],
)
def test_a_persons_body_within_the_bound_is_validated_and_served(
    client: TestClient, steps: list[str], path: str, body: dict[str, Any]
):
    response = _post(client, path, body)

    assert response.status_code == 200
    assert response.json() == {"keys": len(body)}
    assert steps == ["validated", "served"]


@pytest.mark.parametrize("shape", _SHAPES)
def test_a_hosts_body_is_not_counted(client: TestClient, steps: list[str], shape: str):
    body = _holding(MAX_PERSON_BODY_ENTRIES + 1, shape)

    response = _post(client, "/host", body)

    assert response.status_code == 200
    assert response.json() == {"keys": len(body)}
    assert steps == ["validated", "served"]


@pytest.mark.parametrize("path", _PERSON_PATHS)
def test_the_first_refusal_as_written_is_the_one_reported(client: TestClient, path: str):
    many = _holding(MAX_PERSON_BODY_ENTRIES, "one object")

    string_first = _post(client, path, {"a": "x\x00", "b": many})
    count_first = _post(client, path, {"b": many, "a": "x\x00"})

    assert [(error["loc"], error["type"]) for error in string_first.json()["detail"]] == [
        (["body", "a"], "string_pattern_mismatch")
    ]
    _assert_refused_whole(count_first)


def test_the_walk_stops_at_the_object_that_passes_the_bound():
    """Nothing in the object that takes the count past the bound is stacked."""
    many = _holding(MAX_PERSON_BODY_ENTRIES * 11, "one object")

    tracemalloc.start()
    try:
        with pytest.raises(_parameters._TooManyEntries):
            deque(_parameters._strings({"many": many}), maxlen=0)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 16 * 1024
