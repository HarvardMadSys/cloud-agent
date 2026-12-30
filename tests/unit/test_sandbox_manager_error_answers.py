"""What every sandbox manager route answers when the call it makes fails."""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from tests.support.process_backend import ProcessBackend
from tests.support.sandbox_manager_stand_ins import (
    ArchiveController,
    SharedSupervisor,
    deliver_archive_policy,
)
from tests.unit.test_agent_sandbox_manager import _identity, _launch

from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.container.chat_sandbox_models import (
    RuntimeNotDownloaded,
    SandboxImageReplaced,
    SandboxRestoreFailed,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import (
    AgentChoiceRefused,
    ForkPointTooFar,
    ForkPointUnknown,
    NativeSessionGone,
)
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.manager_api.context import (
    FORK_FAILED,
    TERMINAL_UNAVAILABLE,
    WORKSPACE_UNAVAILABLE,
    supervisor_error,
)
from cloud_agent_host.runtimes import RuntimeEffortUnsupportedError
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import (
    CONFLICT_HEADER,
    OWNER_READABLE_HEADER,
    ActivationUnknown,
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_host.supervisor.workspace_copy import FilesNotCopied
from cloud_agent_host.workspace.retained_workspace import RetainedWorkspaceError
from cloud_agent_shared.contract import (
    manager_deletion,
    manager_environment,
    manager_files,
    manager_host,
    manager_members,
    manager_sessions,
    manager_start,
    manager_terminals,
)
from cloud_agent_shared.contract.call import REFUSAL_HEADER, Call
from cloud_agent_shared.contract.manager_start import SharedResidentLaunchConfig
from cloud_agent_shared.contract.manager_workspaces import TOO_LARGE, WORKSPACE_REFUSALS
from cloud_agent_shared.kept_logins import encode_login, login_digest
from cloud_agent_shared.subscriptions import subscription_vendor

if TYPE_CHECKING:
    from collections.abc import Mapping

_LONG = "x" * 400


def _busy_after_a_start() -> SessionBusy:
    error = SessionBusy("another turn is active")
    error.container_action = "created"
    return error


def _driver_error_with_models() -> DriverError:
    error = DriverError("the CLI did not start")
    error.listed_models = ("model-a", "model-b")
    return error


class Failure(NamedTuple):
    """One raised failure, and the answer of a route that translates it."""

    error: Any
    status: int
    detail: str
    headers: Mapping[str, str] = MappingProxyType({})
    #: Whether its text may quote Docker or the host, which no route an owner reads repeats.
    raw: bool = False


SANDBOX_FAILURES = {
    "sandbox": Failure(lambda: SandboxError(_LONG), 503, _LONG[:300], raw=True),
    "restore_failed": Failure(lambda: SandboxRestoreFailed(_LONG), 424, _LONG[:300], raw=True),
    "checkpoint_invalid": Failure(
        lambda: SandboxRestoreFailed(_LONG, checkpoint_valid=False),
        424,
        _LONG[:300],
        {"X-Checkpoint-Valid": "0"},
        raw=True,
    ),
    "checkpoint_read": Failure(
        lambda: SandboxRestoreFailed(_LONG, checkpoint_valid=True),
        424,
        _LONG[:300],
        {"X-Checkpoint-Valid": "1"},
        raw=True,
    ),
    "chat_lost": Failure(lambda: RetainedChatLost(_LONG), 410, _LONG),
    "busy": Failure(
        _busy_after_a_start,
        409,
        "another turn is active",
        {CONFLICT_HEADER: "busy", "X-Sandbox-Container-Action": "created"},
    ),
    "in_transition": Failure(
        lambda: SessionInTransition("a check runs"),
        409,
        "a check runs",
        {CONFLICT_HEADER: "transition"},
    ),
    "lease_lost": Failure(
        lambda: SessionLeaseLost("the lease is stale"),
        409,
        "the lease is stale",
        {CONFLICT_HEADER: "lease_lost"},
    ),
    "activation_unknown": Failure(
        ActivationUnknown,
        409,
        "shared member activation lease is stale",
        {CONFLICT_HEADER: "activation_unknown"},
    ),
}
VALUE_FAILURE = Failure(lambda: ValueError(_LONG), 422, _LONG, raw=True)
DRIVER_FAILURE = Failure(
    _driver_error_with_models,
    503,
    "the CLI did not start",
    {"X-Sandbox-Listed-Models": "model-a,model-b"},
    raw=True,
)

_SANDBOX = "sandbox"
_VALUE = "value"
_DRIVER = "driver"


class Route(NamedTuple):
    """One request, the call that fails while it is served, and what the route translates."""

    method: str
    path: str
    body: dict[str, object] | None
    fails: str
    translates: frozenset[str]
    #: Whether a workspace refusal keeps the status it carries.
    keeps_workspace_status: bool = False
    #: What replaces text that may quote Docker, on a route whose answer reaches an owner.
    hidden_as: str | None = None
    #: Whether the failing call is the admin deletion's service, not the supervisor's.
    deletion_service: bool = False


_MEMBER = "/shared-sandboxes/{thread_id}"
_WORKSPACE = "/workspaces/{workspace_id}"
_LEASE: dict[str, object] = {"token": "lease"}
_DELETION: dict[str, object] = {
    "request_id": "arch_1",
    "generation": 3,
    "expected_container_id": "container-shared",
    "archive_key": "key",
}
_STORED: dict[str, object] = {**_DELETION, "sha256": "a" * 64, "size_bytes": 1}
_INITIAL: dict[str, object] = {**_identity(), "token": "lease", "preparation_id": "ajob_1"}
_FORK: dict[str, object] = {
    **_identity(),
    "operation_id": "op1",
    "source_native_session_id": "native-source",
    "source_native_turn_no": 1,
    "target_thread_id": "athr_child",
    "target_slot_id": 1,
    "source_launch": _launch(),
    "target_launch": _launch(),
}

_ONLY_SANDBOX = frozenset({_SANDBOX})
_SANDBOX_VALUE = frozenset({_SANDBOX, _VALUE})
_SANDBOX_DRIVER = frozenset({_SANDBOX, _DRIVER})
_ALL_THREE = frozenset({_SANDBOX, _VALUE, _DRIVER})

ROUTES = (
    Route(
        "POST",
        f"{_MEMBER}/acquire",
        {**_identity(), "owner": "attempt:1", "activation_generation": 5},
        "acquire",
        _SANDBOX_VALUE,
    ),
    Route(
        "POST",
        f"{_MEMBER}/register",
        _identity(),
        "register_manifest",
        _SANDBOX_VALUE,
        hidden_as=WORKSPACE_UNAVAILABLE,
    ),
    Route("POST", f"{_MEMBER}/forget-installation", _LEASE, "forget_installation", _ONLY_SANDBOX),
    Route(
        "POST",
        f"{_MEMBER}/resident",
        {**_LEASE, "launch": _launch()},
        "ensure_resident",
        _ALL_THREE,
    ),
    Route("POST", f"{_MEMBER}/interrupt", _LEASE, "interrupt", _ONLY_SANDBOX),
    Route("POST", f"{_MEMBER}/stop-turn", {"owner": "attempt:1"}, "stop_turn", _SANDBOX_DRIVER),
    Route("POST", f"{_MEMBER}/sign-in-wait", _LEASE, "sign_in_wait", _ONLY_SANDBOX),
    Route(
        "POST",
        f"{_MEMBER}/input",
        {"owner": "attempt:1", "message_id": "m1", "text": "hi"},
        "inject_input",
        _ONLY_SANDBOX,
    ),
    Route(
        "GET", f"{_MEMBER}/questions?owner=attempt:1", None, "pending_questions", _SANDBOX_DRIVER
    ),
    Route(
        "POST",
        f"{_MEMBER}/questions",
        {"owner": "attempt:1", "request_id": "q1", "reject": True},
        "answer_question",
        _SANDBOX_DRIVER,
    ),
    Route("POST", f"{_MEMBER}/residency-lost", {"generation": 7}, "residency_lost", _ONLY_SANDBOX),
    Route(
        "POST",
        f"{_MEMBER}/settle",
        {**_LEASE, "job_id": "ajob_1", "context_status": "live"},
        "settle",
        _ALL_THREE,
    ),
    Route("POST", f"{_MEMBER}/kept-login", _LEASE, "kept_login", _SANDBOX_VALUE),
    Route(
        "POST",
        f"{_MEMBER}/new-sign-in",
        {"runtime_id": "claude-code", "slot_id": 0},
        "new_sign_in",
        _SANDBOX_VALUE,
        hidden_as=TERMINAL_UNAVAILABLE,
    ),
    Route("POST", f"{_MEMBER}/native-memories", _LEASE, "native_memories", _SANDBOX_VALUE),
    Route("POST", f"{_MEMBER}/abandon", _LEASE, "abandon", _ONLY_SANDBOX),
    Route("GET", _MEMBER, None, "status", _ONLY_SANDBOX),
    Route(
        "POST",
        f"{_MEMBER}/stop-idle",
        {"generation": 3, "activation_generation": 4},
        "stop_in_turn",
        _SANDBOX_VALUE,
    ),
    # Fork makes two calls, and either can fail.
    Route("POST", f"{_MEMBER}/fork", _FORK, "register_manifest", _ALL_THREE, hidden_as=FORK_FAILED),
    Route("POST", f"{_MEMBER}/fork", _FORK, "fork_native", _ALL_THREE, hidden_as=FORK_FAILED),
    Route("GET", "/sandboxes", None, "inventory", _ONLY_SANDBOX),
    Route("GET", "/sandboxes?thread_id=athr_source", None, "list_for_thread", _ONLY_SANDBOX),
    Route(
        "POST",
        f"{_MEMBER}/turn",
        {**_LEASE, "prompt": "hi", "model": "glm-5.1"},
        "start_turn",
        _ALL_THREE,
    ),
    Route(
        "POST",
        f"{_MEMBER}/archive-initial/status",
        _INITIAL,
        "capture_initial_archive",
        _SANDBOX_VALUE,
    ),
    Route(
        "POST",
        f"{_MEMBER}/archive-initial",
        {**_INITIAL, "base_sha": "a" * 40},
        "capture_initial_archive",
        _SANDBOX_VALUE,
    ),
    *(
        Route(
            "POST",
            f"{_MEMBER}/admin-delete/{step}",
            body,
            step,
            _SANDBOX_VALUE,
            deletion_service=True,
        )
        for step, body in (
            ("prepare", _DELETION),
            (
                "upload",
                {
                    **_STORED,
                    "upload_id": "upload-1",
                    "parts": [
                        {
                            "number": 1,
                            "url": "https://s3.invalid/object",
                            "headers": {"a": "1", "b": "2"},
                            "expires_in": 300,
                        }
                    ],
                },
            ),
            ("commit", _STORED),
            (
                "discard",
                {
                    "request_id": "arch_1",
                    "generation": 3,
                    "sandbox_id": "asbx_shared",
                    "expected_container_id": "container-shared",
                },
            ),
            ("abort", _DELETION),
        )
    ),
    # Three shared helpers: a workspace operation, a terminal's scope, and a keystroke's.
    Route(
        "GET",
        f"{_WORKSPACE}/files",
        None,
        "operation_opened",
        _SANDBOX_VALUE,
        keeps_workspace_status=True,
        hidden_as=WORKSPACE_UNAVAILABLE,
    ),
    Route(
        "GET",
        f"{_WORKSPACE}/terminals",
        None,
        "status",
        _ONLY_SANDBOX,
        hidden_as=TERMINAL_UNAVAILABLE,
    ),
    Route(
        "POST",
        f"{_WORKSPACE}/terminals/term_1/input",
        {"data": "YQ=="},
        "backend",
        _ONLY_SANDBOX,
        hidden_as=TERMINAL_UNAVAILABLE,
    ),
    Route(
        "POST",
        f"{_WORKSPACE}/terminals",
        {},
        "terminal_opened",
        _SANDBOX_VALUE,
        hidden_as=TERMINAL_UNAVAILABLE,
    ),
    Route(
        "PUT",
        f"{_WORKSPACE}/ssh-access",
        {"access": {"revision": 1}},
        "backend",
        _SANDBOX_VALUE,
        keeps_workspace_status=True,
    ),
)


#: One route for each set of failures ``supervised`` translates, for what it does alike on
#: every route, and each route that handles some of its failures in code of its own.
_ROUTES_OF_EACH_KIND = (
    *{route.translates: route for route in ROUTES if not route.keeps_workspace_status}.values(),
    *(
        route
        for route in ROUTES
        if route.keeps_workspace_status
        or route.fails == "acquire"
        or (route.method, route.path) == ("GET", f"{_WORKSPACE}/terminals")
    ),
)


#: The routes that answer a call of the shared contract.
_CALLS = {
    (value.method, value.path): value
    for module in (
        manager_deletion,
        manager_environment,
        manager_files,
        manager_host,
        manager_members,
        manager_sessions,
        manager_start,
        manager_terminals,
    )
    for value in vars(module).values()
    if isinstance(value, Call)
}
#: The code of each status that only one refusal of a supervisor has.
_CODES = {410: "gone", 422: "invalid", 424: "restore_failed", 503: "unavailable"}


def _route_id(route: Route) -> str:
    return f"{route.method} {route.path} {route.fails}"


async def _answer(monkeypatch: pytest.MonkeyPatch, route: Route, error: Exception) -> Any:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    archive = ArchiveController([])
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    failing = app.state.context.deletion_backup if route.deletion_service else supervisor
    path = route.path.format(thread_id="athr_source", workspace_id="athr_source")
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://sandbox_manager",
    ) as client:
        await deliver_archive_policy(client, "secret")
        monkeypatch.setattr(failing, route.fails, fail, raising=False)
        return await client.request(
            route.method, path, headers={"X-Agent-Workspace-Token": "secret"}, json=route.body
        )


def _assert_unexpected(response: Any, route: Route, error: str) -> None:
    assert OWNER_READABLE_HEADER not in response.headers
    template = route.path.partition("?")[0].replace("term_1", "{terminal_id}")
    assert response.status_code == 500
    assert response.json() == {
        "detail": f"sandbox manager failed unexpectedly ({error} in {route.method} {template})"
    }


def _headers_of(route: Route, failure: Failure) -> dict[str, str]:
    """What a refusal says beside its status: its code, once the route declares its refusals.

    A call has it in place of the older header.
    """
    path = route.path.partition("?")[0].replace("term_1", "{terminal_id}")
    call = _CALLS.get((route.method, path))
    refusals = call.refusals if call else ()
    if route.path.startswith(_WORKSPACE):
        refusals = WORKSPACE_REFUSALS
    kept = dict(failure.headers)
    code = kept.get(CONFLICT_HEADER) or _CODES[failure.status]
    if call:
        kept.pop(CONFLICT_HEADER, None)
    if "X-Sandbox-Listed-Models" in kept:
        code = "agent_not_started"
    declared = any((known.status, known.code) == (failure.status, code) for known in refusals)
    return {**kept, REFUSAL_HEADER: code} if declared else kept


def _assert_translated(response: Any, route: Route, failure: Failure) -> None:
    named = (
        "X-Checkpoint-Valid",
        CONFLICT_HEADER,
        "X-Sandbox-Container-Action",
        "X-Sandbox-Listed-Models",
        REFUSAL_HEADER,
    )
    assert response.status_code == failure.status
    hidden_as = route.hidden_as if failure.raw else None
    assert response.json() == {"detail": hidden_as or failure.detail}
    assert {name: response.headers[name] for name in named if name in response.headers} == (
        _headers_of(route, failure)
    )
    # What tells a turn's runner that the chat's owner may read the detail.
    assert response.headers.get(OWNER_READABLE_HEADER) == (None if failure.raw else "1")


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES, ids=_route_id)
async def test_every_route_answers_a_sandbox_failure_with_its_own_status(monkeypatch, route):
    for failure in SANDBOX_FAILURES.values():
        _assert_translated(await _answer(monkeypatch, route, failure.error()), route, failure)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES, ids=_route_id)
