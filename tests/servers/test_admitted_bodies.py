"""The two API routes with a large body confirm the caller before they read any of it."""

from __future__ import annotations

import json
import tracemalloc
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import Depends
from tests.support.jobs import _build_app, store as store

from cloud_agent.api import _body_limits, admin_compute, session
from cloud_agent.api._body_limits import MAX_STRUCTURE_BYTES, mostly_text
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.app import install_admin_no_store
from cloud_agent.schemas.compute import MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES
from cloud_agent.schemas.workspace import MAX_WORKSPACE_WRITE_REQUEST_BYTES

if TYPE_CHECKING:
    from fastapi import FastAPI

pytestmark = pytest.mark.asyncio

SETUP = ("POST", "/admin/agent/compute-deployment-profiles", MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES)
SAVE = ("PUT", "/v1/agent/jobs/ajob_1/files", MAX_WORKSPACE_WRITE_REQUEST_BYTES)
ROUTES = pytest.mark.parametrize(("method", "path", "limit"), [SETUP, SAVE])


@pytest.fixture
def app(store) -> FastAPI:
    app = _build_app(store)
    # As the application does: its answers repeat nothing of a refused body.
    app.router.dependencies.append(Depends(refuse_unstorable_parameters))
    install_admin_no_store(app)
    app.state.compute_commands = object()
    app.include_router(admin_compute.router)
    app.include_router(session.router)
    return app


async def _call(
    app: FastAPI, method: str, path: str, chunks: list[bytes]
) -> tuple[int, bytes, int]:
    """The answer's status and body, and how many bytes of the request the app took."""
    taken = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal taken
        if not chunks:
            return {"type": "http.disconnect"}
        chunk = chunks.pop(0)
        taken += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"path=a.txt",
        "root_path": "",
        "headers": [(b"host", b"test"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    await app(scope, receive, send)
    body = b"".join(message.get("body", b"") for message in sent[1:])
    return sent[0]["status"], body, taken


@ROUTES
async def test_a_caller_who_is_not_signed_in_is_refused_unread(app, method, path, limit) -> None:
    app.dependency_overrides.pop(authenticate_agent_owner)
    status, _body, taken = await _call(app, method, path, [b"x" * 65536] * 4)
    assert (status, taken) == (401, 0)


@ROUTES
async def test_a_body_is_read_no_further_than_its_limit(app, method, path, limit) -> None:
    app.dependency_overrides[verify_admin_access] = lambda: "admin"
    chunk = 1 << 20
    chunks = [b'"' + b"x" * (chunk - 1)] + [b"x" * chunk] * (2 * limit // chunk)
    status, body, taken = await _call(app, method, path, chunks)
    assert status == 413
    assert json.loads(body)["detail"]["error"]["type"] == "payload_too_large"
    assert taken == limit + chunk


@ROUTES
async def test_a_large_structure_is_refused_unparsed(app, method, path, limit, monkeypatch) -> None:
    app.dependency_overrides[verify_admin_access] = lambda: "admin"
    parsed: list[Any] = []
    monkeypatch.setattr(json, "loads", lambda *args, **_kwargs: parsed.append(args))
    body = b'{"content":[' + b"[]," * (limit // 4) + b"[]]}"
    status, peak = await _peak(app, method, path, body)
    assert (status, parsed) == (422, [])
    assert peak < 2 * limit


async def _peak(app: FastAPI, method: str, path: str, body: bytes) -> tuple[int, int]:
    """The answer's status, and the most memory the request took beside its own bytes."""
    tracemalloc.start()
    try:
        status = (await _call(app, method, path, [body]))[0]
        return status, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@ROUTES
async def test_the_largest_text_takes_a_bounded_amount_of_memory(app, method, path, limit) -> None:
    """One character outside the Basic Multilingual Plane makes Python hold four bytes for each.

    The decoded body and the string in it are such copies. A parse is not interrupted, so no two
    requests hold the first at a time.
    """
    app.dependency_overrides[verify_admin_access] = lambda: "admin"
    head, tail = '{"content":"😀'.encode(), b'"}'
    body = head + b"x" * (limit - len(head) - len(tail)) + tail
    status, peak = await _peak(app, method, path, body)
    assert status == 422
    assert peak < 12 * limit


@pytest.mark.parametrize(
    ("path", "admitted"),
    [
        ("/admin/agent/compute-deployment-profiles/access", verify_admin_access),
        ("/v1/session/file-save-access", authenticate_agent_owner),
    ],
)
async def test_the_edge_s_question_is_answered_as_the_route_would(app, path, admitted) -> None:
    app.dependency_overrides.pop(authenticate_agent_owner)
    assert (await _call(app, "POST", path, []))[0] == 401
    app.dependency_overrides[admitted] = lambda: {"user_id": "user-1"}
    assert (await _call(app, "POST", path, []))[:2] == (204, b"")


@pytest.mark.parametrize(
    ("body", "accepted"),
    [
        (b'{"content":"' + b"[{,}]" * 1_000_000 + b'"}', True),
        (b'{"content":"' + rb"\"[\\" * 1_000_000 + b'"}', True),
        ('{"content":"' + "ü€😀" * 100_000 + '"}', True),
        (b"\xef\xbb\xbf{}", True),
        (b"", True),
        (b"[" * (MAX_STRUCTURE_BYTES + 1), False),
        (b'"",' * MAX_STRUCTURE_BYTES, False),
        (b'{"a":"b"}' + b" " * MAX_STRUCTURE_BYTES, False),
        # In UTF-16 a string's end cannot be told from the bytes alone.
        ('{"content":"x"}'.encode("utf-16"), False),
        ('{"content":"x"}'.encode("utf-16-le"), False),
    ],
)
async def test_only_text_may_be_large(body: bytes | str, accepted: bool) -> None:
    assert mostly_text(body.encode() if isinstance(body, str) else body) is accepted


@pytest.mark.parametrize("tail", [b"", b"\\"])
async def test_a_string_that_nothing_closes_is_read_once(tail) -> None:
    """Escaped quotes must not each start another reading of the rest."""
    body = b'"' + rb"\"" * 4_000_000 + tail
    tracemalloc.start()
    try:
        assert mostly_text(body)
        assert tracemalloc.get_traced_memory()[1] < 2 * len(body)
    finally:
        tracemalloc.stop()
    assert len(list(_body_limits._STRING.finditer(body))) == 1
