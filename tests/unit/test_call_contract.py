"""Every call declared in ``cloud_agent_shared.contract`` has the two sides it was declared for.

A call added there without a route or without a sender fails here, as does a route or a request that
differs from what the call says.
"""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import importlib
import inspect
import json
import pkgutil
import subprocess
import sys
import traceback
import warnings
from types import CodeType, SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any
from unittest.mock import Mock

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Query
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from tests.support.control_plane_calls import SENT as SENT_BY_THE_CONTROL_PLANE
from tests.support.host_calls import app_of
from tests.support.manager_pushes import ARCHIVE_POLICY, PROFILING_POLICY, list_everything
from tests.support.manager_snapshots import CAPTURE, DELETIONS, SnapshotController, snapshot_manager
from tests.support.manager_starts import LAUNCH, MEMBER, SPEC
from tests.support.manager_turns import LINE_S, TurnSupervisor, relay
from tests.support.manager_wire import ManagerWire, client_over
from tests.support.process_state import forget_applied_profiling_policy

from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_checkpoints import SandboxCheckpointCapture
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import UnreadableSandbox
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.manager_api.routing import bind, served_call, serves, streams
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
    SharedTurnStream,
)
from cloud_agent_host.session_lifecycle import CONFLICT_HEADER
from cloud_agent_host.supervisor.shared_session_state import (
    SharedSessionDescriptor,
    SharedSessionLease,
)
from cloud_agent_shared import contract
from cloud_agent_shared.contract.call import (
    CONFLICT,
    NOT_FOUND,
    REFUSAL_HEADER,
    UNAVAILABLE,
    Bytes,
    Call,
    Done,
    Lines,
    NoFields,
    Refusal,
)
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    CANCEL_PREPARATION,
    PREPARE_ENVIRONMENT,
)
from cloud_agent_shared.contract.manager_files import (
    DOWNLOAD_WORKSPACE,
    OPEN_PATH,
    SAVE_FILE,
    FileView,
    FileWriteRequest,
    WorkspacePathRequest,
)
from cloud_agent_shared.contract.manager_host import (
    APPLY_ARCHIVE_SETTINGS,
    APPLY_HOST_SETTINGS,
    APPLY_PROFILING_POLICY,
    CONFIRM_INCIDENTS,
    READ_INVENTORY,
    ArchiveStatus,
    ListedMember,
    UnreadableContainer,
)
from cloud_agent_shared.contract.manager_members import (
    ABANDON,
    CONFLICTS,
    FORGET_INSTALLATION,
    INTERRUPT,
    KEPT_LOGIN,
    NATIVE_MEMORIES,
    POINT_BEFORE_RUN,
    REQUIRE_UNMADE,
    RESIDENCY_LOST,
    RESUME_UNDER_LEASE,
    SETTLE,
    SIGN_IN_WAIT,
    STOP_IDLE,
    SUSPEND_UNDER_LEASE,
    ContainerChange,
    MemberState,
    SharedSettleRequest,
    SharedSuspensionRequest,
)
from cloud_agent_shared.contract.manager_snapshots import (
    CAPTURE_SNAPSHOT,
    DELETE_SNAPSHOTS,
    SNAPSHOT_IMAGES,
    EnvironmentSnapshotImages,
    EnvironmentSnapshotReceipt,
)
from cloud_agent_shared.contract.manager_start import (
    ACQUIRE,
    OPEN_RESIDENT,
    RUN_TURN,
    SIGN_IN_REQUIRED,
    CheckpointRead,
    MemberLease,
    ModelsListed,
    SharedResidentLaunchConfig,
    SharedTurnRequest,
    SignInNeeded,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy
from cloud_agent_shared.sandbox_manager_wire import MEMBER_FIELDS, SharedMember
from cloud_agent_shared.ssh_access import SshAccess

if TYPE_CHECKING:
    from collections.abc import Callable

#: The modules of the contract, the one that says what a call is included.
MODULES = sorted(module.name for module in pkgutil.iter_modules(contract.__path__))


def _declared() -> dict[str, Call[Any, Any]]:
    """Every call of the contract, by the name it was declared under."""
    found: dict[str, Call[Any, Any]] = {}
    for module in MODULES:
        for name, value in vars(importlib.import_module(f"{contract.__name__}.{module}")).items():
            if isinstance(value, Call):
                assert name not in found, f"two modules declare {name}"
                found[name] = value
    return found


CALLS = _declared()


def _run_turn(client: SandboxManagerClient) -> Any:
    """What the runner makes of a turn's lines, besides the last one, which it keeps whole."""
    relayed = relay(client)
    return relayed.outcome._replace(result_frame=None), relayed.events


#: How the runner makes each call: the request a manager with a :class:`SnapshotController` grants.
SENT: dict[Call[Any, Any], Callable[[SandboxManagerClient], Any]] = {
    CAPTURE_SNAPSHOT: lambda client: client.capture_environment_snapshot(**CAPTURE),
    SNAPSHOT_IMAGES: lambda client: client.environment_snapshot_images(),
    DELETE_SNAPSHOTS: lambda client: client.delete_environment_snapshots(DELETIONS),
    SETTLE: lambda client: client.send_step(
        SETTLE,
        "athr_source",
        SharedSettleRequest(token="lease", job_id="ajob_1", context_status="live"),
    ),
    ABANDON: lambda client: client.abandon_shared("athr_source", token="lease", lost=False),
    SUSPEND_UNDER_LEASE: lambda client: client.send_step(
        SUSPEND_UNDER_LEASE, "athr_source", SharedSuspensionRequest(token="lease", job_id="ajob_1")
    ),
    RESUME_UNDER_LEASE: lambda client: client.send_step(
        RESUME_UNDER_LEASE, "athr_source", SharedSuspensionRequest(token="lease", job_id="ajob_1")
    ),
    INTERRUPT: lambda client: client.interrupt_shared("athr_source", token="lease"),
    SIGN_IN_WAIT: lambda client: client.sign_in_wait("athr_source", token="lease"),
    FORGET_INSTALLATION: lambda client: client.forget_installation("athr_source", token="lease"),
    POINT_BEFORE_RUN: lambda client: client.restore_point(
        "athr_source",
        token="lease",
        changed=False,
        most_points=20,
        asked_until=9,
        unanswered=False,
    ),
    KEPT_LOGIN: lambda client: client.capture_kept_login("athr_source", token="lease"),
    NATIVE_MEMORIES: lambda client: client.capture_native_memories("athr_source", token="lease"),
    RESIDENCY_LOST: lambda client: client.shared_residency_lost("athr_source", generation=7),
    STOP_IDLE: lambda client: client.stop_shared_idle(
        "athr_source",
        generation=3,
        activation_generation=4,
        reason="idle",
        member_activation_generations=None,
    ),
    REQUIRE_UNMADE: lambda client: client.require_unmade_sandbox(
        "athr_source", sandbox_id="asbx_new"
    ),
    APPLY_PROFILING_POLICY: lambda client: client.apply_profiling_policy(PROFILING_POLICY),
    APPLY_HOST_SETTINGS: lambda client: client.apply_host_settings({"terminal_max_sessions": 9}),
    APPLY_ARCHIVE_SETTINGS: lambda client: client.apply_sandbox_archive_settings(ARCHIVE_POLICY),
    CONFIRM_INCIDENTS: lambda client: client.confirm_incidents({"asbx_1": ["incident-1"]}),
    READ_INVENTORY: lambda client: client.list(),
    ACQUIRE: lambda client: client.acquire_shared(
        SPEC,
        thread_id="athr_source",
        activation_generation=4,
        owner="attempt:1",
        has_settled_context=True,
        members=[MEMBER],
    ),
    OPEN_RESIDENT: lambda client: client.ensure_shared_resident(
        "athr_source", token="lease", launch=LAUNCH
    ),
    RUN_TURN: _run_turn,
    APPLY_SSH_ACCESS: lambda client: client.sync_ssh_access("athr_source", SshAccess(revision=3)),
}

#: A value for each name that a path of the contract has.
PATH_VALUES = {"thread_id": "athr_source", "workspace_id": "athr_source"}

#: What the runner sends again today when an answer did not come, or each time it looks.
REPEATED = {
    SNAPSHOT_IMAGES,
    DELETE_SNAPSHOTS,
    SETTLE,
    INTERRUPT,
    SIGN_IN_WAIT,
    RESIDENCY_LOST,
    STOP_IDLE,
    REQUIRE_UNMADE,
    APPLY_PROFILING_POLICY,
    APPLY_HOST_SETTINGS,
    APPLY_ARCHIVE_SETTINGS,
    CONFIRM_INCIDENTS,
    READ_INVENTORY,
}

every_call = pytest.mark.parametrize("call", CALLS.values(), ids=CALLS.keys())
#: ``tests/unit/test_control_plane_calls.py`` has the same tests for those of the control plane.
every_call_of_a_runner = pytest.mark.parametrize(
    "call", SENT, ids=[name for sent in SENT for name, call in CALLS.items() if call is sent]
)


class _EndedTurns(TurnSupervisor):
    """A supervisor whose turn has nothing more to say, so that its stream ends by itself.

    The chat's sandbox does not run.
    """

    def __init__(self, **stand_ins: Any) -> None:
        super().__init__(**stand_ins)
        self.turn.end()

    def owns(self, thread_id: str) -> bool:
        return thread_id == "athr_source"

    def backend(self, _thread_id: str) -> Any:
        return Mock(manager=Mock(inspect=Mock(return_value=None)))


def _objects(call: Call[Any, Any], answer: bytes) -> list[bytes]:
    """The JSON objects that ``answer`` consists of: one, or one in each line."""
    return answer.splitlines() if call.answer is Lines else [answer]


@pytest.fixture
def controller() -> SnapshotController:
    return SnapshotController()


@pytest.fixture
def wire(controller: SnapshotController, monkeypatch: pytest.MonkeyPatch) -> ManagerWire:
    """The client over a manager that answers every call."""
    forget_applied_profiling_policy()
    wire = ManagerWire(snapshot_manager(controller, monkeypatch, supervisor=_EndedTurns))
    # Until it has its archive policy, it refuses what is about a chat.
    wire.client.apply_sandbox_archive_settings(ARCHIVE_POLICY)
    list_everything(wire.app)
    wire.exchanges.clear()
    return wire


def test_no_two_calls_share_an_address():
    addresses = [(call.method, call.path) for call in CALLS.values()]
    assert addresses
    assert len(addresses) == len(set(addresses))


def test_every_call_has_a_sender():
    # What the runner sends to prepare an environment, and to cancel that from another thread, is
    # tested in ``tests/unit/test_manager_preparation_wire.py``.
    of_the_runner = {*SENT, PREPARE_ENVIRONMENT, CANCEL_PREPARATION}
    assert of_the_runner | SENT_BY_THE_CONTROL_PLANE.keys() == set(CALLS.values())
    sent_by_both = {PREPARE_ENVIRONMENT, APPLY_SSH_ACCESS, READ_INVENTORY, RESIDENCY_LOST}
    assert of_the_runner & SENT_BY_THE_CONTROL_PLANE.keys() == sent_by_both


def test_only_what_the_runner_repeats_is_declared_repeatable():
    assert {call for call in SENT if call.repeatable} == REPEATED


@every_call
def test_every_call_has_the_one_route_it_declares(call, wire):
    here = [
        route
        for route in wire.app.routes
        if isinstance(route, APIRoute) and route.path == call.path and call.method in route.methods
    ]

    (route,) = here
    assert served_call(route.endpoint) is call
    if call.answer in (Bytes, Lines):
        assert inspect.signature(route.endpoint, eval_str=True).return_annotation is (
            StreamingResponse
        )
    else:
        assert route.response_model is call.answer
    in_body = [route.body_field] if route.body_field else []
    in_query = call.request if call.method == "GET" else call.in_query
    asked = NoFields if call.method == "GET" else call.request
    for fields, declared in ((in_body, asked), (route.dependant.query_params, in_query)):
        taken = [field.field_info.annotation for field in fields]
        assert taken == ([] if declared is NoFields else [declared])


@every_call_of_a_runner
def test_a_request_is_sent_and_answered_as_its_call_says(call, wire):
    SENT[call](wire.client)

    (exchange,) = wire.exchanges
    path = call.url_path(
        **{name: value for name, value in PATH_VALUES.items() if name in call.path}
    )
    assert (exchange.method, exchange.path) == (call.method, path)
    # The caller of a stream says how long it waits for each line.
    assert exchange.timeout_s == (LINE_S if call.answer is Lines else call.timeout_s)
    assert exchange.status == 200
    assert (exchange.body == b"") is (call.method == "GET")
    call.request.model_validate_json(exchange.body or b"{}")
    answered = _objects(call, exchange.answer)
    assert answered
    for answer in answered:
        call.answer.model_validate_json(answer)


@pytest.mark.parametrize("name", [name for name, call in CALLS.items() if call in REPEATED])
def test_a_repeat_is_answered_as_the_first_request_was(name, wire):
    call = CALLS[name]
    SENT[call](wire.client)
    SENT[call](wire.client)

    first, repeat = wire.exchanges
    answers = [json.loads(exchange.answer) for exchange in wire.exchanges]
    if call is APPLY_PROFILING_POLICY:
        # It says whether it was one.
        assert [answer.pop("changed") for answer in answers] == [True, False]
    assert answers[0] == answers[1]
    assert repeat._replace(answer=b"") == first._replace(answer=b"")


@every_call_of_a_runner
def test_a_caller_takes_an_answer_with_a_field_it_does_not_know(call, wire):
    SENT[call](wire.client)
    known = [json.loads(answer) for answer in _objects(call, wire.last().answer)]

    def answering(**added: int) -> SandboxManagerClient:
        content = "\n".join(json.dumps({**answer, **added}) for answer in known)
        return client_over(lambda _: httpx.Response(200, content=content))

    assert SENT[call](answering(added_later=1)) == SENT[call](answering())
    # Nor does a type inside it forbid one.
    assert '"additionalProperties": false' not in json.dumps(call.answer.model_json_schema())


@every_call_of_a_runner
def test_an_answer_of_another_shape_is_refused_without_quoting_it(call):
    client = client_over(lambda _: httpx.Response(200, json={"kept": "a-value-to-keep"}))

    with pytest.raises(SandboxManagerError) as raised:
        SENT[call](client)

    assert (raised.value.status_code, raised.value.refusal) == (502, None)
    said = "returned an unknown frame" if call.answer is Lines else "returned invalid data"
    assert raised.value.message.endswith(said)
    # What a log prints of the error leaves the validation's own text out.
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__ or raised.value.__context__ is None


@every_call_of_a_runner
def test_a_value_of_another_type_is_quoted_nowhere(call, wire, capfd, caplog):
    """Neither side checks what it sends, and the receiver names the field and not the value."""
    secret = "a-value-to-keep"
    # Of another type than any field, or with items of another type than its own.
    asked = call.request.model_construct(**{name: [[secret]] for name in call.request.model_fields})
    built = call.answer.model_construct(**{name: [[secret]] for name in call.answer.model_fields})
    raised: list[SandboxManagerError] = []

    def send(client: SandboxManagerClient) -> None:
        if call.answer is Lines:
            said = {"service": "sandbox manager", "refused": "refused"}
            opened = client._open(call, asked, timeout=httpx.Timeout(5), **said, **PATH_VALUES)
            relay(Mock(start_shared_turn=Mock(return_value=SharedTurnStream(opened))))
        else:
            client._send(call, asked, **PATH_VALUES)

    with warnings.catch_warnings(record=True) as warned:
        warnings.simplefilter("always")
        clients = [ManagerWire(_app_that_answers(call, built, line={"kind": [[secret]]})).client]
        if call.request.model_fields:
            clients.insert(0, wire.client)
        for client in clients:
            with pytest.raises(SandboxManagerError) as refused:
                send(client)
            raised.append(refused.value)

    said = [*(str(entry.message) for entry in warned), caplog.text, *capfd.readouterr()]
    said += ["".join(traceback.format_exception(exc)) for exc in raised]
    assert secret not in "\n".join(said)
    # A query carries any value as text, and this one names no chat.
    first = [503 if call.method == "GET" else 422] if call.request.model_fields else []
    assert [exc.status_code for exc in raised] == [*first, 502]


def _names_in(code: CodeType) -> set[str]:
    """The attributes and globals that ``code`` uses, with the functions defined inside it."""
    inner = [part for part in code.co_consts if isinstance(part, CodeType)]
    return set(code.co_names).union(*(_names_in(part) for part in inner))


def _names_of(endpoint: Any) -> set[str]:
    """The names an endpoint uses, itself and in the methods of its own class that it calls."""
    names = _names_in(inspect.unwrap(endpoint).__code__)
    own = vars(type(endpoint.__self__))
    helpers = [own[name] for name in names if inspect.isfunction(own.get(name))]
    return names.union(*(_names_in(helper.__code__) for helper in helpers))


def test_a_call_that_the_supervisor_answers_declares_each_of_its_conflicts(wire):
    """A conflict that a call leaves out would reach the runner as a status alone."""
    answers = {
        call: _names_of(route.endpoint)
        for route in wire.app.routes
        if isinstance(route, APIRoute) and (call := served_call(route.endpoint)) is not None
    }
    ways = {"supervisor_call", "supervised", "supervisor_error"}
    asked = [call for call, names in answers.items() if names & ways]

    assert {SETTLE, ACQUIRE, RUN_TURN} <= set(asked) and SNAPSHOT_IMAGES not in asked
    assert {call.path: set(CONFLICTS) - set(call.refusals) for call in asked} == {
        call.path: set() for call in asked
    }


@every_call
def test_the_codes_of_a_call_tell_its_refusals_apart(call):
    codes = [refusal.code for refusal in call.refusals]
    assert len(codes) == len(set(codes))


def test_a_refusal_reaches_the_caller_as_one_its_call_declares(wire, controller):
    def refusal_of(call: Call[Any, Any], **changed: Any) -> Refusal | None:
        with pytest.raises(SandboxManagerError) as raised:
            if changed:
                wire.client.capture_environment_snapshot(**{**CAPTURE, **changed})
            else:
                SENT[call](wire.client)
        refusal = raised.value.refusal
        named = wire.last().answered_as.get("x-refusal")
        assert named == (None if refusal is None else refusal.code)
        return refusal

    assert refusal_of(CAPTURE_SNAPSHOT, container_id="another") == NOT_FOUND
    assert refusal_of(CAPTURE_SNAPSHOT, owner="not a digest") is None
    controller.failure = SandboxError("docker did not answer")
    assert refusal_of(CAPTURE_SNAPSHOT) == CONFLICT
    assert refusal_of(SNAPSHOT_IMAGES) == UNAVAILABLE
    controller.failure = RuntimeError("unexpected")
    assert refusal_of(CAPTURE_SNAPSHOT) is None
    # The status of a refusal that the call declares, from a manager that stops.
    asyncio.run(wire.app.state.context.endpoint_calls.seal_and_wait())
    assert refusal_of(SNAPSHOT_IMAGES) is None
    assert wire.last().status == UNAVAILABLE.status


def test_a_status_without_its_code_is_no_refusal_of_the_call():
    def refusal_of(status: int, headers: dict[str, str]) -> Refusal | None:
        with pytest.raises(SandboxManagerError) as raised:
            SENT[CAPTURE_SNAPSHOT](client_over(lambda _: httpx.Response(status, headers=headers)))
        return raised.value.refusal

    assert refusal_of(404, {REFUSAL_HEADER: "not_found"}) == NOT_FOUND
    # What a manager that lacks the route answers.
    assert refusal_of(404, {}) is None
    assert refusal_of(404, {REFUSAL_HEADER: "conflict"}) is None
    assert refusal_of(503, {REFUSAL_HEADER: "unavailable"}) is None


@pytest.mark.parametrize(("refusal", "named"), [(UNAVAILABLE, "unavailable"), (CONFLICT, None)])
def test_a_route_names_only_a_refusal_that_its_call_declares(refusal, named):
    class Routes:
        @serves(SNAPSHOT_IMAGES)
        async def images(self) -> EnvironmentSnapshotImages:
            raise Refused(refusal, "not now", headers={"X-Fact": "1", CONFLICT_HEADER: "busy"})

    app = FastAPI()
    bind(app.router, Routes())
    wire = ManagerWire(app)

    with pytest.raises(SandboxManagerError) as raised:
        SENT[SNAPSHOT_IMAGES](wire.client)

    assert (raised.value.status_code, raised.value.message) == (refusal.status, "not now")
    assert raised.value.refusal == (None if named is None else refusal)
    assert wire.last().answered_as.get("x-refusal") == named
    assert wire.last().answered_as["x-fact"] == "1"
    # The older header goes only where the code replaces it.
    assert raised.value.conflict == ("busy" if named is None and refusal.status == 409 else None)
    assert (CONFLICT_HEADER.lower() in wire.last().answered_as) is (named is None)


#: What a refusal can tell besides its code, as the headers that carry it.
TOLD = [
    (ContainerChange(container_action="none"), {"X-Sandbox-Container-Action": "none"}),
    (ContainerChange(), {}),
    (CheckpointRead(checkpoint_valid=True), {"X-Checkpoint-Valid": "1"}),
    (CheckpointRead(checkpoint_valid=False), {"X-Checkpoint-Valid": "0"}),
    (CheckpointRead(), {}),
    (ModelsListed(listed_models=("a", "b/c")), {"X-Sandbox-Listed-Models": "a,b/c"}),
    (
        SignInNeeded(listed_models=("a",), sign_ins=0),
        {"X-Sandbox-Listed-Models": "a", "X-Sandbox-Sign-In-Required": "0"},
    ),
    (SignInNeeded(sign_ins=12), {"X-Sandbox-Sign-In-Required": "12"}),
]


@pytest.mark.parametrize(("facts", "headers"), TOLD)
def test_what_a_refusal_tells_is_read_as_it_was_written(facts, headers):
    assert facts.headers() == headers
    assert type(facts).read(httpx.Headers(headers)) == facts


def test_every_type_of_facts_has_its_headers_recorded_here():
    declared = {refusal.facts for call in CALLS.values() for refusal in call.refusals}
    assert declared - {None} == {type(facts) for facts, _ in TOLD}


@pytest.mark.parametrize(
    ("kind", "headers"),
    [
        (ContainerChange, {"X-Sandbox-Container-Action": "created"}),
        (CheckpointRead, {"X-Checkpoint-Valid": "maybe"}),
        (SignInNeeded, {"X-Sandbox-Listed-Models": "a"}),
        (SignInNeeded, {"X-Sandbox-Sign-In-Required": "-1"}),
        (SignInNeeded, {"X-Sandbox-Sign-In-Required": "two"}),
    ],
)
def test_facts_that_do_not_fit_their_type_are_not_read(kind, headers):
    assert kind.read(httpx.Headers(headers)) is None


def test_a_refusal_is_known_without_the_facts_it_should_tell():
    headers = {REFUSAL_HEADER: "sign_in_required"}
    with pytest.raises(SandboxManagerError) as raised:
        SENT[OPEN_RESIDENT](client_over(lambda _: httpx.Response(503, headers=headers)))

    assert (raised.value.refusal, raised.value.facts) == (SIGN_IN_REQUIRED, None)


def test_a_refusal_tells_only_what_it_declares():
    with pytest.raises(TypeError, match="unavailable does not declare ModelsListed"):
        Refused(UNAVAILABLE, "not now", ModelsListed(listed_models=("a",)))


def test_a_request_that_got_no_answer_was_not_refused():
    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    with pytest.raises(SandboxManagerError) as raised:
        SENT[SNAPSHOT_IMAGES](client_over(lost))

    # The client's own 503, which the call also declares for an answer.
    assert (raised.value.status_code, raised.value.timed_out) == (503, True)
    assert raised.value.refusal is None


@pytest.mark.parametrize(
    ("given", "waited"),
    [
        (None, {"connect": 150, "read": 150, "write": 150, "pool": 150}),
        (4.0, {"connect": 4.0, "read": 4.0, "write": 4.0, "pool": 4.0}),
        (httpx.Timeout(9.0, connect=2.0), {"connect": 2.0, "read": 9.0, "write": 9.0, "pool": 9.0}),
    ],
)
def test_a_caller_with_less_time_waits_that_long(given, waited):
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"snapshot_ids": []})

    client_over(answer)._send(SNAPSHOT_IMAGES, NoFields(), timeout=given)

    assert sent[0].extensions["timeout"] == waited


