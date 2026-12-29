"""What the runner and the Sandbox Manager send each other about installation snapshots.

Recorded byte for byte from the code before these routes were one shared ``Call`` each, so a change
of how either side is written cannot change what a host sends.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.manager_snapshots import (
    CAPTURE,
    DELETIONS,
    KEPT,
    LOCAL,
    OWNER,
    RECEIPT,
    SAVED,
    SnapshotController,
    snapshot_manager,
)
from tests.support.manager_wire import ManagerWire
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError

if TYPE_CHECKING:
    from collections.abc import Callable

CAPTURE_SENT = (
    '{"run_id":"run-1","lease_generation":3,"container_id":"container-1",'
    f'"sandbox_image_digest":null,"owner":"{OWNER}","snapshot_id":"{SAVED}"}}'
).encode()
DELETIONS_SENT = (
    '{"snapshots":['
    f'{{"snapshot_id":"{SAVED}","owner":"{OWNER}","object_key":"key-1","version_id":"version-1"}},'
    f'{{"snapshot_id":"{KEPT}","owner":"{OWNER}","object_key":"key-2","version_id":null}},'
    f'{{"snapshot_id":"{LOCAL}","owner":"{OWNER}","object_key":null,"version_id":null}}'
    "]}"
).encode()


@pytest.fixture
def controller() -> SnapshotController:
    return SnapshotController()


@pytest.fixture
def wire(controller: SnapshotController, monkeypatch: pytest.MonkeyPatch) -> ManagerWire:
    return ManagerWire(snapshot_manager(controller, monkeypatch))


@pytest.fixture
def wire_without_archives() -> ManagerWire:
    """The client over a manager that stores nothing."""
    return ManagerWire(manager_app(SharedSupervisor()))


def _capture(wire: ManagerWire, **changed: Any) -> dict[str, Any]:
    return wire.client.capture_environment_snapshot(**{**CAPTURE, **changed})  # type: ignore[arg-type]


def _refused(call: Callable[[], Any]) -> SandboxManagerError:
    with pytest.raises(SandboxManagerError) as refusal:
        call()
    return refusal.value


def test_a_capture_and_its_receipt(wire):
    receipt = _capture(wire)

    sent = wire.last()
    assert (sent.method, sent.path) == ("POST", "/environment-snapshots/capture")
    assert (sent.body, sent.sent_as, sent.timeout_s) == (CAPTURE_SENT, "application/json", 1800)
    assert sent.status == 200
    assert sent.answered_as == {"content-type": "application/json"}
    assert sent.answer == json.dumps(RECEIPT, separators=(",", ":")).encode()
    # What the runner reports to the control plane, in the order it was built in.
    assert list(receipt.items()) == list(RECEIPT.items())


def test_a_listing_of_the_images_here(wire):
    assert wire.client.environment_snapshot_images() == [SAVED, LOCAL]

    sent = wire.last()
    assert (sent.method, sent.path) == ("POST", "/environment-snapshots/images")
    assert (sent.body, sent.sent_as, sent.timeout_s) == (b"{}", "application/json", 150)
    assert sent.status == 200
    assert sent.answered_as == {"content-type": "application/json"}
    assert sent.answer == f'{{"snapshot_ids":["{SAVED}","{LOCAL}"]}}'.encode()


def test_a_deletion_of_retired_snapshots(wire, controller):
    assert wire.client.delete_environment_snapshots(DELETIONS) == [SAVED]

    sent = wire.last()
    assert (sent.method, sent.path) == ("POST", "/environment-snapshots/delete")
    assert (sent.body, sent.sent_as, sent.timeout_s) == (DELETIONS_SENT, "application/json", 300)
    assert sent.status == 200
    assert sent.answered_as == {"content-type": "application/json"}
    assert sent.answer == f'{{"deleted":["{SAVED}"]}}'.encode()
    assert controller.dropped == [SAVED, KEPT, LOCAL]


def test_a_retired_snapshot_that_is_no_object_is_refused_there(wire, controller):
    refusal = _refused(lambda: wire.client.delete_environment_snapshots([DELETIONS[0], "a-row"]))

    assert wire.last().body == DELETIONS_SENT.split(b",{")[0] + b',"a-row"]}'
    assert refusal.status_code == wire.last().status == 422
    assert "snapshots.1: Input should be a valid dictionary" in refusal.message
    assert controller.dropped == []


def test_a_manager_that_stores_nothing(wire_without_archives):
    wire = wire_without_archives

    refusal = _refused(lambda: _capture(wire))
    assert (refusal.status_code, refusal.message) == (409, "snapshots are not configured here")
    assert wire.last().answer == b'{"detail":"snapshots are not configured here"}'

    assert wire.client.environment_snapshot_images() == []
    assert (wire.last().status, wire.last().answer) == (200, b'{"snapshot_ids":[]}')
    assert wire.client.delete_environment_snapshots(DELETIONS) == []
    assert (wire.last().status, wire.last().answer) == (200, b'{"deleted":[]}')


def test_a_capture_of_another_container_is_refused(wire, controller):
    refusal = _refused(lambda: _capture(wire, container_id="another"))

    assert (refusal.status_code, refusal.message) == (404, "environment run container not found")
    assert wire.last().status == 404
    assert wire.last().answer == b'{"detail":"environment run container not found"}'
    assert controller.captures == 0


def test_work_that_failed_is_refused_with_its_reason(wire, controller):
    controller.failure = SandboxError("docker did not answer")

    refusal = _refused(lambda: _capture(wire))
    assert (refusal.status_code, refusal.message) == (409, "docker did not answer")
    assert (wire.last().status, wire.last().answer) == (409, b'{"detail":"docker did not answer"}')

    refusal = _refused(wire.client.environment_snapshot_images)
    assert (refusal.status_code, refusal.message) == (503, "docker did not answer")
    assert (wire.last().status, wire.last().answer) == (503, b'{"detail":"docker did not answer"}')


def test_a_field_that_breaks_its_rule_is_named_without_its_value(wire, controller):
    refusal = _refused(lambda: _capture(wire, owner="a-value-to-keep"))

    assert refusal.status_code == wire.last().status == 422
    assert refusal.message == (
        "sandbox manager refused /environment-snapshots/capture: HTTP 422 Unprocessable Entity "
        "(owner: String should match pattern '^[0-9a-f]{64}$')"
    )
    assert wire.last().answer == (
        b'{"detail":[{"loc":["body","owner"],'
        b'"msg":"String should match pattern \'^[0-9a-f]{64}$\'",'
        b'"type":"string_pattern_mismatch"}]}'
    )
    assert controller.captures == 0


def test_an_unexpected_failure_names_its_type_and_route(wire, controller):
    controller.failure = RuntimeError("a-value-to-keep")

    refusal = _refused(lambda: _capture(wire))
    assert refusal.status_code == wire.last().status == 500
    assert refusal.message == (
        "sandbox manager failed unexpectedly (RuntimeError in POST /environment-snapshots/capture)"
    )


def test_a_manager_that_stops_refuses_them_all(wire):
    context = wire.app.state.context
    asyncio.run(context.endpoint_calls.seal_and_wait())

    for call in (
        lambda: _capture(wire),
        wire.client.environment_snapshot_images,
        lambda: wire.client.delete_environment_snapshots(DELETIONS),
    ):
        refusal = _refused(call)
        assert (refusal.status_code, refusal.not_served) == (503, True)
        assert wire.last().answer == b'{"detail":"sandbox manager is shutting down"}'
