"""Regression tests for the gateway's private sandbox-manager client."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.sandbox_manager import sandbox_manager_client
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    ENVIRONMENT_PREPARATION_TIMEOUT_S,
    SandboxManagerClient,
    SandboxManagerError,
    identity_from_row,
)
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_files import (
    DOWNLOAD_WORKSPACE,
    OPEN_PATH,
    READ_BASE_FILE,
    READ_GIT,
    GitRequest,
)
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.fork_prompt import fork_prompt
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY
from cloud_agent_shared.interrupted_runs import NumberedTurns
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from cloud_agent_shared.contract.call import Call


@pytest.mark.asyncio
@pytest.mark.parametrize("thread_id", [None, "origin/thread?member=other&extra=value #fragment"])
async def test_sandbox_inventory_selection_is_encoded_without_changing_authentication(thread_id):
    requests: list[httpx.Request] = []
    rows = [{"sandbox_id": "asbx_shared", "terminal_count": 2, "group_busy": True}]

    def inventory(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"sandboxes": rows})

    async with httpx.AsyncClient(transport=httpx.MockTransport(inventory)) as client:
        sandbox_manager = SandboxManagerClient("http://sandbox_manager/", "secret", client=client)
        assert await sandbox_manager.list_sandboxes(thread_id=thread_id, timeout=5) == rows
        assert client.is_closed is False

    request = requests[0]
    assert request.method == "GET"
    assert request.url.path == "/sandboxes"
    assert request.headers["X-Agent-Workspace-Token"] == "secret"
    assert request.extensions["timeout"]["read"] == 5
    if thread_id is None:
        assert str(request.url) == "http://sandbox_manager/sandboxes"
    else:
        assert list(request.url.params.multi_items()) == [("thread_id", thread_id)]
        assert request.url.fragment == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("thread_id", ["athr_origin"])
@pytest.mark.parametrize(
    "status,body,error_status",
    [
        (401, {"detail": "PRIVATE credential diagnostic"}, 503),
        (500, {"detail": "PRIVATE container diagnostic"}, 503),
        (200, {"sandboxes": [{"thread_id": "athr_origin"}]}, 502),
        (200, {"unrelated": []}, 502),
        # Rows that are not all the host holds: a release would take it for empty.
        (200, {"sandboxes": [], "unreadable": [{"container_id": "PRIVATE"}]}, 503),
    ],
)
async def test_sandbox_inventory_selection_preserves_fail_closed_validation(
    thread_id, status, body, error_status
):
    requests: list[httpx.Request] = []

    def inventory(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(inventory)) as client:
        sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret", client=client)
        with pytest.raises(SandboxManagerError) as failure:
            await sandbox_manager.list_sandboxes(thread_id=thread_id)

    assert failure.value.status_code == error_status
    assert "PRIVATE" not in failure.value.message
    assert len(requests) == 1


def _shared_snapshot() -> dict:
    return {
        "snapshot_id": 7,
        "sandbox_id": "asbx_shared",
        "generation": 2,
        "origin_thread_id": "athr_origin",
        "container_id": "container-shared",
        "runtime_id": "codex",
        "runtime_version": "0.145.0",
        "sandbox_image_digest": "sha256:image",
        "resident_slot_capacity": 8,
        "memory_limit": "4g",
        "cpu_limit": "2",
        "disk_limit_mib": 16384,
        "stop_timeout_seconds": 10,
        "workspace_epoch": 4,
        "base_sha": "a" * 40,
        "members": [
            {
                "thread_id": "athr_origin",
                "native_session_id": "native-one",
                "context_status": "live",
                "activation_generation": 3,
                "process_generation": 2,
                "residency_generation": 5,
                "resident_state": "live",
                "resident_slot_id": 0,
                "last_settled_job_id": "ajob_one",
            }
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "suffix", "timeout"),
    [
        ("prepare_sandbox_deletion", "prepare", 7200),
        ("upload_sandbox_deletion_archive", "upload", 1800),
        ("commit_sandbox_deletion", "commit", 120),
        ("abort_sandbox_deletion", "abort", 120),
    ],
)
async def test_archive_delete_calls_stay_on_the_authenticated_shared_sandbox_manager(
    monkeypatch, method_name, suffix, timeout
):
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    calls = []
    payload = {
        "request_id": "delete-one",
        "generation": 4,
        "expected_container_id": "container-one",
        "archive_key": "sandbox-archives/group/delete-one/archive.tar",
    }

    async def request(method, thread_id, action, *, json, timeout):
        calls.append((method, thread_id, action, json, timeout))
        return {"request_id": "delete-one"}

    monkeypatch.setattr(sandbox_manager, "_shared_sandbox_request", request)
    assert await getattr(sandbox_manager, method_name)("origin/thread", payload) == {
        "request_id": "delete-one"
    }
    assert calls == [("POST", "origin/thread", f"admin-delete/{suffix}", payload, timeout)]


@pytest.mark.asyncio
async def test_native_question_client_keeps_read_and_response_scoped_to_the_owner(monkeypatch):
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    calls: list[tuple] = []

    async def request(method, thread_id, action, *, params=None, json=None, timeout=None):
        calls.append((method, thread_id, action, params, json, timeout))
        return {"questions": []} if method == "GET" else {"accepted": True, "reason": None}

    monkeypatch.setattr(sandbox_manager, "_shared_sandbox_request", request)
    answers = {"approach": ["First", "Custom answer"]}
    assert await sandbox_manager.pending_shared_questions("athr_source", owner="attempt:4") == {
        "questions": []
    }
    assert await sandbox_manager.answer_shared_question(
        "athr_source", owner="attempt:4", request_id="request-one", answers=answers
    ) == {"accepted": True, "reason": None}
    await sandbox_manager.answer_shared_question(
        "athr_source", owner="attempt:4", request_id="request-two", answers={}, reject=True
    )
    assert calls == [
        ("GET", "athr_source", "questions", {"owner": "attempt:4"}, None, 30),
        (
            "POST",
            "athr_source",
            "questions",
            None,
            {
                "owner": "attempt:4",
                "request_id": "request-one",
                "answers": answers,
                "reject": False,
            },
            30,
        ),
        (
            "POST",
            "athr_source",
            "questions",
            None,
            {"owner": "attempt:4", "request_id": "request-two", "answers": {}, "reject": True},
            30,
        ),
    ]


@pytest.mark.asyncio
async def test_cancelled_terminal_connect_closes_its_dedicated_http_client(monkeypatch):
    """Cancelling during ``send`` must not leak the unowned streaming client."""

    class _BlockedClient:
        def __init__(self, *args, **kwargs) -> None:
            self.started = asyncio.Event()
            self.closed = False

        @staticmethod
        def build_request(*args, **kwargs):
            return object()

        async def send(self, request, *, stream: bool):
            self.started.set()
            await asyncio.Event().wait()

        async def aclose(self) -> None:
            self.closed = True

    created: list[_BlockedClient] = []

    def make_client(*args, **kwargs):
        client = _BlockedClient(*args, **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(sandbox_manager_client.httpx, "AsyncClient", make_client)
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    task = asyncio.create_task(sandbox_manager.stream_terminal("ajob_test", "term_test", after=0))
    await asyncio.sleep(0)
    await created[0].started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert created[0].closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plugins, copy_to, timeout",
    [
        ([], None, 180),
        ([{"plugin": "example"}], None, 960),
        # The host may work on the files for 300 s, and a step may outlast that.
        ([], {"sandbox_id": "asbx_own"}, 600),
        ([{"plugin": "example"}], {"sandbox_id": "asbx_own"}, 1380),
    ],
)
async def test_shared_fork_client_forwards_the_group_origin(monkeypatch, plugins, copy_to, timeout):
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    calls: list[tuple] = []

    async def request(method, thread_id, action, *, json=None, timeout=None):
        calls.append((method, thread_id, action, json, timeout))
        return {"ok": True}

    monkeypatch.setattr(sandbox_manager, "_shared_sandbox_request", request)

    result = await sandbox_manager.fork_shared_session(
        "athr_source",
        identity=identity_from_row(
            {
                "sandbox_id": "asbx_shared",
                "generation": 2,
                "origin_thread_id": "athr_origin",
                "runtime_id": "codex",
                "runtime_version": "0.145.0",
                "sandbox_image_digest": "sha256:image",
                "container_id": "container-shared",
                "resident_slot_capacity": 8,
                "memory_limit": "4g",
                "cpu_limit": "2",
                "disk_limit_mib": 16384,
                "stop_timeout_seconds": 10,
            },
            members=[],
        ),
        operation_id="asfo_test",
        source_native_session_id="native-source",
        source_native_turn_no=2,
        numbered=NumberedTurns(5, 1, 2),
        prompt=fork_prompt("build it", 1, 2),
        target_thread_id="athr_target",
        target_slot_id=1,
        source_launch={"plugins": plugins},
        target_launch={"plugins": plugins},
        copy_to=copy_to,
    )

    assert result == {"ok": True}
    call = calls[0]
    assert call[:3] == ("POST", "athr_source", "fork")
    assert call[3]["origin_thread_id"] == "athr_origin"
    assert call[3]["source_native_turn_no"] == 2
    assert call[3]["latest_native_turn_no"] == 5
    assert (call[3]["interrupted_to"], call[3]["interrupted_after"]) == (1, 2)
    assert (call[3]["prompt"]["length"], call[3]["prompt"]["of"]) == (8, 2)
    assert call[3]["disk_limit_mib"] == 16384
    assert call[3]["source_launch"]["plugins"] == plugins
    assert call[3]["target_launch"]["plugins"] == plugins
    assert call[4] == timeout


@pytest.mark.asyncio
async def test_shared_registration_projects_db_manifest_before_sandbox_manager_recovery(
    monkeypatch,
):
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    calls: list[tuple] = []

    async def request(method, thread_id, action, *, json=None, timeout=None):
        calls.append((method, thread_id, action, json, timeout))
        return {"ok": True}

    monkeypatch.setattr(sandbox_manager, "_shared_sandbox_request", request)
    snapshot = _shared_snapshot()
    sandbox = {
        **snapshot,
        "group_members": [
            {
                **snapshot["members"][0],
                "admitted_at": "must-not-cross-the-wire",
                "active_attempt_id": 99,
            }
        ],
    }

    assert await sandbox_manager.register_shared_sandbox(sandbox) == {"ok": True}
    call = calls[0]
    assert call[:3] == ("POST", "athr_origin", "register")
    assert call[3]["expected_container_id"] == "container-shared"
    assert call[3]["members"] == snapshot["members"]
    assert call[3]["disk_limit_mib"] == 16384
    assert call[4] is None


@pytest.mark.asyncio
async def test_terminal_coordination_identifies_the_turn_owning_each_suspension():
    sent: list[object] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    sandbox_manager = _broker(answer)

    await sandbox_manager.suspend_terminals("athr_shared", job_id="ajob_parent")
    await sandbox_manager.resume_terminals("athr_shared", job_id="ajob_parent")
    await sandbox_manager.resume_settled_terminals(
        "athr_shared",
        job_id="ajob_parent",
    )

    # The turn alone: every sandbox manager ignored a lease generation, so
    # none is sent.
    assert sent == [{"job_id": "ajob_parent"}] * 3


def _counting_body(chunks: int, size: int = 64 * 1024):
    """An async body that records how far a reader pulled it."""
    pulled = [0]

    async def body():
        for _ in range(chunks):
            pulled[0] += 1
            yield b" " * size

    return body, pulled


def _ask(client: SandboxManagerClient, call: Call[Any, Any], **options: Any) -> Awaitable[Any]:
    """A request of ``call`` that says nothing but the chat."""
    return client.send(call, call.request(), workspace_id="athr_one", **options)


def _broker(handler) -> SandboxManagerClient:
    return SandboxManagerClient(
        "http://broker",
        "secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda broker: _ask(broker, replace(OPEN_PATH, largest_answer=1024 * 1024)),
        lambda broker: broker.list_terminals("athr_one"),
        lambda broker: _ask(broker, replace(READ_GIT, largest_answer=1024 * 1024)),
        lambda broker: broker.shared_chat_sandbox_status("athr_origin"),
    ],
)
async def test_an_oversized_broker_reply_is_refused_before_it_is_buffered(monkeypatch, call):
    """The host decides how much it sends; this process decides how much it keeps."""
    monkeypatch.setattr(sandbox_manager_client, "MAX_SANDBOX_MANAGER_CONTROL_BYTES", 1024 * 1024)
    body, pulled = _counting_body(64)

    def respond(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, content=body())

    with pytest.raises(SandboxManagerError) as refused:
        await call(_broker(respond))
    assert refused.value.status_code == 502
    assert "more data than the control plane accepts" in refused.value.message
    # 1 MiB is 16 chunks; the 17th is refused instead of kept.
    assert pulled[0] == 17


@pytest.mark.asyncio
async def test_an_oversized_inventory_is_refused(monkeypatch):
    monkeypatch.setattr(sandbox_manager_client, "MAX_SANDBOX_MANAGER_CONTROL_BYTES", 1024 * 1024)
    body, pulled = _counting_body(64)
    broker = _broker(lambda request: httpx.Response(200, content=body()))

    with pytest.raises(SandboxManagerError) as refused:
        await broker.list_sandboxes()
    assert refused.value.status_code == 502
    assert pulled[0] == 17


@pytest.mark.asyncio
async def test_an_oversized_error_reply_keeps_its_status_and_drops_its_detail(monkeypatch):
    monkeypatch.setattr(sandbox_manager_client, "MAX_SANDBOX_MANAGER_CONTROL_BYTES", 1024 * 1024)
    body, pulled = _counting_body(64)
    broker = _broker(lambda request: httpx.Response(409, content=body()))

    with pytest.raises(SandboxManagerError) as refused:
        await broker.list_terminals("athr_one")
    assert (refused.value.status_code, refused.value.message) == (
        409,
        "The live workspace request failed.",
    )
    assert pulled[0] == 17


@pytest.mark.asyncio
async def test_an_oversized_health_answer_is_refused_before_it_is_buffered(monkeypatch):
    """The reachability probe reads the host's /health answer under the same ceiling."""
    monkeypatch.setattr(sandbox_manager_client, "MAX_SANDBOX_MANAGER_CONTROL_BYTES", 1024 * 1024)
    body, pulled = _counting_body(64)
    broker = _broker(lambda request: httpx.Response(200, content=body()))

    with pytest.raises(SandboxManagerError) as refused:
        await broker.require_reachable()
    assert refused.value.status_code == 503
    assert pulled[0] == 17


