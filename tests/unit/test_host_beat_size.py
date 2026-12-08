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
import itertools
import json
import random
import secrets
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any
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

if TYPE_CHECKING:
    import logging

HOST = "runner-a"
#: What every heartbeat answer carries, for a test that answers the beat itself.
_ANSWERED: dict[str, Any] = {
    "status": "online",
    "runtime_downloads": [],
    "runtime_registry_url": "",
    "sandbox_archive_settings": {"enabled": False},
}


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
    beat_client = host_service._HostBeatSandboxManager()
    rows = host_service._retained_sandbox_heartbeat_rows(beat_client)
    beat_client.close()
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
    """One full beat: it carries every receipt, held or not, so it is the largest a host sends.

    What other beats leave out is pinned in ``test_host_beat_receipts.py``.
    """
    identity.partial_beats_left = 0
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
    """The rest fit without it, so the beat lists them as before, and nothing rotates."""
    rows = [{"sandbox_id": f"asbx_{index}", "pad": "x" * 100} for index in range(4)]
    rows[1]["pad"] = "x" * 10_000
    room = 3 * len(enrollment._encode(rows[0])) + 3

    fit = enrollment._fit_retained(rows, room=room, resume_after=None, running_resume_after=None)

    assert [row["sandbox_id"] for row in fit.rows] == ["asbx_0", "asbx_2", "asbx_3"]
    assert (fit.resume_after, fit.running_resume_after) == (None, None)
    assert fit.oversized == [("asbx_1", len(enrollment._encode(rows[1])) + 1)]


def _events(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if getattr(record, "event", None) == event]


def test_a_row_too_large_for_any_beat_is_logged_when_the_set_of_them_changes(monkeypatch, caplog):
    """Not on every beat (#1290 review): the same rows at every interval said nothing new."""
    rows: list[dict[str, Any]] = [
        {"sandbox_id": f"asbx_{index}", "running": False} for index in range(3)
    ]
    rows.insert(1, {"sandbox_id": "asbx_huge", "pad": "x" * (HOST_REQUEST_BODY_MAX_BYTES + 1)})
    larger: dict[str, Any] = {
        "sandbox_id": "asbx_larger",
        "pad": "x" * (HOST_REQUEST_BODY_MAX_BYTES + 2),
    }
    sent: list[list[str]] = []

    def answer(url: str, body: dict[str, Any], *, bearer: str = "") -> dict[str, Any]:
        sent.append([row["sandbox_id"] for row in body["retained_sandboxes"]])
        return dict(_ANSWERED)

    monkeypatch.setattr(enrollment, "_post", answer)
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    for listing in (rows, rows, [*rows, larger], rows[:1], rows):
        enrollment.heartbeat(base_url="http://cp", identity=identity, retained_sandboxes=listing)

    assert sent[:2] == [["asbx_0", "asbx_1", "asbx_2"]] * 2
    assert identity.retained_resume_after is None
    huge, too_large = (len(enrollment._encode(rows[1])) + 1, len(enrollment._encode(larger)) + 1)
    logged = _events(caplog, "agent_host_heartbeat_row_too_large")
    assert [(record.sandbox_id, record.bytes) for record in logged] == [  # type: ignore[attr-defined]
        ("asbx_huge", huge),
        ("asbx_huge", huge),
        ("asbx_larger", too_large),
        ("asbx_huge", huge),
    ]
    assert not _events(caplog, "agent_host_heartbeat_split")


# -- running groups first ------------------------------------------------------------


def test_every_beat_carries_each_running_group_however_many_stopped_groups_wait(
    monkeypatch, control_plane
):
    """A live member's residency is renewed only by a beat that carries its group.

    Three beats' worth of stopped groups by count alone, and every beat still
    carries, and renews, each live group.
    """
    store, _forward, identity = control_plane
    stopped = 3 * HEARTBEAT_RETAINED_MAX_ITEMS
    listing = [_listed(index) for index in range(stopped)]
    listing += [_listed(stopped + index, running=True) for index in range(16)]
    rows = _beat_rows(monkeypatch, listing)
    live = {
        (member["thread_id"], member["residency_generation"])
        for row in rows
        if row["running"]
        for member in row["members"]
    }
    running = {row["sandbox_id"] for row in rows if row["running"]}

    seen = 0
    for beat in range(4):
        _beat(identity, rows)
        carried = _observed(store)[seen:]
        seen = len(store.sandbox_observations)
        assert running <= set(carried), f"beat {beat} left a running group out"
        assert len(carried) == HEARTBEAT_RETAINED_MAX_ITEMS
        assert set(store.beat_batches[beat]) == live
    assert set(_observed(store)) == {group["sandbox_id"] for group in listing}
    assert identity.running_resume_after is None


