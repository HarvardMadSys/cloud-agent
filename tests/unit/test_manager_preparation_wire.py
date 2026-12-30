"""What the runner and the Sandbox Manager send each other before an agent starts.

The environment is prepared, and the owner's servers are given to the sandbox. Recorded byte for
byte, as ``test_manager_member_wire`` does for a member's steps. The control plane sends some of the
same requests, which ``test_manager_workspace_wire`` has.
"""

from __future__ import annotations

import json
import threading
import traceback
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.manager_wire import ManagerWire, client_over
from tests.support.workspace_manager import CHAT, WorkspaceManager, prepared

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_preparation import EnvironmentScriptFailed
from cloud_agent_host.environment.setup import SetupResult
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import MANAGER_STOPPING, SessionLeaseLost
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    PREPARE_ENVIRONMENT,
    EnvironmentPrepareRequest,
)
from cloud_agent_shared.contract.manager_terminals import TerminalCreateRequest
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.ssh_access import SshAccess

if TYPE_CHECKING:
    from collections.abc import Callable

ENVIRONMENT = BoundEnvironment(binding_id="bind", start_script="make serve")
_SENT_ENVIRONMENT = json.dumps(ENVIRONMENT.model_dump(mode="json"), separators=(",", ":"))
W = f"/workspaces/{CHAT}"


@pytest.fixture
def manager(tmp_path, monkeypatch) -> WorkspaceManager:
    return WorkspaceManager(tmp_path, monkeypatch)


@pytest.fixture
def wire(manager) -> ManagerWire:
    return ManagerWire(manager.app)


