"""The API routes with a large body confirm the caller before they read any of it."""

from __future__ import annotations

import asyncio
import json
import tracemalloc
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import APIRouter, Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.jobs import _build_app, store as store
from tests.support.owners import CountedAccounts, use_session_secret
from tests.support.services import use_services

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.api import (
    _admitted_bodies,
    admin_compute,
    admin_token_access,
    session,
    uploads,
    user_profile,
)
from cloud_agent.api._admitted_bodies import (
    LARGE_BODIES_AT_A_TIME,
    MAX_STRUCTURE_BYTES,
    AdmittedBodyRoute,
    least_characters,
    mostly_text,
)
from cloud_agent.api._owner_auth import authenticate_agent_owner, require_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.app import install_admin_no_store
from cloud_agent.profile.user_profile import MAX_PROFILE_REQUEST_BYTES
from cloud_agent.schemas.compute import MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES
from cloud_agent.schemas.workspace import (
    MAX_WORKSPACE_WRITE_CHARACTERS,
    MAX_WORKSPACE_WRITE_REQUEST_BYTES,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

pytestmark = pytest.mark.asyncio

SETUP = ("POST", "/admin/agent/compute-deployment-profiles", MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES)
SAVE = ("PUT", "/v1/agent/jobs/ajob_1/files", MAX_WORKSPACE_WRITE_REQUEST_BYTES)
UPLOAD = ("POST", "/v1/agent/uploads", uploads.MAX_UPLOAD_REQUEST_BYTES)
PROFILE = ("PATCH", "/v1/agent/profile", MAX_PROFILE_REQUEST_BYTES)
ROUTES = pytest.mark.parametrize(("method", "path", "limit"), [SETUP, SAVE, UPLOAD, PROFILE])


@pytest.fixture
def app(store) -> FastAPI:
    app = _build_app(store)
    # As the application does: its answers repeat nothing of a refused body.
    app.router.dependencies.append(Depends(refuse_unstorable_parameters))
    install_admin_no_store(app)
    use_services(app, compute_commands=object())
    app.include_router(admin_compute.router)
    app.include_router(session.router)
    app.include_router(uploads.router)
    app.include_router(user_profile.router)
    return app


async def _call(
    app: FastAPI,
    method: str,
    path: str,
    chunks: list[bytes],
    *,
    length: int | None = None,
    slow: bool = False,
) -> tuple[int, bytes, int]:
    """The answer's status and body, and how many bytes of the request the app took."""
    taken = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal taken
        if slow:
            await asyncio.Event().wait()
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
        "headers": [
            (b"host", b"test"),
            (b"content-type", b"application/json"),
            *([] if length is None else [(b"content-length", str(length).encode())]),
        ],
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
    assert taken == (limit // chunk + 1) * chunk


@ROUTES
async def test_a_large_structure_is_refused_unparsed(app, method, path, limit, monkeypatch) -> None:
    app.dependency_overrides[verify_admin_access] = lambda: "admin"
    parsed: list[Any] = []
    monkeypatch.setattr(json, "loads", lambda *args, **_kwargs: parsed.append(args))
    body = b'{"content":[' + b"[]," * (limit // 4) + b"[]]}"
    status, peak = await _peak(app, method, path, body)
    assert (status, parsed) == (422, [])
    assert peak < 2 * limit


class _ProbeRoute(AdmittedBodyRoute):
    admit = staticmethod(require_agent_owner)
    body_limit = 1024
    body_name = "A probe"
    places = "probes"


class _AdminProbeRoute(_ProbeRoute):
    admit = staticmethod(verify_admin_access)


async def _answer_of_a_probe(
    route: type[AdmittedBodyRoute],
    accounts: CountedAccounts,
    meanwhile: Callable[[], object],
    headers: dict[str, str] | None = None,
) -> tuple[int, list[Any]]:
    """The status of a request of ``user_1`` with ``meanwhile`` in its body, and who it ran as."""
    admin = route is _AdminProbeRoute
    handled: list[Any] = []
    router = APIRouter(route_class=route)

    @router.post("/probe")
    async def probe(_body: dict[str, Any], caller: Any = Depends(route.admit)) -> None:
        handled.append(caller if isinstance(caller, str) else caller["user_id"])

    app = FastAPI()
    app.include_router(router)
    storage = SimpleNamespace(local_accounts=accounts)
    use_services(app, storage=storage, owners=LocalOwnerDirectory(accounts))

    async def body() -> AsyncIterator[bytes]:
        yield b'{"a":'
        meanwhile()
        yield b"1}"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        if headers is None:
            client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in("user_1", admin=admin))
        response = await client.post(
            "/probe",
            content=body(),
            headers={"content-type": "application/json", **(headers or {})},
        )
    return response.status_code, handled


@pytest.mark.parametrize(
    ("change", "status"), [("none", 200), ("withdrawn", 403), ("signed-out", 401)]
)
@pytest.mark.parametrize("route", [_ProbeRoute, _AdminProbeRoute])
async def test_what_ends_while_the_body_arrives_refuses_it(
    monkeypatch, route, change, status
) -> None:
    """The route's own check reads the session and the account after the body, not before it."""
    use_session_secret(monkeypatch)
    accounts = CountedAccounts()
    admin = route is _AdminProbeRoute
    once = ["browser_state", "get_account"] if admin else ["browser_state"]

    def meanwhile() -> None:
        # The caller was confirmed before any of the body was asked for.
        assert accounts.reads == once
        if change == "withdrawn":
            accounts.add("user_1", approved=False)
        elif change == "signed-out":
            accounts.revoke_all()

    answer, handled = await _answer_of_a_probe(route, accounts, meanwhile)

    assert answer == status
    assert handled == (["admin:user_1" if admin else "user_1"] if change == "none" else [])
    if change != "signed-out":
        assert accounts.reads == once * 2


async def test_a_browser_that_switches_while_the_body_arrives_is_refused(monkeypatch) -> None:
    """Else what one account sent would be kept as another's."""
    use_session_secret(monkeypatch)
    accounts = CountedAccounts()
    read = accounts.browser_state
    switched = False

    async def browser_state(browser_hash: bytes) -> Any:
        browser = await read(browser_hash)
        if browser is None or not switched:
            return browser
        [member] = browser.accounts
        other = replace(member, account=replace(member.account, id="user_2"))
        return replace(browser, accounts=[member, other], active_account_id="user_2")

    monkeypatch.setattr(accounts, "browser_state", browser_state)

    def meanwhile() -> None:
        nonlocal switched
        switched = True

    assert await _answer_of_a_probe(_ProbeRoute, accounts, meanwhile) == (409, [])


async def test_the_shared_admin_token_is_noted_once_around_a_body(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "operator-token")
    noted: list[Any] = []

    async def note(request: Any, _storage: Any) -> None:
        noted.append(request.url.path)

    monkeypatch.setattr(admin_token_access, "note_shared_token_use", note)
    headers = {"authorization": "Bearer operator-token"}
    answer = await _answer_of_a_probe(_AdminProbeRoute, CountedAccounts(), lambda: None, headers)
    assert (answer[0], len(answer[1]), noted) == (200, 1, ["/probe"])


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


@pytest.fixture
def saving(app) -> dict[str, Any]:
    """File saves that wait in the route until ``finish`` is set."""
    state: dict[str, Any] = {"inside": 0, "most": 0, "finish": asyncio.Event()}

    class Store:
        async def get_job(self, _job_id: str) -> None:
            state["inside"] += 1
            state["most"] = max(state["most"], state["inside"])
            await state["finish"].wait()
            state["inside"] -= 1

    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(conversation_queries=Store())
    return state


def _save(text: str) -> bytes:
    return json.dumps({"content": text}, ensure_ascii=False).encode()


async def test_two_large_bodies_are_held_at_a_time(app, saving, monkeypatch) -> None:
    """A third waits without its body, and is answered 503 when neither of them ends soon."""
    monkeypatch.setattr(AdmittedBodyRoute, "place_wait_s", 0.2)
    method, path, _limit = SAVE
    text = "😀" + "x" * (MAX_WORKSPACE_WRITE_CHARACTERS - 1)
    calls = [asyncio.create_task(_call(app, method, path, [_save(text)])) for _ in range(8)]
    await _until(lambda: sum(call.done() for call in calls) == 6)
    assert saving["inside"] == saving["most"] == LARGE_BODIES_AT_A_TIME
    refused = [call.result() for call in calls if call.done()]
    assert [(status, taken) for status, _body, taken in refused] == [(503, 0)] * 6
    saving["finish"].set()
    assert sorted([(await call)[0] for call in calls]) == [404] * 2 + [503] * 6
    # Both places are free again.
    assert (await _call(app, method, path, [_save(text)]))[0] == 404


async def test_a_small_body_needs_no_place(app, saving, monkeypatch) -> None:
    monkeypatch.setattr(AdmittedBodyRoute, "place_wait_s", 0.05)
    method, path, _limit = SAVE
    large, small = _save("x" * 1_500_000), _save("x")
    held = [
        asyncio.create_task(_call(app, method, path, [large], length=len(large)))
        for _ in range(LARGE_BODIES_AT_A_TIME)
    ]
    await _until(lambda: saving["inside"] == LARGE_BODIES_AT_A_TIME)
    saves = asyncio.create_task(_call(app, method, path, [small], length=len(small)))
    await _until(lambda: saving["inside"] == LARGE_BODIES_AT_A_TIME + 1)
    saving["finish"].set()
    assert [status for status, _body, _taken in await asyncio.gather(*held, saves)] == [404] * 3


async def test_file_saves_on_a_slow_host_do_not_stop_an_upload(app, saving) -> None:
    method, path, _limit = SAVE
    held = [
        asyncio.create_task(_call(app, method, path, [_save("x" * 1_500_000)]))
        for _ in range(LARGE_BODIES_AT_A_TIME)
    ]
    await _until(lambda: saving["inside"] == LARGE_BODIES_AT_A_TIME)
    # Not base64, so the route refuses it after it was read.
    upload = json.dumps({"path": "a.bin", "content_base64": "!" * 1_500_000}).encode()
    async with asyncio.timeout(3):
        assert (await _call(app, *UPLOAD[:2], [upload]))[0] == 400
    saving["finish"].set()
    await asyncio.gather(*held)


async def _until(reached: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not reached():
            await asyncio.sleep(0.01)


async def test_a_slow_sender_gives_its_place_back(app, saving, monkeypatch) -> None:
    monkeypatch.setattr(AdmittedBodyRoute, "read_s", 0.05)
    method, path, _limit = SAVE
    slow = [_call(app, method, path, [b"x"], slow=True) for _ in range(LARGE_BODIES_AT_A_TIME)]
    assert [status for status, _body, _taken in await asyncio.gather(*slow)] == [408] * len(slow)
    saving["finish"].set()
    assert (await _call(app, method, path, [_save("x" * 1_500_000)]))[0] == 404


async def test_a_text_the_route_would_refuse_is_not_parsed(app, monkeypatch) -> None:
    parsed: list[Any] = []
    monkeypatch.setattr(json, "loads", lambda *args, **_kwargs: parsed.append(args))
    method, path, limit = SAVE
    body = '{"content":"😀'.encode() + b"x" * (limit - 20) + b'"}'
    status, peak = await _peak(app, method, path, body)
    assert (status, parsed) == (422, [])
    # The body, the copy that joins its chunks and the one that counts its characters.
    assert peak < 4 * limit


@pytest.mark.parametrize("text", ["", "xй😀" * 1000, '"\\\n\0' * 1000, "\\u0041" * 1000])
@pytest.mark.parametrize("ascii_only", [True, False])
async def test_the_count_of_characters_never_exceeds_the_real_one(text, ascii_only) -> None:
    body = json.dumps(text, ensure_ascii=ascii_only).encode()
    assert least_characters(body) <= len(text) + 2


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


async def test_only_text_may_be_large() -> None:
    cases = [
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
    ]
    bodies = [(body.encode() if isinstance(body, str) else body, fits) for body, fits in cases]
    assert not [(body[:20], len(body)) for body, fits in bodies if mostly_text(body) is not fits]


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
    assert len(list(_admitted_bodies._STRING.finditer(body))) == 1