def _app_that_answers(call: Call[Any, Any], built: BaseModel, *, line: dict[str, Any]) -> FastAPI:
    """An app that answers ``call`` with ``built``, or with ``line`` where it is a stream."""
    if call.answer is Lines:
        return app_of(call, lambda: StreamingResponse(iter([json.dumps(line)])))
    return app_of(call, lambda: built)


@every_call_of_a_runner
def test_every_refusal_that_a_call_declares_is_named_to_its_caller(call):
    def refuse(refusal: Refusal) -> Any:
        raise Refused(refusal, "not now", headers={CONFLICT_HEADER: "busy"})

    for refusal in call.refusals:
        wire = ManagerWire(app_of(call, functools.partial(refuse, refusal)))
        with pytest.raises(SandboxManagerError) as raised:
            SENT[call](wire.client)

        assert raised.value.refusal is refusal
        assert (raised.value.status_code, raised.value.message) == (refusal.status, "not now")
        assert wire.last().answered_as == {
            "content-type": "application/json",
            "x-refusal": refusal.code,
        }


class _Other(BaseModel):
    pass


class _TakesAnother:
    @serves(SNAPSHOT_IMAGES)
    async def images(self, body: _Other) -> EnvironmentSnapshotImages:
        raise NotImplementedError


class _TakesNothing:
    @serves(DELETE_SNAPSHOTS)
    async def delete(self) -> Any:
        raise NotImplementedError