@pytest.mark.asyncio
async def test_only_a_health_object_proves_the_sandbox_manager_reachable():
    def respond(request):
        assert request.url.path == "/health"
        assert request.headers["X-Agent-Workspace-Token"] == "secret"
        return httpx.Response(200, json={"ok": True})

    assert await _broker(respond).require_reachable() is None
    with pytest.raises(SandboxManagerError) as refused:
        await _broker(lambda request: httpx.Response(200, json=["ok"])).require_reachable()
    assert (refused.value.status_code, refused.value.message) == (
        503,
        "Sandbox manager is unavailable",
    )


@pytest.mark.asyncio
async def test_a_health_probe_never_reads_a_success_body():
    body, pulled = _counting_body(64)
    broker = _broker(lambda request: httpx.Response(200, content=body()))

    await broker.health()
    assert pulled[0] == 0


@pytest.mark.asyncio
async def test_a_compressed_broker_reply_is_refused_before_decoding():
    broker = _broker(
        lambda request: httpx.Response(
            200, content=b"\x1f\x8b not json", headers={"Content-Encoding": "gzip"}
        )
    )

    with pytest.raises(SandboxManagerError) as refused:
        await _ask(broker, OPEN_PATH)
    assert refused.value.status_code == 503


@pytest.mark.asyncio
async def test_a_bounded_reply_still_decodes_and_errors_keep_their_detail():
    folder = {"path": "", "kind": "directory", "entries": []}

    def respond(request):
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=folder)
        return httpx.Response(404, json={"detail": "terminal not found"})

    broker = _broker(respond)
    assert (await _ask(broker, OPEN_PATH)).model_dump(exclude_unset=True) == folder
    with pytest.raises(SandboxManagerError) as missing:
        await broker.list_terminals("athr_one")
    assert (missing.value.status_code, missing.value.message) == (404, "terminal not found")


