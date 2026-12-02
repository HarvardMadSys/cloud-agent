"""A host heartbeat over many retained groups is never refused for its size.

A host lists every retained group it holds on every beat, stopped ones until
their chats are deleted. The control plane refuses a host request body over
``HOST_REQUEST_BODY_MAX_BYTES`` before reading it, and a host whose beats are
refused is counted offline after three intervals. These pin that a beat
carries as many groups as fit and the following beats carry the rest, so no
group is lost; that the row a beat carries of a group still gives the control
plane everything it reads; and that a group's incidents are confirmed only by
the beat that carried them.
"""

from __future__ import annotations

import io
import json
import secrets
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from tests.unit.test_host_pool_api import ADMIN, FakeHostPoolStore, _build_app

from cloud_agent.api import admin_hosts
from cloud_agent_host.service import enrollment, host_service, incident_relay
from cloud_agent_shared.sandbox_incidents import INCIDENTS_ACCEPTED
from cloud_agent_shared.sandbox_manager_wire import HEARTBEAT_MEMBER_FIELDS, MEMBER_FIELDS
from cloud_agent_shared.shared_protocol import (
    HEARTBEAT_RETAINED_MAX_ITEMS,
    HOST_REQUEST_BODY_MAX_BYTES,
)

HOST = "runner-a"


@pytest.fixture(autouse=True)
def _fresh_relay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(incident_relay, "_carried", {})
    monkeypatch.setattr(incident_relay, "_confirmed", {})


def _member(group: int, slot: int, *, running: bool) -> dict[str, Any]:
    """One member as the sandbox manager lists it: the whole manifest."""
    return {
        "thread_id": f"athr_{group:08x}{slot:08x}",
        "native_session_id": f"{group:08x}-{slot:04x}-4c8e-9a51-6f2d8e4b1a77",
        "context_status": "live",
        "activation_generation": 3,
        "process_generation": 3,
        "residency_generation": 2 if running else 0,
        "resident_state": "live" if running else "stopped",
        "resident_slot_id": slot,
        "last_settled_job_id": f"ajob_{group:08x}{slot:08x}",
    }


def _receipt(group: dict[str, Any]) -> dict[str, Any]:
    """The latest checkpoint receipt of ``group``, naming every member."""
    checkpoint_id = secrets.token_hex(16)
    return {
        "checkpoint_id": checkpoint_id,
        "sandbox_id": group["sandbox_id"],
        "generation": group["generation"],
        "container_id": group["container_id"],
        "base_image": "ghcr.io/example-org/sandbox@sha256:" + "a" * 64,
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "object_key": f"cloud-agent/sandbox/v2/{'b' * 64}/g1/{checkpoint_id}.oci.tar",
        "version_id": secrets.token_hex(16),
        "sha256": "c" * 64,
        "size_bytes": 734_003_200,
        "new_layer_bytes": 12_582_912,
        "layer_count": 14,
        "created_at": "2026-11-30T12:00:00+00:00",
        "members": [
            {
                "thread_id": member["thread_id"],
                "native_session_id": member["native_session_id"],
                "last_settled_job_id": member["last_settled_job_id"],
                "context_status": member["context_status"],
            }
            for member in group["members"]
        ],
        "durations_ms": {"commit": 4210, "export": 18234, "upload": 9120},
        "format_version": 1,
        "start_seq": 7,
    }


def _listed(
    index: int,
    *,
    members: int = 1,
    running: bool = False,
    checkpoint: bool = False,
    incidents: int = 0,
) -> dict[str, Any]:
    """One group as the sandbox manager's listing describes it."""
    group: dict[str, Any] = {
        "thread_id": f"athr_{index:08x}{0:08x}",
        "origin_thread_id": f"athr_{index:08x}{0:08x}",
        "sandbox_id": f"asbx_{index:032x}",
        "generation": 1,
        "container_id": f"{index:064x}",
        "running": running,
        "group_busy": False,
        "terminal_count": 0,
        "operation_count": 0,
        "activation_generation": 3,
        "idle_deadline_monotonic": None,
        "shared_live": True,
        "members": [_member(index, slot, running=running) for slot in range(members)],
        "resource_usage": None,
        "incidents": [
            {
                "incident_id": f"inc-{index}-{number}",
                "kind": "browser_crashed",
                "scope": "sandbox",
                "observed_at": 1_800_000_000.0 + number,
                "count": 1,
                "details": {},
            }
            for number in range(incidents)
        ],
    }
    group["checkpoint"] = _receipt(group) if checkpoint else None
    return group