@pytest.mark.parametrize(
    ("kind", "failure"),
    [(_VALUE, VALUE_FAILURE), (_DRIVER, DRIVER_FAILURE)],
    ids=[_VALUE, _DRIVER],
)
async def test_only_the_routes_that_say_so_translate_a_refused_value_or_a_driver_failure(
    monkeypatch, route, kind, failure
):
    error = failure.error()
    response = await _answer(monkeypatch, route, error)
    if kind in route.translates:
        _assert_translated(response, route, failure)
    else:
        _assert_unexpected(response, route, type(error).__name__)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", _ROUTES_OF_EACH_KIND, ids=_route_id)
async def test_a_workspace_refusal_keeps_its_status_only_where_the_route_says_so(
    monkeypatch, route
):
    response = await _answer(monkeypatch, route, RetainedWorkspaceError(TOO_LARGE, "too large"))

    assert response.status_code == (413 if route.keeps_workspace_status else 503)
    assert response.json() == {"detail": "too large"}


@pytest.mark.asyncio
@pytest.mark.parametrize("route", _ROUTES_OF_EACH_KIND, ids=_route_id)
async def test_no_route_translates_an_answer_a_runtime_refusal_or_an_unknown_failure(
    monkeypatch, route
):
    answered = await _answer(
        monkeypatch, route, HTTPException(status_code=418, detail="answered", headers={"X-A": "1"})
    )
    assert (answered.status_code, answered.json()) == (418, {"detail": "answered"})
    assert answered.headers["X-A"] == "1"

    refused = await _answer(monkeypatch, route, RuntimeEffortUnsupportedError("no such effort"))
    assert (refused.status_code, refused.json()) == (422, {"detail": "no such effort"})
    assert refused.headers[OWNER_READABLE_HEADER] == "1"

    for error in (RuntimeError("private"), OSError("private")):
        _assert_unexpected(await _answer(monkeypatch, route, error), route, type(error).__name__)