def test_running_groups_take_turns_only_when_they_overflow_what_the_stopped_floor_leaves(
    monkeypatch, caplog
):
    running = [
        {"sandbox_id": f"asbx_r{index:05d}", "running": True}
        for index in range(HEARTBEAT_RETAINED_MAX_ITEMS + 10)
    ]
    stopped = [{"sandbox_id": f"asbx_s{index}", "running": False} for index in range(5)]
    sent: list[list[str]] = []

    def answer(url: str, body: dict[str, Any], *, bearer: str = "") -> dict[str, Any]:
        sent.append([row["sandbox_id"] for row in body["retained_sandboxes"]])
        return dict(_ANSWERED)

    monkeypatch.setattr(enrollment, "_post", answer)
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    for _ in range(2):
        enrollment.heartbeat(
            base_url="http://cp", identity=identity, retained_sandboxes=running + stopped
        )

    # Running groups in turn, between the two beats every one of them, and every
    # stopped group on each: the floor is never more than they could use.
    assert all(len(beat) == HEARTBEAT_RETAINED_MAX_ITEMS for beat in sent)
    assert all(beat[-len(stopped) :] == [row["sandbox_id"] for row in stopped] for beat in sent)
    assert set(sent[0]) | set(sent[1]) == {row["sandbox_id"] for row in running + stopped}
    assert len(_events(caplog, "agent_host_heartbeat_running_split")) == 1
    assert identity.running_resume_after is not None
    # Once they fit again, every running group goes on every beat, and the
    # stopped ones in the room left.
    enrollment.heartbeat(
        base_url="http://cp", identity=identity, retained_sandboxes=running[:100] + stopped
    )
    assert sent[-1] == [row["sandbox_id"] for row in running[:100] + stopped]
    assert identity.running_resume_after is None


# -- rows that do not fit what is left -------------------------------------------------


def _padded(sandbox_id: str, size: int, *, running: bool = False) -> dict[str, Any]:
    """A retained row whose encoded size, with its comma, is exactly ``size`` bytes."""
    row: dict[str, Any] = {"sandbox_id": sandbox_id, "pad": ""}
    if running:
        row["running"] = True
    row["pad"] = "x" * (size - len(enrollment._encode(row)) - 1)
    return row


def _size(row: dict[str, Any]) -> int:
    return len(enrollment._encode(row)) + 1


def _beats(rows: list[dict[str, Any]], room: int, beats: int) -> list[list[str]]:
    """The sandbox ids each of ``beats`` answered beats in a row carries of ``rows``."""
    carried: list[list[str]] = []
    resume_after = running_resume_after = None
    for _ in range(beats):
        fit = enrollment._fit_retained(
            rows, room=room, resume_after=resume_after, running_resume_after=running_resume_after
        )
        resume_after, running_resume_after = fit.resume_after, fit.running_resume_after
        carried.append([row["sandbox_id"] for row in fit.rows])
    return carried


def _room() -> int:
    """The room a beat with nothing else in it leaves for retained rows."""
    return HOST_REQUEST_BODY_MAX_BYTES - len(enrollment._encode({"retained_sandboxes": []}))


def _fit_beats(
    identity: enrollment.HostIdentity, *listings: list[dict[str, Any]]
) -> list[list[str]]:
    """Each listing's beat, answered, as the sandbox ids it carries."""
    carried = []
    for listing in listings:
        body: dict[str, Any] = {}
        fit = enrollment._fit_beat(body, listing, identity)
        assert fit is not None
        identity.retained_resume_after = fit.resume_after
        identity.running_resume_after = fit.running_resume_after
        carried.append([row["sandbox_id"] for row in body["retained_sandboxes"]])
    return carried


def test_a_stopped_row_too_large_for_the_room_running_groups_leave_holds_up_none_behind_it(
    caplog,
):
    """#1290 review (Codex): 1,000 bytes, a 743-byte running group, stopped rows of 294 then 35.

    Stopping at the 294-byte row carried only the running group on every beat.
    """
    rows = [_padded("a", 743, running=True), _padded("b", 294), _padded("c", 35)]
    assert _beats(rows, 1_000, 3) == [["a", "c"]] * 3
    # The same 257 bytes left in a real beat, where the row that cannot go is
    # logged once it has lasted.
    rows[0] = _padded("a", _room() - 257, running=True)
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    steady = enrollment.UNFIT_STEADY_BEATS
    assert _fit_beats(identity, *[rows] * (steady - 1)) == [["a", "c"]] * (steady - 1)
    assert not _events(caplog, "agent_host_heartbeat_row_crowded_out")
    assert _fit_beats(identity, *[rows] * (steady + 2)) == [["a", "c"]] * (steady + 2)
    logged = _events(caplog, "agent_host_heartbeat_row_crowded_out")
    assert [(record.sandbox_id, record.bytes, record.room) for record in logged] == [  # type: ignore[attr-defined]
        ("b", 294, 257)
    ]
    assert not _events(caplog, "agent_host_heartbeat_row_too_large")
    assert not _events(caplog, "agent_host_heartbeat_stopped_starved")