class _AnswersAnother:
    @serves(SNAPSHOT_IMAGES)
    async def images(self) -> _Other:  # type: ignore[arg-type]
        raise NotImplementedError


class _StreamsAnObject:
    @streams(SNAPSHOT_IMAGES)  # type: ignore[arg-type]
    async def images(self) -> StreamingResponse:
        raise NotImplementedError


class _TakesAnotherAndStreams:
    @streams(RUN_TURN)
    async def turn(self, body: _Other) -> StreamingResponse:
        raise NotImplementedError


class _StreamsNothing:
    @streams(RUN_TURN)  # type: ignore[arg-type]
    async def turn(self, body: SharedTurnRequest) -> Done:
        raise NotImplementedError


class _LeavesOutItsQuery:
    @serves(SAVE_FILE)
    async def save(self, body: FileWriteRequest) -> FileView:
        raise NotImplementedError


class _TakesItsQueryAsBody:
    @serves(OPEN_PATH)
    async def files(self, body: WorkspacePathRequest) -> FileView:
        raise NotImplementedError


class _AnswersAFileAtOnce:
    @streams(DOWNLOAD_WORKSPACE)  # type: ignore[arg-type]
    async def archive(self) -> Bytes:
        raise NotImplementedError


class _AnswersAStreamAtOnce:
    @serves(RUN_TURN)
    async def turn(self, body: SharedTurnRequest) -> Lines:
        raise NotImplementedError