_FORK_ROUTE = Route(
    "POST", f"{_MEMBER}/fork", _FORK, "fork_native", _ALL_THREE, hidden_as=FORK_FAILED
)


@pytest.mark.asyncio
async def test_a_fork_still_tells_the_owner_to_sign_in(monkeypatch, caplog):
    vendor = subscription_vendor("claude-code")
    assert vendor is not None
    error = SubscriptionSignInRequired(vendor)

    response = await _answer(monkeypatch, _FORK_ROUTE, error)

    assert (response.status_code, response.json()) == (503, {"detail": str(error)[:300]})
    assert not [r for r in caplog.records if getattr(r, "event", None) == "fork_request_failed"]


@pytest.mark.parametrize(
    ("error", "readable"),
    [
        (SandboxImageReplaced(), True),
        (RuntimeNotDownloaded("codex 1.2 is not downloaded on this host"), True),
        (AgentChoiceRefused("Muse offers no high thinking level for m"), True),
        (RetainedChatLost("the container is gone"), True),
        (NativeSessionGone("Muse Code no longer has this chat's session"), True),
        (SessionBusy("another turn is active"), True),
        (DriverError("stderr"), False),
        (SandboxError("docker"), False),
        (SandboxRestoreFailed("docker"), False),
        (ValueError("value"), False),
    ],
)
def test_an_answer_says_whether_its_text_is_written_for_the_owner(error, readable):
    answer = supervisor_error(error)

    assert ((answer.headers or {}).get(OWNER_READABLE_HEADER) == "1") is readable
    if readable:
        assert answer.detail == str(error), "the owner reads it whole"