def test_a_row_passed_over_for_smaller_ones_leads_the_next_beat() -> None:
    """Resuming after the last row taken would carry 60 and 40 of 100 bytes forever, never 50."""
    rows = [_padded("a", 60), _padded("b", 50), _padded("c", 40)]
    assert _beats(rows, 100, 4) == [["a", "c"], ["b", "c"]] * 2


def test_every_stopped_row_that_fits_each_beats_room_goes_within_as_many_beats_as_can_go():
    """Running groups come and go between beats, so the room they leave moves (#1294 review).

    A stopped row that fits the room of every beat goes within as many beats as
    there are stopped rows that fit any beat's; one that fits only some beats'
    room has no such bound.
    """
    for seed in range(200):
        draw = random.Random(seed)
        running = [
            _padded(f"r{index}", draw.randint(50, 300), running=True)
            for index in range(draw.randint(0, 6))
        ]
        stopped = [
            _padded(f"s{index:02d}", draw.randint(40, 2_000))
            for index in range(draw.randint(2, 30))
        ]
        resume_after = running_resume_after = None
        beats: list[set[str]] = []
        lefts: list[int] = []
        for _ in range(60):
            live = [row for row in running if draw.random() < 0.5]
            fit = enrollment._fit_retained(
                live + stopped,
                room=2_000,
                resume_after=resume_after,
                running_resume_after=running_resume_after,
            )
            resume_after, running_resume_after = fit.resume_after, fit.running_resume_after
            beats.append({row["sandbox_id"] for row in fit.rows})
            lefts.append(2_000 - sum(_size(row) for row in live))
            assert {row["sandbox_id"] for row in live} <= beats[-1], seed
            assert all(
                _size(row) <= lefts[-1] for row in stopped if row["sandbox_id"] in beats[-1]
            ), seed
        due = {row["sandbox_id"] for row in stopped if _size(row) <= min(lefts)}
        bound = sum(1 for row in stopped if _size(row) <= max(lefts))
        for start in range(len(beats) - bound + 1):
            window = set().union(*beats[start : start + bound])
            assert due <= window, f"seed {seed}: {sorted(due - window)} waited {bound} beats"


def test_running_groups_filling_a_beat_leave_stopped_groups_their_floor() -> None:
    """Running groups that left under a hundredth of a beat kept every stopped group off it.

    Now stopped groups go in the floor on every beat, and each running group
    still goes at least every other beat: 60 s at the 30 s beat interval, half
    the shortest residency lease (120 s).
    """
    for seed in range(100):
        draw = random.Random(seed)
        room = draw.choice([1_000, 5_000, 20_000])
        floor = room // enrollment.STOPPED_FLOOR_SHARE
        weights = [draw.random() + 0.05 for _ in range(draw.randint(2, 30))]
        total = draw.randint(room - floor + 1, room)
        sizes = [max(60, int(total * weight / sum(weights))) for weight in weights]
        if not room - floor < sum(sizes) <= room:
            continue
        running = [_padded(f"r{index:02d}", size, running=True) for index, size in enumerate(sizes)]
        stopped = [_padded(f"s{index}", draw.randint(40, max(41, floor))) for index in range(5)]
        beats = _beats(running + stopped, room, 12)
        assert all(set(carried) & {row["sandbox_id"] for row in stopped} for carried in beats)
        for row in running:
            went = [index for index, carried in enumerate(beats) if row["sandbox_id"] in carried]
            assert went[0] <= 1 and all(b - a <= 2 for a, b in itertools.pairwise(went)), seed
            assert went[-1] >= len(beats) - 2, seed


def _logged_beats(
    caplog: pytest.LogCaptureFixture,
    identity: enrollment.HostIdentity,
    listings: list[list[dict[str, Any]]],
    room: int,
) -> list[list[str]]:
    """Each listing's beat in ``room`` bytes, answered, as the warnings it logged."""
    logged = []
    for listing in listings:
        before = len(caplog.records)
        fit = enrollment._fit_retained(
            listing,
            room=room,
            resume_after=identity.retained_resume_after,
            running_resume_after=identity.running_resume_after,
        )
        enrollment._log_unfit(identity, fit, room)
        identity.retained_resume_after = fit.resume_after
        identity.running_resume_after = fit.running_resume_after
        logged.append([getattr(record, "event", "") for record in caplog.records[before:]])
    return logged