@pytest.mark.parametrize(
    ("routes", "address"),
    [
        (_TakesAnother, "POST /environment-snapshots/"),
        (_TakesNothing, "POST /environment-snapshots/"),
        (_AnswersAnother, "POST /environment-snapshots/"),
        (_StreamsAnObject, "POST /environment-snapshots/"),
        (_TakesAnotherAndStreams, "POST /shared-sandboxes/"),
        (_StreamsNothing, "POST /shared-sandboxes/"),
        (_AnswersAStreamAtOnce, "POST /shared-sandboxes/"),
        (_LeavesOutItsQuery, "PUT /workspaces/"),
        (_TakesItsQueryAsBody, "GET /workspaces/"),
        (_AnswersAFileAtOnce, "GET /workspaces/"),
    ],
)
def test_a_route_of_another_type_than_its_call_stops_the_manager(routes, address):
    with pytest.raises(TypeError, match=f"another type than {address}"):
        bind(APIRouter(), routes())


_IN_A_PATH = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/settle",
    request=NoFields,
    answer=NoFields,
    timeout_s=1,
    repeatable=True,
)


@pytest.mark.parametrize(
    ("value", "place"),
    [
        ("athr_1", "athr_1"),
        ("a/../b?c#d", "a%2F..%2Fb%3Fc%23d"),
        ("../..", "..%2F.."),
        ("%2e%2e", "%252e%252e"),
        ("...", "..."),
    ],
)
def test_a_value_in_a_path_stays_in_its_place(value, place):
    sent: list[bytes] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.raw_path)
        return httpx.Response(200, json={})

    client_over(answer)._send(_IN_A_PATH, NoFields(), thread_id=value)

    assert sent == [f"/shared-sandboxes/{place}/settle".encode()]


