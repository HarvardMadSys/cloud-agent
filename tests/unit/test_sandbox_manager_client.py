"""Focused request-contract tests for the private Sandbox Manager client."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any
from unittest import mock

import httpx
import pytest
from tests.support.sandbox_manager_stand_ins import session_descriptor

from cloud_agent_host import sandbox_manager_client
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
    sandbox_manager_from_env,
)
from cloud_agent_host.service import attempt_lease
from cloud_agent_host.session_lifecycle import (
    ARCHIVE_OPERATION_TIMEOUT_S,
    LOADING_ACQUIRE_TIMEOUT_S,
)
from cloud_agent_shared.contract.manager_members import SETTLE, SettledSession, SharedSettleRequest
from cloud_agent_shared.ssh_access import SshAccess


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_origin",
        sandbox_id="asbx_shared",
        generation=3,
        runtime_id="claude-code",
        runtime_version="2.1.220",
        sandbox_image_digest="sha256:image",
        resident_slot_capacity=8,
        memory_limit="6g",
        cpu_limit="3",
        disk_limit_mib=16384,
        stop_timeout_s=20,
    )


def _client(handler) -> SandboxManagerClient:
    """The client as the host builds it, over a transport that calls ``handler``."""
    build = sandbox_manager_client.SharedClient

    def over_handler(**kwargs: Any) -> httpx.Client:
        return build(transport=httpx.MockTransport(handler), **kwargs)

    with mock.patch.object(sandbox_manager_client, "SharedClient", over_handler):
        return SandboxManagerClient("http://sandbox_manager", "sandbox-manager-secret", timeout=5.0)


def test_the_host_lets_an_idle_connection_go_before_the_sandbox_manager_does(monkeypatch):
    """uvicorn closes an idle connection after its keep-alive timeout."""
    import uvicorn

    built: list[dict[str, Any]] = []
    build = sandbox_manager_client.SharedClient

    def recorded(**kwargs: Any) -> httpx.Client:
        built.append(kwargs)
        return build(**kwargs)

    monkeypatch.setattr(sandbox_manager_client, "SharedClient", recorded)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", "http://sandbox_manager")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "sandbox-manager-secret")
    sandbox_manager_from_env(timeout=10.0).close()

    server_idle_s = uvicorn.Config(
        app="cloud_agent_host.sandbox_manager:create_app"
    ).timeout_keep_alive
    (kwargs,) = built
    keepalive = kwargs["limits"].keepalive_expiry
    assert keepalive is not None
    assert keepalive < server_idle_s
    assert kwargs["timeout"] == 10.0
    assert kwargs["headers"] == {"X-Agent-Workspace-Token": "sandbox-manager-secret"}


_SSH_ACCESS = SshAccess(revision=7)

#: What a sandbox manager answers to the requests that read more than an ``ok``.
_ANSWERS: dict[str, dict[str, Any]] = {
    "/profiling-policy": {
        "revision": 7,
        "run_id": None,
        "applied_at": None,
        "accepted": True,
        "changed": True,
    },
    "/host-settings": {"applied": {}, "local": {}},
    "/sandbox-archive-settings": {
        "configured": True,
        "enabled": False,
        "running": False,
        "applied_revision": 7,
    },
    "/sandboxes": {"sandboxes": []},
    "/environment-snapshots/images": {"snapshot_ids": []},
    "/workspaces/athr/request/ssh-access": {"newest": True, "running": True},
}

_ORDINARY_REQUESTS = [
    pytest.param(
        lambda client: client.interrupt_shared("athr/request", token="lease-token"),
        "shared Session Supervisor is unavailable",
        "shared Session Supervisor returned invalid data",
        "POST",
        b"/shared-sandboxes/athr%2Frequest/interrupt",
        180,
        id="shared-lifecycle",
    ),
    pytest.param(
        lambda client: client.apply_profiling_policy({"revision": 7}),
        "sandbox manager is unavailable",
        "sandbox manager returned invalid data",
        "POST",
        b"/profiling-policy",
        180,
        id="profiling-policy",
    ),
    pytest.param(
        lambda client: client.apply_host_settings({"terminal_max_sessions": 16}),
        "sandbox manager is unavailable",
        "sandbox manager returned invalid data",
        "POST",
        b"/host-settings",
        5.0,
        id="host-settings",
    ),
    pytest.param(
        lambda client: client.apply_sandbox_archive_settings({"enabled": True}),
        "sandbox manager is unavailable",
        "sandbox manager returned invalid data",
        "POST",
        b"/sandbox-archive-settings",
        5.0,
        id="archive-settings",
    ),
    pytest.param(
        lambda client: client.list(),
        "chat Session Supervisor is unavailable",
        "chat Session Supervisor returned invalid data",
        "GET",
        b"/sandboxes",
        10,
        id="inventory",
    ),
    pytest.param(
        lambda client: client.environment_snapshot_images(),
        "sandbox manager is unavailable",
        "sandbox manager returned invalid data",
        "POST",
        b"/environment-snapshots/images",
        150.0,
        id="manager-post",
    ),
    pytest.param(
        lambda client: client.sync_ssh_access("athr/request", _SSH_ACCESS, starting=True),
        "sandbox manager is unavailable",
        "sandbox manager returned invalid data",
        "PUT",
        b"/workspaces/athr%2Frequest/ssh-access",
        120.0,
        id="ssh-access",
    ),
]


def _refused_acquire(
    failure: httpx.TransportError, **loads: Any
) -> tuple[dict[str, float], SandboxManagerError]:
    """The timeouts of an acquire that ends in ``failure``, and what its caller gets."""
    seen: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        raise failure

    client = _client(handler)
    try:
        with pytest.raises(SandboxManagerError) as raised:
            client.acquire_shared(
                _spec(),
                thread_id="athr_origin",
                activation_generation=1,
                owner="attempt:1",
                has_settled_context=False,
                members=[],
                **loads,
            )
    finally:
        client.close()
    [timeouts] = seen
    return timeouts, raised.value


@pytest.mark.parametrize(
    ("loads", "waited"),
    [
        ({}, 180.0),
        ({"restore": {"checkpoint_id": "c" * 32}}, LOADING_ACQUIRE_TIMEOUT_S),
        ({"environment_snapshot": {"snapshot_id": "s" * 32}}, LOADING_ACQUIRE_TIMEOUT_S),
    ],
)
def test_an_acquire_that_loads_an_archive_outwaits_the_hosts_own_deadline(loads, waited):
    timeouts, raised = _refused_acquire(httpx.ReadTimeout("timed out"), **loads)

    assert (timeouts["read"], raised.timed_out) == (waited, True)
    assert LOADING_ACQUIRE_TIMEOUT_S > ARCHIVE_OPERATION_TIMEOUT_S


@pytest.mark.parametrize(
    ("failure", "carried_out", "not_begun"),
    [
        (httpx.ReadTimeout("timed out"), True, False),
        (httpx.WriteTimeout("timed out"), True, False),
        (httpx.RemoteProtocolError("disconnected"), False, False),
        (httpx.ConnectTimeout("timed out"), False, True),
        (httpx.PoolTimeout("timed out"), False, False),
        (httpx.ConnectError("refused"), False, True),
    ],
)
def test_only_a_request_that_was_sent_may_have_been_carried_out(failure, carried_out, not_begun):
    timeouts, raised = _refused_acquire(failure, restore={"checkpoint_id": "c" * 32})

    assert (raised.status_code, raised.timed_out) == (503, carried_out)
    # Only where the manager was not reached is it certain that it did nothing.
    assert raised.not_begun is not_begun
    # A sandbox manager that is not there is not waited for as long as its answer.
    assert timeouts["connect"] == timeouts["pool"] == 10.0


def test_initial_archive_sends_the_exact_sandbox_identity_with_a_long_timeout():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"enabled": True, "stored": True})

    members = [{"thread_id": "athr_origin", "resident_slot_id": 0}]
    client = _client(handler)
    try:
        answer = client.capture_initial_archive(
            _spec(),
            thread_id="athr/current",
            token="lease-token",
            members=members,
            expected_container_id="container-shared",
            preparation_id="ajob_initial",
            base_sha="b" * 40,
        )
    finally:
        client.close()

    [request] = seen
    assert request.method == "POST"
    assert request.url.raw_path == b"/shared-sandboxes/athr%2Fcurrent/archive-initial"
    assert request.headers["X-Agent-Workspace-Token"] == "sandbox-manager-secret"
    assert request.extensions["timeout"] == {
        "connect": 900.0,
        "read": 900.0,
        "write": 900.0,
        "pool": 900.0,
    }
    assert json.loads(request.content) == {
        "sandbox_id": "asbx_shared",
        "generation": 3,
        "origin_thread_id": "athr_origin",
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "sandbox_image_digest": "sha256:image",
        "expected_container_id": "container-shared",
        "resident_slot_capacity": 8,
        "memory_limit": "6g",
        "cpu_limit": "3",
        "disk_limit_mib": 16384,
        "stop_timeout_s": 20,
        "members": members,
        "token": "lease-token",
        "preparation_id": "ajob_initial",
        "base_sha": "b" * 40,
        # Asked for; a sandbox manager without deferral ignores the field.
    }
    assert answer == {"enabled": True, "stored": True}


def test_initial_archive_preserves_a_sandbox_manager_refusal():
    client = _client(
        lambda _request: httpx.Response(409, json={"detail": "initial archive is too late"})
    )
    try:
        with pytest.raises(SandboxManagerError) as raised:
            client.capture_initial_archive(
                _spec(),
                thread_id="athr_origin",
                token="lease-token",
                members=[],
                expected_container_id="container-shared",
                preparation_id="ajob_initial",
                base_sha="b" * 40,
            )
    finally:
        client.close()

    assert raised.value.status_code == 409
    assert str(raised.value) == "initial archive is too late"


def test_initial_archive_status_runs_before_reset_with_the_exact_identity():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "enabled": True,
                "prepared": True,
                "stored": True,
                "base_sha": "b" * 40,
            },
        )

    members = [{"thread_id": "athr_origin", "resident_slot_id": 0}]
    client = _client(handler)
    try:
        answer = client.initial_archive_status(
            _spec(),
            thread_id="athr/current",
            token="lease-token",
            members=members,
            expected_container_id="container-shared",
            preparation_id="ajob_initial",
        )
    finally:
        client.close()

    [request] = seen
    assert request.url.raw_path == b"/shared-sandboxes/athr%2Fcurrent/archive-initial/status"
    payload = json.loads(request.content)
    assert payload == {
        "sandbox_id": "asbx_shared",
        "generation": 3,
        "origin_thread_id": "athr_origin",
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "sandbox_image_digest": "sha256:image",
        "expected_container_id": "container-shared",
        "resident_slot_capacity": 8,
        "memory_limit": "6g",
        "cpu_limit": "3",
        "disk_limit_mib": 16384,
        "stop_timeout_s": 20,
        "members": members,
        "token": "lease-token",
        "preparation_id": "ajob_initial",
    }
    assert request.extensions["timeout"]["read"] == 900.0
    assert answer["base_sha"] == "b" * 40


def test_clean_stop_allows_time_for_synchronous_final_archive():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=asdict(session_descriptor()))

    client = _client(handler)
    try:
        client.stop_shared_idle(
            "athr/current",
            generation=3,
            activation_generation=7,
            reason="idle",
            member_activation_generations=None,
        )
    finally:
        client.close()

    [request] = seen
    assert request.url.raw_path == b"/shared-sandboxes/athr%2Fcurrent/stop-idle"
    assert json.loads(request.content) == {
        "generation": 3,
        "activation_generation": 7,
        "reason": "idle",
        "member_activation_generations": None,
    }
    assert request.extensions["timeout"] == {
        "connect": 1800.0,
        "read": 1800.0,
        "write": 1800.0,
        "pool": 1800.0,
    }


@pytest.mark.parametrize(
    ("call", "unavailable", "invalid", "method", "raw_path", "read_timeout"),
    _ORDINARY_REQUESTS,
)
def test_ordinary_requests_preserve_method_path_and_timeout(
    call,
    unavailable: str,
    invalid: str,
    method: str,
    raw_path: bytes,
    read_timeout: float,
):
    del unavailable, invalid
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_ANSWERS.get(request.url.path, {"ok": True}))

    client = _client(handler)
    try:
        call(client)
    finally:
        client.close()

    [request] = seen
    assert request.method == method
    assert request.url.raw_path == raw_path
    assert request.extensions["timeout"]["read"] == read_timeout


@pytest.mark.parametrize(
    ("call", "unavailable", "invalid", "method", "raw_path", "read_timeout"),
    _ORDINARY_REQUESTS,
)
def test_ordinary_requests_normalize_transport_failures(
    call,
    unavailable: str,
    invalid: str,
    method: str,
    raw_path: bytes,
    read_timeout: float,
):
    del invalid, method, raw_path, read_timeout

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    client = _client(handler)
    try:
        with pytest.raises(SandboxManagerError) as raised:
            call(client)
    finally:
        client.close()

    assert raised.value.status_code == 503
    assert str(raised.value) == unavailable
    assert isinstance(raised.value.__cause__, httpx.ConnectError)


@pytest.mark.parametrize(
    ("call", "unavailable", "invalid", "method", "raw_path", "read_timeout"),
    _ORDINARY_REQUESTS,
)
@pytest.mark.parametrize(
    ("body", "malformed"),
    [
        pytest.param(b"{", True, id="malformed-json"),
        pytest.param(b"[]", False, id="non-object-json"),
    ],
)
def test_ordinary_success_requires_a_json_object(
    call,
    unavailable: str,
    invalid: str,
    method: str,
    raw_path: bytes,
    read_timeout: float,
    body: bytes,
    malformed: bool,
):
    del unavailable, method, raw_path, read_timeout
    client = _client(
        lambda _request: httpx.Response(
            200,
            content=body,
            headers={"content-type": "application/json"},
        )
    )
    try:
        with pytest.raises(SandboxManagerError) as raised:
            call(client)
    finally:
        client.close()

    assert raised.value.status_code == 502
    assert str(raised.value) == invalid
    if malformed:
        assert isinstance(raised.value.__cause__, ValueError)
    else:
        assert raised.value.__cause__ is None


@pytest.mark.parametrize(
    ("call", "response", "expected"),
    [
        pytest.param(
            lambda client: client.apply_profiling_policy({"revision": 7}),
            httpx.Response(422, text="not JSON"),
            ("sandbox manager rejected the profiling policy: HTTP 422 Unprocessable Entity"),
            id="plain-text",
        ),
        pytest.param(
            lambda client: client.apply_sandbox_archive_settings({"enabled": True}),
            httpx.Response(
                422,
                json={
                    "detail": [
                        {
                            "loc": ["body", "settings", "credential"],
                            "msg": "String should have at most 8 characters",
                            "input": "super-secret",
                        }
                    ]
                },
            ),
            (
                "sandbox manager rejected sandbox archive settings: "
                "HTTP 422 Unprocessable Entity "
                "(settings.credential: String should have at most 8 characters)"
            ),
            id="validation-list",
        ),
        pytest.param(
            lambda client: client.apply_host_settings({"terminal_max_sessions": 16}),
            httpx.Response(409, json={"detail": "runtime settings revision is stale"}),
            "runtime settings revision is stale",
            id="string-detail",
        ),
    ],
)
def test_ordinary_refusals_use_the_existing_detail_policy(call, response, expected: str):
    client = _client(lambda _request: response)
    try:
        with pytest.raises(SandboxManagerError) as raised:
            call(client)
    finally:
        client.close()

    assert raised.value.status_code == response.status_code
    assert str(raised.value) == expected
    assert "super-secret" not in str(raised.value)


@pytest.mark.parametrize(
    ("call", "body", "expected"),
    [
        pytest.param(
            lambda client: client.list(),
            {"sandboxes": [{}, "not-an-object"]},
            "chat Session Supervisor returned invalid data",
            id="inventory-rows",
        ),
        pytest.param(
            lambda client: client.environment_snapshot_images(),
            {"snapshot_ids": "not-a-list"},
            "sandbox manager returned invalid data",
            id="snapshot-image-ids",
        ),
    ],
)
def test_endpoint_specific_fields_remain_validated_after_object_decoding(call, body, expected: str):
    client = _client(lambda _request: httpx.Response(200, json=body))
    try:
        with pytest.raises(SandboxManagerError) as raised:
            call(client)
    finally:
        client.close()

    assert raised.value.status_code == 502
    assert str(raised.value) == expected


@pytest.mark.parametrize(
    ("answer", "settled"),
    [
        ({"native_session_id": "native-1", "generation": "wrong"}, True),
        ({"native_session_id": None}, True),
        ({"native_session_id": 5, "generation": 1}, False),
        ({"generation": 1}, False),
    ],
)
def test_a_settlement_needs_only_the_session_of_its_answer(monkeypatch, answer, settled):
    """The manager settled the turn, so another field must not make it a failure."""
    monkeypatch.setattr(attempt_lease.time, "sleep", lambda _seconds: None)
    asked = []
    client = _client(lambda request: asked.append(request) or httpx.Response(200, json=answer))

    def settle() -> dict[str, Any]:
        return attempt_lease._retry_lifecycle_receipt(
            "settle",
            "ajob_source",
            client,
            SETTLE,
            "athr_source",
            SharedSettleRequest(token="lease", job_id="ajob_source", context_status="new"),
            heart=mock.Mock(lease_lost=False),
            reading=SettledSession,
        )

    with client._client:
        if settled:
            assert settle() == {"native_session_id": answer["native_session_id"]}
        else:
            with pytest.raises(SandboxManagerError, match="invalid data"):
                settle()

    assert len(asked) == (1 if settled else 3)


def test_a_crash_an_older_sandbox_manager_answers_as_plain_text_still_names_the_call():
    """A sandbox manager without the JSON answer, mid-rollout, still yields a findable error."""
    client = _client(lambda _request: httpx.Response(500, text="Internal Server Error"))
    settled = SharedSettleRequest(token="lease", job_id="ajob_source", context_status="new")
    try:
        with pytest.raises(SandboxManagerError) as raised:
            client.send_step(SETTLE, "athr_source", settled)
    finally:
        client.close()

    assert raised.value.status_code == 500
    assert str(raised.value) == (
        "shared Session Supervisor rejected the lifecycle transition (settle): "
        "HTTP 500 Internal Server Error"
    )