def test_beats_that_carry_no_stopped_group_are_logged_once_they_last(caplog):
    """Logged when it has lasted, and again only after as long without it.

    One beat in between that carries a stopped group neither ends it nor logs it again.
    """
    steady = enrollment.UNFIT_STEADY_BEATS
    running = [_padded("r", 9_900, running=True)]
    larger = [_padded("s1", 101), _padded("s2", 102)]
    starving = running + larger
    fed = [*starving, _padded("s3", 90)]
    phases = [(starving, steady), (fed, 1), (starving, steady), (fed, steady), (starving, steady)]
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    logged = _logged_beats(
        caplog, identity, [listing for listing, beats in phases for _ in range(beats)], 10_000
    )
    news = ["agent_host_heartbeat_row_crowded_out"] * 2 + ["agent_host_heartbeat_stopped_starved"]
    assert {beat: events for beat, events in enumerate(logged) if events} == {
        steady - 1: news,
        4 * steady: ["agent_host_heartbeat_stopped_starved"],
    }
    starved = _events(caplog, "agent_host_heartbeat_stopped_starved")
    assert [(record.waiting, record.room) for record in starved] == [(2, 100)] * 2  # type: ignore[attr-defined]
    crowded = _events(caplog, "agent_host_heartbeat_row_crowded_out")
    assert [record.sandbox_id for record in crowded] == ["s1", "s2"]  # type: ignore[attr-defined]


def test_a_row_on_the_edge_of_the_room_running_groups_leave_in_turn_is_logged_once_it_lasts(
    caplog,
):
    """#1294 review: running groups taking turns leave 110 bytes, then 1,000, and so on.

    A 500-byte stopped row fitting every other beat was logged as crowded out,
    and the beat as starved, at every crossing. Each is now logged once when it
    has lasted, and again only after as long without it.
    """
    steady = enrollment.UNFIT_STEADY_BEATS
    turns = [_padded("ra", 9_890, running=True), _padded("rb", 9_000, running=True)]
    row = _padded("s", 500)
    alternating, crowding, roomy = [*turns, row], [turns[0], row], [turns[1], row]
    assert [
        fit.left
        for fit in (
            enrollment._fit_retained(
                alternating, room=10_000, resume_after=None, running_resume_after=after
            )
            for after in (None, "ra")
        )
    ] == [110, 1_000]
    phases = [
        (alternating, 3 * steady),
        (crowding, 3 * steady),
        (alternating, 3 * steady),
        (roomy, steady),
        (crowding, steady),
    ]
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    logged = _logged_beats(
        caplog, identity, [listing for listing, beats in phases for _ in range(beats)], 10_000
    )
    news = ["agent_host_heartbeat_row_crowded_out", "agent_host_heartbeat_stopped_starved"]
    assert {beat: events for beat, events in enumerate(logged) if events} == {
        4 * steady - 1: news,
        11 * steady - 1: news,
    }
    crowded = _events(caplog, "agent_host_heartbeat_row_crowded_out")
    assert [(record.sandbox_id, record.bytes, record.room) for record in crowded] == [  # type: ignore[attr-defined]
        ("s", 500, 110)
    ] * 2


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
            "sandbox_archive_settings": {"enabled": False},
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


def test_an_answer_confirms_no_incident_an_unanswered_beat_carried(monkeypatch):
    """A beat that got no answer, then a listing that failed before confirming.

    The next beat lists no groups; its ``accepted`` must not confirm the rows
    the unanswered beat carried, which the control plane never stored.
    """
    rows = [{"sandbox_id": "asbx_1", "incidents": [{"incident_id": "inc-1"}]}]
    answers: list[Any] = [
        enrollment.EnrollmentError("connection reset"),
        {**_ANSWERED, "incidents": INCIDENTS_ACCEPTED},
        {**_ANSWERED, "incidents": INCIDENTS_ACCEPTED},
    ]

    def answer(url: str, body: dict[str, Any], *, bearer: str = "") -> dict[str, Any]:
        reply = answers.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(enrollment, "_post", answer)
    identity = enrollment.HostIdentity(host=HOST, credential="c")
    sandbox_manager = _SandboxManager()
    with pytest.raises(enrollment.EnrollmentError):
        enrollment.heartbeat(base_url="http://cp", identity=identity, retained_sandboxes=rows)
    enrollment.heartbeat(base_url="http://cp", identity=identity, retained_sandboxes=None)
    incident_relay.confirm(sandbox_manager)  # type: ignore[arg-type]
    assert sandbox_manager.calls == []

    # Carried again and answered, they are confirmed.
    enrollment.heartbeat(base_url="http://cp", identity=identity, retained_sandboxes=rows)
    incident_relay.confirm(sandbox_manager)  # type: ignore[arg-type]
    assert sandbox_manager.calls == [{"asbx_1": ["inc-1"]}]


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
        [{**row, "members": listed["members"]} for row, listed in zip(rows, listing, strict=True)],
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
