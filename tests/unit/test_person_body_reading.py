"""What the body check reads of a person's body, and which refusal it reports.

It reads exactly the bodies FastAPI parsed as JSON, and leaves any other body to
FastAPI's own answer. It reports only the first refused string, in the order the
body is written, and walks a deep body keeping one link per level.
"""

from __future__ import annotations

import json
import tracemalloc
from collections import deque
from typing import Any

import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.testclient import TestClient

from cloud_agent.api import _parameters
from cloud_agent.api._local_auth import LocalAuthRoute
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.app import install_admin_no_store

#: An owner's route, and an account route.
_PATHS = ["/owner", "/account"]


async def _echo(body: dict[str, Any]) -> dict[str, Any]:
    return body


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI(dependencies=[Depends(refuse_unstorable_parameters)])
    install_admin_no_store(app)
    app.dependency_overrides[authenticate_agent_owner] = lambda: {"user_id": "owner"}
    app.post("/owner", dependencies=[Depends(authenticate_agent_owner)])(_echo)
    accounts = APIRouter(route_class=LocalAuthRoute)
    accounts.post("/account")(_echo)
    app.include_router(accounts)
    return TestClient(app)


def _post(client: TestClient, path: str, content: bytes, content_type: str) -> Any:
    return client.post(path, content=content, headers={"Content-Type": content_type})


@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize(
    "content_type",
    [
        "application/json",
        "application/json; charset=utf-8",
        "Application/JSON",
        "application/merge-patch+json",
        "application/vnd.api+json",
        "application/x/json",
        "application/a/b+json",
        "application/jsonl",
        "text/json",
        "application/json, text/plain",
    ],
)
def test_the_check_reads_the_bodies_fastapi_reads_as_json_and_no_other(
    client: TestClient, path: str, content_type: str
):
    clean = _post(client, path, b'{"prompt": "fix it"}', content_type)
    spoiled = _post(client, path, b'{"prompt": "fix\\u0000it"}', content_type)
    # Deeper than JSON can be read: FastAPI's to answer, whether it reads it or not.
    deep = _post(client, path, b"[" * 20_000 + b"]" * 20_000, content_type)

    read_as_json = clean.status_code == 200
    assert _answer(spoiled) == (
        (422, [(["body", "prompt"], "string_pattern_mismatch")]) if read_as_json else _answer(clean)
    )
    assert deep.status_code == (400 if read_as_json else clean.status_code)


def _answer(response: Any) -> tuple[int, Any]:
    """A response's status, and where and why each error is, if it lists errors."""
    detail = response.json().get("detail")
    if isinstance(detail, list):
        return response.status_code, [(error["loc"], error["type"]) for error in detail]
    return response.status_code, detail


async def test_a_body_the_check_cannot_read_is_left_to_fastapi():
    """Should the check ever read a body afresh, one too deep to read is not its to answer."""
    deep = b"[" * 100_000 + b"]" * 100_000

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": deep, "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/account",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        },
        receive,
    )
    route = LocalAuthRoute("/account", _echo, methods=["POST"])

    assert await _parameters._body_refusal(request, route) is None


@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize(
    ("body", "loc"),
    [
        pytest.param({"a\x00": "b\x00"}, ["body", "a\x00"], id="a key before its value"),
        pytest.param({"a": ["x\x00", "y\x00"]}, ["body", "a", 0], id="an earlier index first"),
        pytest.param({"a": "x\x00", "b": "y\x00"}, ["body", "a"], id="an earlier key first"),
        pytest.param(
            {"a": {"b": "x\x00"}, "c": "y\x00"}, ["body", "a", "b"], id="a nested value in place"
        ),
    ],
)
def test_the_first_refused_string_as_written_is_the_one_reported(
    client: TestClient, path: str, body: dict[str, Any], loc: list[Any]
):
    response = _post(client, path, json.dumps(body).encode(), "application/json")

    assert _answer(response) == (422, [(loc, "string_pattern_mismatch")])


def _nested(depth: int, shape: str) -> bytes:
    """A body nesting ``depth`` levels deep, with a NUL at every level."""
    if shape == "list":
        inner = '["\\u0000",' * depth + '"x"' + "]" * depth
    else:
        inner = '{"\\u0000":' * depth + '"x"' + "}" * depth
    return f'{{"prompt": "fix it", "extra": {inner}}}'.encode()


@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize("shape", ["list", "object"])
def test_a_deeply_nested_body_reports_only_its_first_refused_string(
    client: TestClient, path: str, shape: str
):
    body = _nested(2_000, shape)

    response = _post(client, path, body, "application/json")

    assert response.status_code == 422
    assert len(response.json()["detail"]) == 1
    assert len(response.content) < len(body)


def _clean(depth: int) -> Any:
    """A value nesting ``depth`` levels deep: a list, a string, an object and its key a level."""
    value: Any = "x"
    for _ in range(depth):
        value = ["naïve", {"key": value}]
    return value


def _peak_of_walking(value: Any) -> int:
    """The most the walk over ``value`` held at once, as tracemalloc counts it."""
    tracemalloc.start()
    try:
        deque(_parameters._strings(value), maxlen=0)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_deep_body_is_walked_keeping_one_link_per_level():
    """The walk keeps a link for each step down, not a copy of the path to it."""
    depth = 3_000

    assert _peak_of_walking(_clean(depth)) < 200 * depth