def _prepare(wire: ManagerWire, cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    return wire.client.prepare_environment(
        CHAT, ENVIRONMENT, activation_owner="lease", cancelled=cancelled
    )


def test_an_environment_is_prepared(manager, wire):
    assert _prepare(wire) == prepared("bind")

    ready, exchange = wire.exchanges
    assert (ready.method, ready.path, ready.body, ready.timeout_s) == ("GET", "/health", b"", 5.0)
    assert (exchange.method, exchange.path) == ("POST", f"{W}/environment/prepare")
    assert exchange.body.decode() == (
        f'{{"environment":{_SENT_ENVIRONMENT},"activation_owner":"lease"}}'
    )
    assert (exchange.sent_as, exchange.timeout_s) == ("application/json", 1050)
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert json.loads(exchange.answer) == prepared("bind")
    (_name, _chat, _binding, asked) = manager.supervisor.calls[-1]
    assert asked["activation_owner"] == "lease"


def test_a_preparation_is_cancelled(manager, wire):
    ended = threading.Event()
    asked = []

    def prepare(*_args: Any, **_asked: Any) -> dict[str, Any]:
        assert ended.wait(10)
        raise SandboxError("the script was ended")

    def cancel(thread_id: str, owner: str) -> None:
        asked.append((thread_id, owner))
        ended.set()

    manager.supervisor.prepare_environment = prepare
    manager.supervisor.cancel_environment = cancel

    with pytest.raises(SandboxManagerError):
        _prepare(wire, cancelled=lambda: True)

    assert asked == [(CHAT, "lease")]
    (cancelling,) = [one for one in wire.exchanges if one.path.startswith(f"{W}/environment/c")]
    assert (cancelling.method, cancelling.path) == (
        "POST",
        f"{W}/environment/cancel?activation_owner=lease",
    )
    assert (cancelling.body, cancelling.sent_as, cancelling.timeout_s) == (b"", None, 10)
    assert (cancelling.status, cancelling.answer) == (200, b'{"cancelled":true}')


SCRIPT_FAILED = EnvironmentScriptFailed(
    "start", SetupResult(ran=True, exit_code=2, detail=""), timeout_s=600, output="no rule to make"
)
_ROUTE = "POST /workspaces/{workspace_id}/environment/prepare"
#: What the runner learns of a preparation that failed: the status, the sentence, whether it is for
#: the chat's owner, and the headers besides the type.
READABLE = {"x-sandbox-owner-readable": "1", "x-refusal": "invalid"}
FAILURES: dict[str, tuple[Exception, int, str, dict[str, str]]] = {
    "a script that failed": (
        SCRIPT_FAILED,
        422,
        "Environment start failed (2): no rule to make",
        READABLE,
    ),
    "a lost lease": (
        SessionLeaseLost("the lease was lost"),
        500,
        f"sandbox manager failed unexpectedly (SessionLeaseLost in {_ROUTE})",
        {},
    ),
    "docker": (
        SandboxError("docker said no"),
        500,
        f"sandbox manager failed unexpectedly (SandboxError in {_ROUTE})",
        {},
    ),
}


@pytest.mark.parametrize("name", FAILURES)
def test_a_preparation_that_fails(manager, wire, name):
    failure, status, sentence, named = FAILURES[name]
    manager.supervisor.failure = failure

    with pytest.raises(SandboxManagerError) as refused:
        _prepare(wire)

    assert wire.last().status == status
    assert json.loads(wire.last().answer) == {"detail": sentence}
    assert wire.last().answered_as == {"content-type": "application/json", **named}
    assert (refused.value.status_code, refused.value.message) == (status, sentence)
    assert refused.value.owner_readable is bool(named)


def test_a_chat_without_a_workspace(manager, wire):
    manager.supervisor.threads.clear()

    for ask in (
        lambda: _prepare(wire),
        lambda: wire.client.sync_ssh_access(CHAT, SshAccess(revision=3)),
    ):
        with pytest.raises(SandboxManagerError) as refused:
            ask()
        assert (refused.value.status_code, refused.value.message) == (
            404,
            "shared chat workspace is not materialized",
        )
        assert not refused.value.owner_readable
        assert wire.last().answered_as == {
            "content-type": "application/json",
            "x-refusal": "workspace_missing",
        }


def test_a_preparation_whose_failure_has_no_sentence(manager, wire):
    """An answer of something between the two programs, which is no Sandbox Manager's."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={})
        return httpx.Response(502, text="<html>")

    client = client_over(answer)
    with pytest.raises(SandboxManagerError) as refused:
        client.prepare_environment(CHAT, ENVIRONMENT, activation_owner="lease")
    assert (refused.value.status_code, refused.value.message) == (
        502,
        "Environment preparation failed: HTTP 502 Bad Gateway",
    )
    with pytest.raises(SandboxManagerError) as refused:
        client.sync_ssh_access(CHAT, SshAccess(revision=3))
    assert (refused.value.status_code, refused.value.message) == (
        502,
        "SSH access could not be applied: HTTP 502 Bad Gateway",
    )


def test_a_preparation_that_no_manager_answers():
    """The turn reads which error of the transport it was."""

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={})
        raise httpx.ReadTimeout("no answer")

    with pytest.raises(httpx.ReadTimeout):
        client_over(refuse).prepare_environment(CHAT, ENVIRONMENT, activation_owner="lease")

    def stopping(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": MANAGER_STOPPING})

    with pytest.raises(httpx.HTTPStatusError):
        client_over(stopping).prepare_environment(CHAT, ENVIRONMENT, activation_owner="lease")


@pytest.mark.parametrize(
    ("call", "send", "wrong"),
    [
        (
            PREPARE_ENVIRONMENT,
            lambda runner: runner.prepare_environment(CHAT, ENVIRONMENT, activation_owner="lease"),
            ["container_id:string_type", "boot_id:missing", "steps:list_type"],
        ),
        (
            APPLY_SSH_ACCESS,
            lambda runner: runner.sync_ssh_access(CHAT, SshAccess(revision=3)),
            ["newest:missing", "running:missing"],
        ),
    ],
    ids=["preparation", "ssh"],
)
def test_the_log_says_which_fields_of_an_answer_were_wrong(call, send, wrong, caplog):
    """The error and its line name the fields, and quote nothing: a value can be a Secret."""
    prepared = {"binding_id": "aebd_one", "container_id": ["s3cret"], "steps": "s3cret"}

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={} if request.url.path == "/health" else prepared)

    with pytest.raises(SandboxManagerError) as refused:
        send(client_over(answer))

    assert (refused.value.status_code, refused.value.message) == (
        502,
        "sandbox manager returned invalid data",
    )
    (record,) = [entry for entry in caplog.records if entry.levelname == "ERROR"]
    assert record.event == "agent_sandbox_manager_answer_invalid"
    assert (record.call, record.wrong) == (f"{call.method} {call.path}", wrong)
    said = "".join(traceback.format_exception(refused.value))
    assert "s3cret" not in said + caplog.text + str(vars(record))


@pytest.mark.parametrize(
    "request_with_it",
    [
        EnvironmentPrepareRequest(environment=ENVIRONMENT),
        TerminalCreateRequest(rows=24, cols=80, environment=ENVIRONMENT),
    ],
    ids=lambda request: type(request).__name__,
)
def test_a_request_shows_nothing_of_its_environment(request_with_it):
    """Its variables can be Secrets."""
    assert "make serve" not in repr(request_with_it)


def test_servers_that_the_sandbox_does_not_take(manager, wire):
    def inspect(_name: str) -> Any:
        raise SandboxError("docker said no")

    manager.monkeypatch.setattr(manager.backend.manager, "inspect", inspect)

    with pytest.raises(SandboxManagerError) as refused:
        wire.client.sync_ssh_access(CHAT, SshAccess(revision=3))

    assert (refused.value.status_code, refused.value.message) == (503, "docker said no")
    assert not refused.value.owner_readable


def test_the_servers_of_a_member_are_given_to_its_sandbox(wire):
    access = SshAccess(revision=3)

    given = wire.client.sync_ssh_access(CHAT, access, starting=True)

    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == ("PUT", f"{W}/ssh-access")
    assert exchange.body == b'{"access":{"revision":3,"members":[]},"starting":true}'
    assert (exchange.sent_as, exchange.timeout_s) == ("application/json", 120)
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert exchange.answer == b'{"newest":false,"running":false}'
    assert given == {"newest": False, "running": False}