def test_a_session_its_agent_no_longer_has_is_answered_as_a_lost_chat():
    gone = supervisor_error(NativeSessionGone("Muse Code no longer has this chat's session"))

    assert (
        gone.status_code == supervisor_error(RetainedChatLost("the container is gone")).status_code
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (ForkPointTooFar, "This chat is too long to fork at this message."),
        (ForkPointUnknown, "This chat cannot be forked at this message, because"),
        (lambda: FilesNotCopied("The disk is too full."), "The disk is too full."),
    ],
)
async def test_a_fork_tells_the_owner_why_its_message_is_not_found(monkeypatch, failure, said):
    response = await _answer(monkeypatch, _FORK_ROUTE, failure())

    assert response.status_code == 503
    assert response.json()["detail"].startswith(said)


@pytest.mark.asyncio
async def test_a_fork_still_hides_what_an_agent_said_of_the_owners_choice(monkeypatch):
    response = await _answer(monkeypatch, _FORK_ROUTE, AgentChoiceRefused("refused the model: x"))

    assert response.json() == {"detail": FORK_FAILED}
    assert OWNER_READABLE_HEADER not in response.headers


def test_a_launchs_secrets_include_its_local_token_and_each_token_of_a_kept_login():
    token = "kept-login-access-token-0123456789"
    login = f'{{"accessToken": "{token}"}}'.encode()
    kept = {
        "runtime": "codex",
        "state": "kept",
        "content": encode_login(login),
        "digest": login_digest(login),
    }
    launch = SharedResidentLaunchConfig.model_validate(
        {**_launch(), "inference_local_token": "ab" * 32, "kept_login": kept}
    )

    assert {token, encode_login(login), "ab" * 32, "provider-key"} <= set(launch.secrets().values())