@pytest.mark.asyncio
async def test_git_metadata_uses_the_bounded_private_git_route() -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"available": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        client = SandboxManagerClient("http://manager.test", "token", client=http)
        for asked in (
            GitRequest(metadata=True, base_sha="a" * 40),
            GitRequest(metadata=True, changes_limit=0),
        ):
            await client.send(READ_GIT, asked, workspace_id="athr_one")

    assert requests[0].url.path == "/workspaces/athr_one/git"
    assert dict(requests[0].url.params) == {"metadata": "true", "base_sha": "a" * 40}
    assert dict(requests[1].url.params) == {"metadata": "true", "changes_limit": "0"}


@pytest.mark.asyncio
async def test_a_fenced_client_names_its_fence_on_every_workspace_request() -> None:
    seen: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get(START_FENCE_HEADER))
        return httpx.Response(200, json={"available": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        client = SandboxManagerClient("http://manager.test", "token", client=http)

        await _ask(client.with_start_seq(27), READ_GIT)
        await _ask(client, READ_GIT)

    # The shared client is left as it was: the fence belongs to one request.
    assert seen == ["27", None]
    assert client.with_start_seq(None) is client


@pytest.mark.asyncio
async def test_a_start_is_counted_by_the_first_request_that_may_start_the_container(
    monkeypatch,
) -> None:
    """A health check or a list of the terminals starts nothing.

    A later request names the fence already taken, but for a stream.
    """
    seen: list[tuple[str, str | None]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get(START_FENCE_HEADER)))
        # What the types of these answers need, together.
        return httpx.Response(200, json={"path": "", "kind": "directory", "available": True})

    def http() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    monkeypatch.setattr(sandbox_manager_client, "_stream_client", http)
    count_start = AsyncMock(side_effect=[27, 28])
    async with http() as pool:
        client = SandboxManagerClient("http://manager.test", "token", client=pool)

        fenced = client.with_start_fence(count_start)
        await fenced.require_reachable()
        await fenced.list_terminals("athr_one", profiling={"operation": "terminal.list"})
        count_start.assert_not_awaited()
        await _ask(fenced, OPEN_PATH, profiling={"operation": "files.list"})
        await fenced.delete_terminal("athr_one", "term_a")
        await (await fenced.stream_terminal("athr_one", "term_a", after=0)).aclose()
        archive = await client.with_start_fence(count_start).open_stream(
            DOWNLOAD_WORKSPACE, NoFields(), workspace_id="athr_one"
        )
        await archive.aclose()
        await _ask(client, READ_GIT)

    assert seen == [
        ("/health", None),
        ("/workspaces/athr_one/terminals", None),
        ("/workspaces/athr_one/files", "27"),
        ("/workspaces/athr_one/terminals/term_a", "27"),
        ("/workspaces/athr_one/terminals/term_a/stream", None),
        ("/workspaces/athr_one/archive", "28"),
        ("/workspaces/athr_one/git", None),
    ]


@pytest.mark.asyncio
async def test_a_shared_chat_failure_names_the_chat_sandbox_not_the_host_process():
    """The owner reads these words after a Fork or a kept sign-in fails."""

    def unreachable(request):
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(SandboxManagerError) as refused:
        await _broker(unreachable).shared_chat_sandbox_status("athr_origin")
    assert (refused.value.status_code, refused.value.message) == (
        503,
        "The chat's sandbox is not answering. Try again in a moment.",
    )

    broker = _broker(lambda request: httpx.Response(200, json=["not", "an", "object"]))
    with pytest.raises(SandboxManagerError) as unreadable:
        await broker.shared_chat_sandbox_status("athr_origin")
    assert (unreadable.value.status_code, unreadable.value.message) == (
        502,
        "The chat's sandbox gave an answer that could not be read. Try again.",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda manager: manager.shared_chat_sandbox_status("athr_one"),
        lambda manager: _ask(manager, READ_GIT),
        lambda manager: manager.require_reachable(),
        lambda manager: manager.health(),
        lambda manager: manager.list_sandboxes(),
    ],
    ids=["shared", "workspace", "require_reachable", "health", "inventory"],
)
async def test_a_manager_that_does_not_answer_is_named_for_the_log_only(call):
    def unreachable(request):
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(SandboxManagerError) as failure:
        await call(_broker(unreachable))

    assert failure.value.status_code == 503
    assert failure.value.log_reason.endswith(" ConnectError: connection refused")
    assert failure.value.log_reason not in f"{failure.value} {failure.value!r}"


