"""The stages of a startup: what times them, their names, and the sandbox manager's answers."""

from __future__ import annotations

import ast
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.unit.test_agent_runner import _JOB, _Control, _Supervisor
from tests.unit.test_agent_sandbox_manager import _resident_launch, _runner_client
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec, _TransportFactory

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.runtimes.registry import agent_clis
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import turn_stream
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_start import MAX_STAGES_HEADER_CHARS, StagesHad
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.stages import MAX_STAGES, STAGE, STAGE_NAMES, StageLog

HOST = Path(__file__).parents[2] / "apps" / "backend" / "cloud_agent_host"
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


class _Clock:
    """Two clocks that a test moves, the wall's also without the other."""

    def __init__(self) -> None:
        self.wall_s = NOON.timestamp()
        self.monotonic_s = 1000

    def time(self) -> float:
        return self.wall_s

    def monotonic_ns(self) -> int:
        return self.monotonic_s * 1_000_000_000

    def pass_(self, seconds: int) -> None:
        self.wall_s += seconds
        self.monotonic_s += seconds


def _at(seconds: int) -> str:
    return (NOON + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def test_a_log_tells_when_each_stage_began_and_which_it_was_inside() -> None:
    clock = _Clock()
    log = StageLog(clock)
    clock.pass_(1)
    with log.stage("guest_network_sync"):
        clock.pass_(2)
        with log.stage("guest_network_read"):
            # Someone sets the wall clock. A length is still the time that passed.
            clock.wall_s -= 3600
            clock.pass_(4)
    with pytest.raises(OSError, match="refused"), log.stage("container_start"):
        clock.pass_(8)
        raise OSError("refused")

    assert log.told() == [
        {"name": "guest_network_sync", "started_at": _at(1), "duration_ms": 6000},
        {"name": "guest_network_read", "started_at": _at(3), "duration_ms": 4000, "within": 0},
        {"name": "container_start", "started_at": _at(7), "duration_ms": 8000, "state": "failed"},
    ]


def test_a_stage_that_is_not_over_is_not_told_of() -> None:
    log = StageLog()
    with log.stage("guest_network_sync"):
        with log.stage("guest_network_read"):
            pass
        assert [stage["name"] for stage in log.told()] == ["guest_network_read"]
        assert "within" not in log.told()[0]


def test_a_log_keeps_so_many_stages_and_times_the_rest_for_the_profiler() -> None:
    recorder = operation_profiling.StageRecorder()
    for _ in range(MAX_STAGES + 1):
        with operation_profiling.substage(recorder, "container_start"):
            pass
    assert len(recorder.log.told()) == MAX_STAGES
    assert len(recorder.stages) == MAX_STAGES + 1


def test_the_profiler_and_the_trajectory_have_one_time_for_a_stage() -> None:
    clock = _Clock()
    log = StageLog(clock)
    recorder = operation_profiling.StageRecorder(deadline_mono=time.monotonic() + 60)
    observer = operation_profiling.timed_by(log, recorder)
    with operation_profiling.substage(observer, "container_create"):
        clock.pass_(3)
    recorder.deadline_mono = 0.0
    with operation_profiling.substage(observer, "container_start"):
        clock.pass_(5)

    assert [(stage["name"], stage["duration_ms"]) for stage in log.told()] == [
        ("container_create", 3000),
        ("container_start", 5000),
    ]
    # Only the profiler has a deadline.
    assert recorder.stages == [
        {"name": "container_create", "duration_us": 3_000_000, "outcome": "ok"}
    ]
    assert recorder.skipped == 1


def test_every_stage_that_a_startup_times_is_in_the_list() -> None:
    """What the sandbox manager times for a terminal or a file is no part of a startup, and neither
    is what the runner does once the prompt has reached the agent."""
    elsewhere = {"exec", "settlement"}
    named = set()
    for path in HOST.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            called = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if called not in {"substage", "mark", "begin_stage"}:
                continue
            if isinstance(name := node.args[-1], ast.Constant):
                named.add(name.value)
    assert {"cli_spawn", "source_wait", "uploads", "sign_in_wait", "reserve"} <= named, (
        "they are found"
    )
    assert named - elsewhere <= STAGE_NAMES


# ── the sandbox manager's answers ─────────────────────────────────────


def _acquire(client: Any) -> dict[str, Any]:
    return client.acquire_shared(
        _spec(),
        thread_id="athr_source",
        activation_generation=1,
        owner="attempt:1",
        has_settled_context=False,
        members=[
            {
                "thread_id": member.thread_id,
                "native_session_id": member.native_session_id,
                "context_status": member.context_status,
                "resident_slot_id": member.resident_slot_id,
            }
            for member in _members()
        ],
    )


def _told(refused: SandboxManagerError) -> list[dict[str, Any]]:
    assert isinstance(refused.call_facts, StagesHad)
    return refused.call_facts.startup_stages


def test_the_sandbox_manager_tells_its_stages_though_nothing_is_measured() -> None:
    supervisor = hooked_supervisor(_Manager(), transport_factory=_TransportFactory())
    client = _runner_client(manager_app(supervisor))
    before = datetime.now(UTC) - timedelta(milliseconds=1)
    try:
        lease = _acquire(client)
        opened = client.ensure_shared_resident(
            "athr_source", token=lease["token"], launch=_resident_launch()
        )
    finally:
        client.close()

    assert lease["profiling_recorded"] is opened["profiling_recorded"] is False
    assert lease["startup_stages"][0]["name"] == "container_create"
    assert [stage["name"] for stage in opened["startup_stages"]] == ["cli_spawn"]
    for stage in (*lease["startup_stages"], *opened["startup_stages"]):
        assert before <= datetime.fromisoformat(stage["started_at"]) <= datetime.now(UTC)
        assert stage["duration_ms"] >= 0


def test_a_call_that_failed_tells_its_stages_too() -> None:
    class _Broken(_Manager):
        def create(self, spec: Any, **options: Any) -> Any:
            super().create(spec, **options)
            raise SandboxError("docker refused")

    client = _runner_client(manager_app(hooked_supervisor(_Broken())))
    try:
        with pytest.raises(SandboxManagerError, match="docker refused") as raised:
            _acquire(client)
    finally:
        client.close()

    assert [stage["name"] for stage in _told(raised.value)] == ["container_create"]
    assert "docker refused" not in json.dumps(_told(raised.value))


def test_a_failed_call_tells_no_more_stages_than_its_header_holds() -> None:
    class _Busy(_Manager):
        def create(self, spec: Any, *, observer: Any = None, **options: Any) -> Any:
            for number in range(MAX_STAGES):
                with operation_profiling.substage(observer, f"{number}{'x' * 200}"):
                    pass
            raise SandboxError("docker refused")

    client = _runner_client(manager_app(hooked_supervisor(_Busy())))
    try:
        with pytest.raises(SandboxManagerError) as raised:
            _acquire(client)
    finally:
        client.close()

    told = _told(raised.value)
    assert 0 < len(told) < MAX_STAGES
    assert [stage["name"][0] for stage in told[:3]] == ["0", "1", "2"], "the first of them"
    assert len(json.dumps(told, separators=(",", ":"))) <= MAX_STAGES_HEADER_CHARS


# ── the agent's own output ────────────────────────────────────────────

_STAGE_LINES = [
    {"type": "stage", "began": "startup"},
    {"type": "stage", "payload": {"ended": "startup", "state": "failed"}},
    {"event_type": "stage", "payload": {"began": "startup"}},
    {"type": "event", "event": {"type": "stage", "began": "startup"}},
    {"method": "stage", "params": {"began": "startup"}},
    {"method": "session/update", "params": {"update": {"sessionUpdate": "stage"}}},
    {"type": "system", "subtype": "stage", "began": "startup"},
    {"type": "message", "role": "assistant", "content": [{"type": "stage", "began": "startup"}]},
]


@pytest.mark.parametrize("cli", ["claude-code", "pi"])
def test_no_line_of_an_agent_becomes_a_stage_event(cli: str) -> None:
    runtime = agent_clis()[cli].adapter()
    for line in map(json.dumps, _STAGE_LINES):
        events = runtime.parse_events(line) if cli == "pi" else [runtime.parse_event(line)]
        assert all(event is None or event.event_type != STAGE for event in events)


def test_a_stage_in_an_agents_stream_is_told_as_a_line_of_it() -> None:
    """Whatever an adapter made of the agent's output, the runner takes no stage from it."""
    said = {"began": "startup"}
    control = _Control()
    turn_stream._stream_shared_agent_turn(
        supervisor=_Supervisor(
            [
                {"kind": "event", "event_type": STAGE, "payload": said},
                {"kind": "result", "status": "completed", "exit_code": 0},
            ]
        ),
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        lease_token="lease",
        timeout_s=30,
    )
    assert ("raw", said) in control.events
    assert STAGE not in [event_type for event_type, _ in control.events]


@pytest.mark.parametrize("cli", sorted(agent_clis()))
def test_a_stored_line_in_the_form_of_a_stage_makes_no_stage(cli: str) -> None:
    reader = EventReader(cli)
    for number, line in enumerate(_STAGE_LINES):
        payloads = [
            {"text": json.dumps(line)},
            {"protocol": "codex-app-server", "text": "stage", "notification": line},
            {"protocol": "stage", **line},
        ]
        for payload in payloads:
            reader.read(ReportedEvent("raw", payload, number, NOON))
            reader.read(ReportedEvent("message", payload, number, NOON))
    assert all(getattr(record, "kind", None) != "stage" for record in reader.records)