def _beat_rows(monkeypatch: pytest.MonkeyPatch, listing: list[dict[str, Any]]) -> list[dict]:
    """What the host's beat lists of these groups, built by the host itself."""

    class Listing:
        def list(self) -> list[dict[str, Any]]:
            return [dict(row) for row in listing]

        def confirm_incidents(self, confirmed: dict[str, list[str]]) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: Listing())
    rows = host_service._retained_sandbox_heartbeat_rows()
    assert rows is not None
    return rows


class _ControlPlane:
    """``urlopen`` for host requests: each goes to the control plane app itself."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.bodies: list[bytes] = []

    def __call__(self, request: urllib.request.Request, timeout: float | None = None) -> Any:
        body = request.data if isinstance(request.data, bytes) else b""
        self.bodies.append(body)
        response = self.client.post(
            urlsplit(request.full_url).path, content=body, headers=dict(request.header_items())
        )
        if response.status_code >= 400:
            raise urllib.error.HTTPError(
                request.full_url,
                response.status_code,
                response.text,
                {},  # type: ignore[arg-type]
                io.BytesIO(response.content),
            )
        return io.BytesIO(response.content)


class _RecordingStore(FakeHostPoolStore):
    """The host-pool fake, also recording what a beat asks of due stops and incidents."""

    def __init__(self) -> None:
        super().__init__()
        self.due_checks: list[dict[str, Any]] = []
        self.incidents: list[dict[str, Any]] = []

    async def due_thread_sandbox_stops(self, **kwargs: Any) -> list[dict[str, Any] | None]:
        self.due_checks.append(kwargs)
        return [None for _ in kwargs["observations"]]

    async def record_sandbox_incidents(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.incidents.append(kwargs)
        return []

    async def untold_incidents(self, **_kwargs: Any) -> None:
        return None


@pytest.fixture
def control_plane(monkeypatch: pytest.MonkeyPatch):
    """The real host routes over a recording store, and an enrolled host's identity."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-control-secret")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "unit-test-sandbox-manager-secret")

    async def no_audit(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(admin_hosts, "log_admin_action", no_audit)
    monkeypatch.setattr(admin_hosts, "get_client_ip", lambda _request: "127.0.0.1")
    store = _RecordingStore()
    with TestClient(_build_app(store)) as client:
        issued = client.post(
            "/admin/agent/runner-hosts/enroll-token", json={"host": HOST}, headers=ADMIN
        )
        registered = client.post(
            "/v1/agent/host/register",
            json={
                "enroll_token": issued.json()["enroll_token"],
                "name": HOST,
                "slots_total": 3,
                "sandbox_manager_url": "http://sandbox_manager.test:8092",
            },
        )
        assert registered.status_code == 200, registered.text
        forward = _ControlPlane(client)
        monkeypatch.setattr(urllib.request, "urlopen", forward)
        identity = enrollment.HostIdentity(host=HOST, credential=registered.json()["credential"])
        yield store, forward, identity


def _beat(identity: enrollment.HostIdentity, rows: list[dict[str, Any]]) -> None:
    enrollment.heartbeat(base_url="http://testserver", identity=identity, retained_sandboxes=rows)


def _observed(store: FakeHostPoolStore) -> list[str]:
    return [observation["sandbox_id"] for observation in store.sandbox_observations]


# -- the body limit ------------------------------------------------------------------


def test_groups_past_one_beats_body_go_on_the_next_and_none_is_refused(monkeypatch, control_plane):
    """The 8 MiB cliff: one beat used to list every group and was refused whole."""
    store, forward, identity = control_plane
    listing = [_listed(index, members=128, checkpoint=True) for index in range(300)]
    rows = _beat_rows(monkeypatch, listing)
    every = {row["sandbox_id"] for row in rows}
    # Listed in one body, as before, the beat would be refused before it is read.
    assert len(enrollment._encode({"retained_sandboxes": rows})) > HOST_REQUEST_BODY_MAX_BYTES

    _beat(identity, rows)
    first = _observed(store)
    assert 0 < len(first) < len(rows)
    _beat(identity, rows)
    second = _observed(store)[len(first) :]
    _beat(identity, rows)
    third = _observed(store)[len(first) + len(second) :]

    # Every beat was answered and within the limit. Each carried the groups
    # after the last one the beat before carried, in sandbox-id order and round
    # again, as many as fit; so the first two between them carried them all.
    assert len(forward.bodies) == 3
    assert all(len(body) <= HOST_REQUEST_BODY_MAX_BYTES for body in forward.bodies)
    order = sorted(every)
    circular = order + order + order
    assert first == circular[: len(first)]
    assert second == circular[len(first) : len(first) + len(second)]
    start = (len(first) + len(second)) % len(order)
    assert third == circular[start : start + len(third)]
    assert set(first) | set(second) == every


def test_a_host_back_under_the_limit_lists_every_group_again(monkeypatch, control_plane):
    store, _forward, identity = control_plane
    rows = _beat_rows(
        monkeypatch, [_listed(index, members=128, checkpoint=True) for index in range(300)]
    )
    _beat(identity, rows)
    assert identity.retained_resume_after is not None

    store.sandbox_observations.clear()
    _beat(identity, rows[:100])

    assert _observed(store) == [row["sandbox_id"] for row in rows[:100]]
    assert identity.retained_resume_after is None


def test_a_beat_that_is_not_answered_leaves_its_groups_to_the_next(monkeypatch, control_plane):
    store, forward, identity = control_plane
    rows = _beat_rows(
        monkeypatch, [_listed(index, members=128, checkpoint=True) for index in range(300)]
    )
    _beat(identity, rows)
    after_first = identity.retained_resume_after
    carried_first = len(store.sandbox_observations)
    lost: list[bytes] = []

    def reset(request: urllib.request.Request, timeout: float | None = None) -> Any:
        lost.append(request.data if isinstance(request.data, bytes) else b"")
        raise ConnectionResetError(104, "Connection reset by peer")

    monkeypatch.setattr(urllib.request, "urlopen", reset)
    with pytest.raises(enrollment.EnrollmentError):
        _beat(identity, rows)
    assert identity.retained_resume_after == after_first

    monkeypatch.setattr(urllib.request, "urlopen", forward)
    _beat(identity, rows)
    # The groups the lost beat carried are exactly what the next one carries.
    assert forward.bodies[-1] == lost[0]
    assert set(_observed(store)[carried_first:]) == {
        row["sandbox_id"] for row in json.loads(lost[0])["retained_sandboxes"]
    }
    assert {row["sandbox_id"] for row in rows} == set(_observed(store))


def test_more_groups_than_one_beat_may_list_go_on_the_next(monkeypatch, control_plane):
    """A host holding more groups than a beat may list used to report only the first."""
    store, forward, identity = control_plane
    listing = [_listed(index) for index in range(HEARTBEAT_RETAINED_MAX_ITEMS + 50)]
    rows = _beat_rows(monkeypatch, listing)

    _beat(identity, rows)
    assert len(store.sandbox_observations) == HEARTBEAT_RETAINED_MAX_ITEMS
    _beat(identity, rows)

    assert set(_observed(store)) == {group["sandbox_id"] for group in listing}
    assert len(forward.bodies) == 2


def test_a_row_no_beat_could_carry_does_not_hold_up_the_rest() -> None:
    rows = [{"sandbox_id": f"asbx_{index}", "pad": "x" * 100} for index in range(4)]
    rows[1]["pad"] = "x" * 10_000
    room = 3 * len(enrollment._encode(rows[0])) + 3

    carried, resume = enrollment._fit_retained(rows, room=room, resume_after=None)
    assert [row["sandbox_id"] for row in carried] == ["asbx_0", "asbx_2", "asbx_3"]
    assert resume == "asbx_3"
    carried, resume = enrollment._fit_retained(rows, room=room, resume_after=resume)
    assert [row["sandbox_id"] for row in carried] == ["asbx_0", "asbx_2", "asbx_3"]


# -- incidents -----------------------------------------------------------------------


class _SandboxManager:
    def __init__(self) -> None:
        self.calls: list[dict[str, list[str]]] = []

    def confirm_incidents(self, confirmed: dict[str, list[str]]) -> None:
        self.calls.append(confirmed)


def test_a_groups_incidents_are_confirmed_only_by_the_beat_that_carried_them(monkeypatch):
    listing = [_listed(index, members=128, checkpoint=True, incidents=2) for index in range(300)]
    rows = _beat_rows(monkeypatch, listing)
    carried: list[str] = []

    def answer(url: str, body: dict[str, Any], *, bearer: str = "") -> dict[str, Any]:
        carried.extend(row["sandbox_id"] for row in body["retained_sandboxes"])
        return {
            "status": "online",
            "incidents": INCIDENTS_ACCEPTED,
            "runtime_downloads": [],
            "runtime_registry_url": "",
        }

    monkeypatch.setattr(enrollment, "_post", answer)
    enrollment.heartbeat(
        base_url="http://cp",
        identity=enrollment.HostIdentity(host=HOST, credential="c"),
        retained_sandboxes=rows,
    )
    sandbox_manager = _SandboxManager()
    incident_relay.confirm(sandbox_manager)  # type: ignore[arg-type]

    assert 0 < len(carried) < len(rows)
    assert sandbox_manager.calls == [
        {
            sandbox_id: [f"inc-{int(sandbox_id[5:], 16)}-{n}" for n in range(2)]
            for sandbox_id in carried
        }
    ]


# -- what each row carries -----------------------------------------------------------


def test_every_field_the_control_plane_reads_still_arrives(monkeypatch, control_plane):
    """The beat sends of each member only what the control plane reads.

    The same beat with the listing's whole member manifest, as hosts sent it
    before, asks the store for exactly the same things.
    """
    store, _forward, identity = control_plane
    listing = [
        _listed(0, members=3, running=True),
        _listed(1, members=2, running=False, checkpoint=True),
        _listed(2, members=1, running=True, incidents=1),
    ]
    listing[0]["members"][2]["resident_state"] = "lost"
    listing[1]["members"][0]["residency_generation"] = 5
    rows = _beat_rows(monkeypatch, listing)
    assert all(
        set(member) == set(HEARTBEAT_MEMBER_FIELDS) for row in rows for member in row["members"]
    )
    assert set(HEARTBEAT_MEMBER_FIELDS) <= set(MEMBER_FIELDS)
    asked: list[tuple[Any, ...]] = []
    for beat in (
        rows,
        [
            {**row, "shared_live": True, "members": listed["members"]}
            for row, listed in zip(rows, listing, strict=True)
        ],
    ):
        for recorded in (store.sandbox_observations, store.beat_batches, store.release_calls):
            recorded.clear()
        store.checkpoints.clear()
        store.due_checks.clear()
        store.incidents.clear()
        _beat(identity, beat)
        asked.append(
            (
                list(store.sandbox_observations),
                list(store.beat_batches),
                list(store.release_calls),
                list(store.checkpoints),
                list(store.due_checks),
                list(store.incidents),
            )
        )

    assert asked[0] == asked[1]
    observations, beats, releases, checkpoints, due_checks, incidents = asked[0]
    assert len(observations) == 3 and beats and releases and checkpoints and incidents
    assert len(due_checks[0]["observations"]) == 2
