"""Every call declared in ``cloud_agent_shared.contract`` has the two sides it was declared for.

A call added there without a route or without a sender fails here, as does a route or a request that
differs from what the call says.
"""

from __future__ import annotations

import importlib
import json
import pkgutil
import subprocess
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from pydantic import BaseModel
from tests.support.manager_snapshots import CAPTURE, DELETIONS, SnapshotController, snapshot_manager
from tests.support.manager_wire import ManagerWire, client_over

from cloud_agent_host.archive.sandbox_checkpoints import SandboxCheckpointCapture
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.routing import bind, served_call, serves
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_shared import contract
from cloud_agent_shared.contract.call import CONFLICT, NOT_FOUND, UNAVAILABLE, Call, NoFields
from cloud_agent_shared.contract.manager_snapshots import (
    CAPTURE_SNAPSHOT,
    DELETE_SNAPSHOTS,
    SNAPSHOT_IMAGES,
    EnvironmentSnapshotImages,
    EnvironmentSnapshotReceipt,
)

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

#: How the runner makes each call: the request a manager with a :class:`SnapshotController` grants.
SENT: dict[Call[Any, Any], Callable[[SandboxManagerClient], Any]] = {
    CAPTURE_SNAPSHOT: lambda client: client.capture_environment_snapshot(**CAPTURE),
    SNAPSHOT_IMAGES: lambda client: client.environment_snapshot_images(),
    DELETE_SNAPSHOTS: lambda client: client.delete_environment_snapshots(DELETIONS),
}

every_call = pytest.mark.parametrize("call", CALLS.values(), ids=CALLS.keys())


@pytest.fixture
def controller() -> SnapshotController:
    return SnapshotController()


@pytest.fixture
def wire(controller: SnapshotController, monkeypatch: pytest.MonkeyPatch) -> ManagerWire:
    return ManagerWire(snapshot_manager(controller, monkeypatch))


def test_no_two_calls_share_an_address():
    addresses = [(call.method, call.path) for call in CALLS.values()]
    assert addresses
    assert len(addresses) == len(set(addresses))


def test_every_call_has_a_sender():
    assert set(SENT) == set(CALLS.values())


@every_call
def test_every_call_has_the_one_route_it_declares(call, wire):
    here = [
        route
        for route in wire.app.routes
        if isinstance(route, APIRoute) and route.path == call.path and call.method in route.methods
    ]

    (route,) = here
    assert served_call(route.endpoint) is call
    assert route.response_model is call.answer
    if route.body_field is None:
        assert call.request is NoFields
    else:
        assert route.body_field.field_info.annotation is call.request


@every_call
def test_a_request_is_sent_and_answered_as_its_call_says(call, wire):
    SENT[call](wire.client)

    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == (call.method, call.path)
    assert exchange.timeout_s == call.timeout_s
    assert exchange.status == 200
    call.request.model_validate_json(exchange.body)
    call.answer.model_validate_json(exchange.answer)


@pytest.mark.parametrize("name", [name for name, call in CALLS.items() if call.repeatable])
def test_a_repeat_is_answered_as_the_first_request_was(name, wire):
    send = SENT[CALLS[name]]

    assert send(wire.client) == send(wire.client)
    first, repeat = wire.exchanges
    assert repeat == first


@every_call
def test_a_caller_takes_an_answer_with_a_field_it_does_not_know(call, wire):
    SENT[call](wire.client)
    known = call.answer.model_validate_json(wire.last().answer).model_dump(mode="json")
    newer = client_over(lambda _: httpx.Response(200, json={**known, "added_later": 1}))

    assert SENT[call](newer) == SENT[call](wire.client)
    # Nor does a type inside it forbid one.
    assert '"additionalProperties": false' not in json.dumps(call.answer.model_json_schema())


@every_call
def test_an_answer_of_another_shape_is_refused_without_quoting_it(call):
    client = client_over(lambda _: httpx.Response(200, json={"kept": "a-value-to-keep"}))

    with pytest.raises(SandboxManagerError) as raised:
        SENT[call](client)

    assert (raised.value.status_code, raised.value.refusal) == (502, None)
    assert raised.value.message == "sandbox manager returned invalid data"
    # What a log prints of the error leaves the validation's own text out.
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


@every_call
def test_the_runner_reads_an_answer_of_its_own_host_whole(call):
    """``SandboxManagerClient`` keeps no limit, so a call that states one needs it to first."""
    assert call.largest_answer_bytes is None


def test_a_refusal_reaches_the_caller_as_one_its_call_declares(wire, controller):
    def refusal_of(call: Call[Any, Any], **changed: Any) -> Any:
        with pytest.raises(SandboxManagerError) as raised:
            if changed:
                wire.client.capture_environment_snapshot(**{**CAPTURE, **changed})
            else:
                SENT[call](wire.client)
        assert raised.value.refusal is None or raised.value.refusal in call.refusals
        return raised.value.refusal

    assert refusal_of(CAPTURE_SNAPSHOT, container_id="another") == NOT_FOUND
    assert refusal_of(CAPTURE_SNAPSHOT, owner="not a digest") is None
    controller.failure = SandboxError("docker did not answer")
    assert refusal_of(CAPTURE_SNAPSHOT) == CONFLICT
    assert refusal_of(SNAPSHOT_IMAGES) == UNAVAILABLE
    controller.failure = RuntimeError("unexpected")
    assert refusal_of(CAPTURE_SNAPSHOT) is None


def test_a_request_that_got_no_answer_was_not_refused():
    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    with pytest.raises(SandboxManagerError) as raised:
        SENT[SNAPSHOT_IMAGES](client_over(lost))

    # The client's own 503, which the call also declares for an answer.
    assert (raised.value.status_code, raised.value.timed_out) == (503, True)
    assert raised.value.refusal is None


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


@pytest.mark.parametrize("routes", [_TakesAnother, _TakesNothing, _AnswersAnother])
def test_a_route_of_another_type_than_its_call_stops_the_manager(routes):
    with pytest.raises(TypeError, match="another type than POST /environment-snapshots/"):
        bind(APIRouter(), routes())


def test_a_value_in_a_path_cannot_leave_its_place():
    call = Call(
        "POST",
        "/shared-sandboxes/{thread_id}/settle",
        request=NoFields,
        answer=NoFields,
        timeout_s=1,
        repeatable=True,
    )

    assert call.url_path(thread_id="athr_1") == "/shared-sandboxes/athr_1/settle"
    assert call.url_path(thread_id="a/../b?c") == "/shared-sandboxes/a%2F..%2Fb%3Fc/settle"
    with pytest.raises(KeyError):
        call.url_path()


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