@pytest.mark.parametrize("value", [".", ".."])
def test_a_value_that_is_a_step_in_the_path_is_not_sent(value):
    def answer(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"sent to {request.url.path}")

    with pytest.raises(ValueError, match="thread_id in /shared-sandboxes/"):
        client_over(answer)._send(_IN_A_PATH, NoFields(), thread_id=value)


def test_a_path_without_its_value_is_not_built():
    with pytest.raises(KeyError):
        _IN_A_PATH.url_path()


class _Rows(BaseModel):
    of: str | None = Field(None, min_length=2)
    most: int = 5


class _Row(BaseModel):
    of: str | None
    most: int


_LIST_ROWS = Call("GET", "/rows", request=_Rows, answer=_Row, timeout_s=1, repeatable=True)


class _RowRoutes:
    @serves(_LIST_ROWS)
    async def rows(self, query: Annotated[_Rows, Query()]) -> _Row:
        return _Row.model_construct(of=query.of, most=query.most)


def test_a_get_carries_its_request_in_the_query_and_no_body():
    app = FastAPI()
    bind(app.router, _RowRoutes())
    wire = ManagerWire(app)

    assert wire.client._send(_LIST_ROWS, _Rows.model_construct(of="a&b")) == _Row(of="a&b", most=5)
    assert wire.last().path == "/rows?of=a%26b&most=5"
    assert (wire.last().body, wire.last().sent_as) == (b"", None)
    # A field that is None is left out, so it stays None there.
    assert wire.client._send(_LIST_ROWS, _Rows.model_construct(of=None)) == _Row(of=None, most=5)
    assert wire.last().path == "/rows?most=5"
    with pytest.raises(SandboxManagerError) as raised:
        wire.client._send(_LIST_ROWS, _Rows.model_construct(of="a"))
    assert raised.value.status_code == 422