@pytest.mark.asyncio
async def test_a_forks_hidden_cause_is_logged_without_the_launchs_secrets(monkeypatch, caplog):
    launch = {
        **_launch(),
        "github_credential": "github-token-1",
        "mcp_credential": "mcp-token-22",
        "environment": {
            "binding_id": "bound",
            "variables": [{"name": "TOKEN", "value": "saved-value-3"}],
        },
        "sandbox_mcp_servers": [
            {
                "alias": "notes",
                "command": "npx",
                "env": {"KEY": "secret://KEY"},
                "secret_env": {"KEY": "server-value-4"},
            }
        ],
    }
    route = _FORK_ROUTE._replace(body={**_FORK, "target_launch": launch})
    said = "provider-key github-token-1 mcp-token-22 saved-value-3 server-value-4"

    response = await _answer(monkeypatch, route, DriverError(f"stderr: {said}"))

    assert (response.status_code, response.json()) == (503, {"detail": FORK_FAILED})
    (record,) = [r for r in caplog.records if getattr(r, "event", None) == "fork_request_failed"]
    assert record.getMessage() == (
        "fork request failed: DriverError: 'stderr: [secret:credential] "
        "[secret:github_credential] [secret:mcp_credential] [secret:TOKEN] [secret:KEY]'"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES, ids=_route_id)
async def test_every_route_refuses_before_the_archive_policy_arrives(monkeypatch, route):
    called: list[str] = []
    archive = ArchiveController([])
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    failing = app.state.context.deletion_backup if route.deletion_service else supervisor
    monkeypatch.setattr(
        failing, route.fails, lambda *_args, **_kwargs: called.append(route.fails), raising=False
    )
    path = route.path.format(thread_id="athr_source", workspace_id="athr_source")
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://sandbox_manager",
    ) as client:
        response = await client.request(
            route.method, path, headers={"X-Agent-Workspace-Token": "secret"}, json=route.body
        )

    assert response.status_code == 503
    assert response.json() == {"detail": "sandbox archive policy has not been confirmed"}
    assert called == []
