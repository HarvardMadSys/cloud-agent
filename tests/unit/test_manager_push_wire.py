"""What the runner and the Sandbox Manager send each other about the host itself.

Its settings, its policies and its inventory. Recorded byte for byte from the code before these
routes were one shared ``Call`` each, as ``test_manager_snapshot_wire`` does for snapshots.
"""

from __future__ import annotations

import contextlib
import json
import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.manager_members import MemberSupervisor
from tests.support.manager_pushes import (
    ARCHIVE_POLICY,
    ASIDE,
    CHECKPOINT,
    INCIDENT,
    PROFILING_POLICY,
    RUN,
    USAGE,
    ServingController,
    list_everything,
)
from tests.support.manager_snapshots import snapshot_manager
from tests.support.manager_wire import TOKEN, Exchange, ManagerWire, client_over
from tests.support.process_state import forget_applied_profiling_policy, forget_profiling
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import HostObservation, SandboxManagerError
from cloud_agent_host.sandbox_manager_profiling_policy import applied_state
from cloud_agent_host.service import host_service
from cloud_agent_shared.contract.manager_host import Inventory
from cloud_agent_shared.host_loops import SANDBOX_MANAGER_LOOPS
from cloud_agent_shared.host_settings import SANDBOX_MANAGER_SETTING_KEYS, default_values
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

if TYPE_CHECKING:
    from collections.abc import Iterator

#: How long a client that is not told waits: that of the profiling policy, and that of a heartbeat.
RUNNER_S = 180.0
BEAT_S = 10.0

JSON_ONLY = {"content-type": "application/json"}