def _annotated(held: type[Any]) -> dict[str, Any]:
    return {field.name: field.type for field in dataclasses.fields(held)}


def test_a_members_state_names_every_field_the_supervisor_holds():
    assert MemberState.__annotations__ == _annotated(SharedSessionDescriptor)
    assert list(MemberState.model_fields) == list(_annotated(SharedSessionDescriptor))


def test_a_lease_names_every_field_the_supervisor_gives():
    given = dict(MemberLease.__annotations__)
    del given["startup_stages"]  # what the route timed
    assert given == _annotated(SharedSessionLease)


def test_a_launch_is_asked_for_with_every_field_the_runner_builds():
    assert set(SharedResidentLaunchConfig.model_fields) == set(_annotated(ResidentLaunch))


def test_the_inventory_names_every_field_the_manager_lists():
    assert tuple(ListedMember.model_fields) == MEMBER_FIELDS
    assert ListedMember.__annotations__ == SharedMember.__annotations__
    assert UnreadableContainer.__annotations__ == _annotated(UnreadableSandbox)


def test_the_archive_status_names_every_field_the_controller_reports():
    archives = SandboxArchiveController(
        ChatSandboxManager(ContainerBackend(image="img")), namespace="pool", s3_client=Mock()
    )
    enabled = SandboxArchivePolicy(
        enabled=True,
        region="us-east-1",
        kms_key_arn="arn:aws:kms:us-east-1:123456789012:key/11111111-2222-3333-4444-555555555555",
        expected_bucket_owner="123456789012",
        revision=1,
    )
    archives.start()
    try:
        assert set(archives.apply(enabled.as_dict())) == set(ArchiveStatus.model_fields)
    finally:
        archives.close()