@pytest.mark.asyncio
async def test_only_a_missing_answer_goes_without_its_traceback():
    def undecodable(request):
        raise httpx.DecodingError("a bug, not an outage", request=request)

    for answer in (undecodable, lambda _request: httpx.Response(500, json={"detail": "failed"})):
        with pytest.raises(SandboxManagerError) as failure:
            await _ask(_broker(answer), READ_GIT)
        assert failure.value.log_reason is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("required", "timeout"), [(True, ENVIRONMENT_PREPARATION_TIMEOUT_S), (False, 30)]
)
async def test_a_terminal_waits_for_the_environments_scripts_it_first_runs(
    monkeypatch, required, timeout
):
    sandbox_manager = SandboxManagerClient("http://sandbox_manager", "secret")
    request = AsyncMock(return_value={"id": "term_1"})
    monkeypatch.setattr(sandbox_manager, "require_reachable", AsyncMock())
    monkeypatch.setattr(sandbox_manager, "_request", request)
    environment = BoundEnvironment(binding_id="bound", setup_script="make" if required else "")
    assert environment.required is required

    await sandbox_manager.create_terminal("athr_1", rows=24, cols=80, environment=environment)

    assert request.await_args.kwargs["timeout"] == timeout


def test_a_git_read_outlasts_the_longest_time_limit_a_host_may_have():
    longest = HOST_SETTINGS_BY_KEY["workspace_command_timeout_s"].maximum
    assert (READ_GIT.timeout_s, READ_BASE_FILE.timeout_s) == (longest + 10, longest + 10)