def _compact(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


#: What a manager whose loops have had no pass says of them.
_NO_PASS_YET = _compact(dict.fromkeys(SANDBOX_MANAGER_LOOPS))


@pytest.fixture(autouse=True)
def _own_profiling_policy() -> Iterator[None]:
    forget_profiling()
    forget_applied_profiling_policy()
    yield
    forget_profiling()
    forget_applied_profiling_policy()


@pytest.fixture
def controller() -> ServingController:
    return ServingController()


@pytest.fixture
def wire(controller, monkeypatch) -> ManagerWire:
    app = snapshot_manager(controller, monkeypatch, supervisor=MemberSupervisor)
    return ManagerWire(app, timeout=RUNNER_S)


def _sent(wire: ManagerWire, path: str, body: bytes, *, timeout_s: float) -> Exchange:
    """The one exchange, once its request is what the runner sent before."""
    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == ("POST", path)
    assert exchange.body == body
    assert exchange.sent_as == "application/json"
    assert exchange.timeout_s == timeout_s
    return exchange


def _refused(wire: ManagerWire, send: Any, *, code: str) -> tuple[int, bytes, str]:
    with pytest.raises(SandboxManagerError) as raised:
        send(wire.client)
    exchange = wire.last()
    assert raised.value.status_code == exchange.status
    assert not raised.value.owner_readable
    assert exchange.answered_as == {**JSON_ONLY, "x-refusal": code}
    assert raised.value.refusal is not None
    assert raised.value.refusal.code == code
    return exchange.status, exchange.answer, raised.value.message


@pytest.mark.parametrize("run", [None, RUN], ids=["no run", "a run"])
def test_a_profiling_policy(wire, run):
    answer = wire.client.apply_profiling_policy({**PROFILING_POLICY, "run": run})

    sent = b'{"mode":"admin","revision":7,"run":%s}' % _compact(run)
    exchange = _sent(wire, "/profiling-policy", sent, timeout_s=RUNNER_S)
    applied_at, run_id = applied_state()["applied_at"], None if run is None else "run-1"
    assert (exchange.status, exchange.answered_as) == (200, JSON_ONLY)
    assert exchange.answer == (
        b'{"revision":7,"run_id":%s,"applied_at":"%s","accepted":true,"changed":true}'
        % (_compact(run_id), applied_at.encode())
    )
    assert answer == json.loads(exchange.answer)


def test_a_profiling_policy_that_is_applied_already(wire):
    wire.client.apply_profiling_policy(PROFILING_POLICY)
    first = wire.last()

    answer = wire.client.apply_profiling_policy(PROFILING_POLICY)

    assert wire.last().answer == first.answer.replace(b'"changed":true', b'"changed":false')
    assert answer == json.loads(wire.last().answer)


@pytest.mark.parametrize(
    ("changed", "status", "code", "detail"),
    [
        ({"revision": 6}, 409, "conflict", "policy revision 6 is behind the applied 7"),
        ({"revision": -1}, 422, "invalid", "revision must be a non-negative integer"),
        ({"revision": 8, "mode": "another"}, 422, "invalid", "unknown profiling mode"),
        ({"revision": 8, "run": {}}, 422, "invalid", "the run descriptor is unusable"),
    ],
    ids=["behind", "negative", "mode", "run"],
)
def test_a_profiling_policy_that_is_refused(wire, changed, status, code, detail):
    wire.client.apply_profiling_policy(PROFILING_POLICY)

    refused = _refused(
        wire,
        lambda client: client.apply_profiling_policy({**PROFILING_POLICY, **changed}),
        code=code,
    )

    assert refused == (status, _compact({"detail": detail}), detail)
    assert applied_state()["revision"] == 7


def test_the_host_settings(wire):
    answer = wire.client.apply_host_settings({"terminal_max_sessions": 9})

    exchange = _sent(
        wire, "/host-settings", b'{"settings":{"terminal_max_sessions":9}}', timeout_s=5.0
    )
    local = wire.app.state.context.settings.local
    admin = {**default_values(SANDBOX_MANAGER_SETTING_KEYS), "terminal_max_sessions": 9}
    assert (exchange.status, exchange.answered_as) == (200, JSON_ONLY)
    # A whole number and one with a decimal point each go out as they are held.
    assert {type(value) for value in local.values()} == {int, float}
    applied = {key: admin[key] for key in local}
    assert exchange.answer == _compact({"applied": applied, "local": local})
    assert _compact(answer) == exchange.answer


def test_an_archive_policy_that_leaves_archives_off(wire):
    answer = wire.client.apply_sandbox_archive_settings(ARCHIVE_POLICY)

    exchange = _sent(
        wire,
        "/sandbox-archive-settings",
        b'{"settings":{"enabled":false,"revision":7}}',
        timeout_s=5.0,
    )
    assert (exchange.status, exchange.answered_as) == (200, JSON_ONLY)
    assert exchange.answer == (
        b'{"configured":true,"enabled":false,"running":true,"applied_revision":7}'
    )
    assert answer == json.loads(exchange.answer)


def test_an_archive_policy_that_turns_archives_on(wire):
    answer = wire.client.apply_sandbox_archive_settings({**ARCHIVE_POLICY, "enabled": True})

    assert (wire.last().status, wire.last().answered_as) == (200, JSON_ONLY)
    assert json.loads(wire.last().answer) == {
        "configured": True,
        "enabled": True,
        "running": True,
        "applied_revision": 7,
        "pending": 1,
        "uploaded": 2,
        "failed": 0,
        "phases": {"final": {"pending": 1, "uploaded": 2, "failed": 0}},
    }
    assert answer == json.loads(wire.last().answer)


def test_an_archive_policy_that_is_refused(wire, controller, monkeypatch):
    def push(client: Any) -> None:
        client.apply_sandbox_archive_settings(ARCHIVE_POLICY)

    def stale(_settings: Any) -> None:
        raise ValueError("sandbox archive policy revision is stale")

    def unusable(_settings: Any) -> None:
        raise SandboxArchivePolicyError("region is required")

    monkeypatch.setattr(controller, "apply", stale)
    detail = "sandbox archive policy revision is stale"
    assert _refused(wire, push, code="conflict") == (409, _compact({"detail": detail}), detail)
    monkeypatch.setattr(controller, "apply", unusable)
    assert _refused(wire, push, code="invalid") == (
        422,
        b'{"detail":"region is required"}',
        "region is required",
    )
    without = ManagerWire(manager_app(MemberSupervisor()))
    detail = "sandbox manager does not use dynamic sandbox archive settings"
    assert _refused(without, push, code="conflict") == (409, _compact({"detail": detail}), detail)


def test_incidents_that_the_control_plane_stored(wire):
    forgotten = list_everything(wire.app)
    beat = ManagerWire(wire.app, timeout=BEAT_S)

    assert beat.client.confirm_incidents({"asbx_shared": ["incident-1"]}) is None

    exchange = _sent(
        beat,
        "/sandbox-incidents/confirm",
        b'{"confirmed":{"asbx_shared":["incident-1"]}}',
        timeout_s=BEAT_S,
    )
    assert (exchange.status, exchange.answered_as) == (200, JSON_ONLY)
    assert exchange.answer == b'{"confirmed":true}'
    assert forgotten == [{"asbx_shared": ["incident-1"]}]


def _member(thread_id: str) -> bytes:
    return (
        b'{"thread_id":"%s","native_session_id":"native-source","context_status":"live",'
        b'"activation_generation":4,"process_generation":2,"residency_generation":7,'
        b'"resident_state":"live","resident_slot_id":0,"last_settled_job_id":"ajob_source"}'
        % thread_id.encode()
    )


def _group(*, incidents: bytes) -> bytes:
    return (
        b'{"thread_id":"athr_source","origin_thread_id":"athr_source","sandbox_id":"asbx_shared",'
        b'"generation":3,"container_id":"container-shared","container_name":"%s",'
        b'"docker_status":"running","running":true,"group_busy":false,"busy":false,'
        b'"terminal_count":0,"operation_count":0,"snapshotting":false,"activation_generation":4,'
        b'"process_generation":2,"residency_generation":7,"resident_state":"live",'
        b'"resident_slot_id":0,"last_settled_job_id":"ajob_source",'
        b'"native_session_id":"native-source","idle_deadline_monotonic":1900.0,'
        b'"context_status":"live","resident_action":"unknown","stages":[],'
        b'"profiling_call_id":null,"profiling_recorded":false,"profiling_truncated":false,'
        b'"lifecycle_pending":false,"archive_request_id":null,'
        b'"members":[%s,%s],"incidents":%s,"resource_usage":%s,"checkpoint":%s}'
    ) % (
        session_descriptor().container_name.encode(),
        _member("athr_source"),
        _member("athr_child"),
        incidents,
        _compact(USAGE),
        _compact(CHECKPOINT),
    )


def _deliver_archive_policy(wire: ManagerWire) -> None:
    """Until it has one, a manager refuses what is about a chat."""
    wire.client.apply_sandbox_archive_settings(ARCHIVE_POLICY)
    wire.exchanges.clear()


def test_the_inventory(wire):
    _deliver_archive_policy(wire)
    list_everything(wire.app)
    beat = ManagerWire(wire.app, timeout=BEAT_S)

    rows = beat.client.list()

    (exchange,) = beat.exchanges
    assert (exchange.method, exchange.path) == ("GET", "/sandboxes")
    assert (exchange.body, exchange.sent_as, exchange.timeout_s) == (b"", None, BEAT_S)
    assert (exchange.status, exchange.answered_as) == (200, JSON_ONLY)
    assert exchange.answer == (
        b'{"sandboxes":[%s],"unreadable":[{"container_id":"container-odd","name":"chat-odd",'
        b'"sandbox_id":"asbx_odd","generation":"two","reason":"its generation is no number"}],'
        b'"aside":[%s],"loops":%s}'
        % (_group(incidents=_compact([INCIDENT])), _compact(ASIDE), _NO_PASS_YET)
    )
    assert rows == json.loads(exchange.answer)["sandboxes"]


def test_a_row_that_breaks_its_type_costs_only_its_own_sandbox_the_observation(wire, caplog):
    """A listing refused as one would leave the whole host unobserved until that row changed."""
    _deliver_archive_policy(wire)
    list_everything(wire.app)
    wire.client.list()
    good = json.loads(wire.last().answer)["sandboxes"][0]
    secret = "a-value-to-keep"
    bad = {
        **good,
        "sandbox_id": "asbx_bad",
        "generation": secret,
        "members": [{**good["members"][0], "resident_state": secret}],
    }
    del bad["container_id"]
    client = client_over(lambda _: httpx.Response(200, json={"sandboxes": [bad, good]}))

    with caplog.at_level(logging.WARNING, logger="cloud_agent_host.runner"):
        assert client.list() == [good]
        held = SimpleNamespace(client=lambda: contextlib.nullcontext(client))
        rows = host_service._retained_sandbox_heartbeat_rows(held)

    assert rows is not None
    assert [(row["sandbox_id"], len(row["incidents"])) for row in rows] == [("asbx_shared", 1)]
    dropped = caplog.records[0]
    assert dropped.message == "sandbox_inventory_row_dropped"
    assert vars(dropped)["sandbox_id"] == "asbx_bad"
    assert vars(dropped)["wrong"] == [
        "generation:int_parsing",
        "container_id:missing",
        "members.0.resident_state:literal_error",
    ]
    assert secret not in str([vars(record) for record in caplog.records])


@pytest.mark.parametrize(
    ("sent", "read"),
    [
        ({}, {}),
        (
            {
                "loops": {
                    "idle_sweep": 3,
                    "lost_turns": None,
                    "a_later_loop": 1,
                    "run_recorder": "1",
                }
            },
            {"idle_sweep": 3, "lost_turns": None},
        ),
        ({"loops": ["idle_sweep"]}, {}),
    ],
    ids=["an earlier release", "a later release", "no report"],
)
def test_the_loops_of_a_manager_that_is_a_release_apart(wire, sent, read):
    """They never cost the host the rows of its sandboxes."""
    _deliver_archive_policy(wire)
    list_everything(wire.app)
    rows = wire.client.list()
    assert len(rows) == 1
    answer = json.loads(wire.last().answer)
    del answer["loops"]
    answer.update(sent)

    client = client_over(lambda _: httpx.Response(200, json=answer))

    assert client.observe() == HostObservation(rows, read)
    assert Inventory.model_validate(answer).loops == read


def test_an_inventory_of_nothing(wire):
    _deliver_archive_policy(wire)
    wire.app.state.context.supervisor.inventory = lambda **_: ([], ())

    assert wire.client.list() == []
    assert wire.last().answer == (
        b'{"sandboxes":[],"unreadable":[],"aside":[],"loops":%s}' % _NO_PASS_YET
    )


def test_an_inventory_that_docker_did_not_answer(wire):
    _deliver_archive_policy(wire)

    def lost(**_: Any) -> None:
        raise SandboxError("docker did not answer")

    wire.app.state.context.supervisor.inventory = lost

    detail = "docker did not answer"
    refused = _refused(wire, lambda client: client.list(), code="unavailable")
    assert refused == (503, _compact({"detail": detail}), detail)


def test_the_inventory_that_the_control_plane_reads_for_one_chat(wire):
    """The runner never asks for one. The control plane can be a release apart."""
    _deliver_archive_policy(wire)
    list_everything(wire.app)

    def read(**query: str) -> Any:
        headers = {"X-Agent-Workspace-Token": TOKEN}
        return wire._http.get("/sandboxes", params=query, headers=headers)

    answer = read(thread_id="athr_child")
    assert answer.status_code == 200
    assert answer.content == (
        b'{"sandboxes":[%s],"unreadable":[],"aside":[],"loops":%s}'
        % (_group(incidents=b"[]"), _NO_PASS_YET)
    )
    unknown = read(thread_id="athr_other")
    assert (unknown.status_code, unknown.content) == (503, b'{"detail":"unknown member"}')
    nameless = read(thread_id="")
    assert nameless.status_code == 422
    assert nameless.content == (
        b'{"detail":[{"loc":["query","thread_id"],'
        b'"msg":"String should have at least 1 character","type":"string_too_short"}]}'
    )