def test_the_receipt_names_every_field_the_archive_service_builds(monkeypatch):
    """A field its type lacks would be left out on the way to the runner."""
    stored = SimpleNamespace(key="key", version_id=None, sha256="e" * 64, size=5)
    capture = object.__new__(SandboxCheckpointCapture)
    monkeypatch.setattr(
        capture,
        "_commit_and_upload",
        lambda *_args, **_kwargs: (stored, SimpleNamespace(new_layer_bytes=3)),
    )
    built = capture.capture_environment(
        SimpleNamespace(sandbox_image_digest="image"),  # type: ignore[arg-type]
        SimpleNamespace(running=False, container_id="container-1"),  # type: ignore[arg-type]
        owner=CAPTURE["owner"],  # type: ignore[arg-type]
        snapshot_id=CAPTURE["snapshot_id"],  # type: ignore[arg-type]
        upload=lambda **_: stored,  # type: ignore[arg-type]
        max_bytes=1,
        deadline=0,
    )

    assert list(built) == list(EnvironmentSnapshotReceipt.model_fields)
    assert EnvironmentSnapshotReceipt.model_validate(built).model_dump() == built


def test_the_contract_loads_no_http_library():
    """A host imports it in the child of every turn."""
    names = ", ".join(f"{contract.__name__}.{module}" for module in MODULES)
    loaded = subprocess.run(
        [sys.executable, "-c", f"import sys, {names}; print(*sys.modules)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()

    assert {"fastapi", "starlette", "httpx"}.isdisjoint(loaded)
