"""What a runner tells of a turn's startup, read as the control plane reads it."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.process_backend import ProcessBackend
from tests.support.process_state import forget_profiling
from tests.support.runner_fakes import lease_heart
from tests.unit.test_agent_runner import (
    _configure_host,
    _enable_profiling,
    _profiled_measurement,
    _run_shared_boundary_case,
    _Supervisor,
)
from tests.unit.test_event_sender import _control, _Plane
from tests.unit.test_runner_host_settings import _JOB, _PAYLOAD, _serve
from tests.unit.test_runner_source_prefetch import Source, _run_turn

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.trajectory_events import EventReader
from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service import host_service
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult
from cloud_agent_host.service.turn_launch import CLAIM_KEY, child_turn_payload
from cloud_agent_host.session_lifecycle import MANAGER_STOPPING
from cloud_agent_host.turn import shared_live_attempt, turn_child, turn_stream
from cloud_agent_host.turn.startup_requests import HandBack
from cloud_agent_host.turn.startup_stages import StartupStages
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_start import StagesHad
from cloud_agent_shared.shared_protocol import SANDBOX_STOPPED
from cloud_agent_shared.trajectory.spans import fold
from cloud_agent_shared.trajectory.stages import CLAIM, STAGE, StageLog

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.normalized_event import NormalizedEvent

_FOLLOW_UP = [
    "validate",
    "reserve",
    "supervisor_acquire",
    "sandbox_running",
    "terminal_suspend",
    "native_workspace_resume",
    "uploads",
    "runtime_preflight",
    "agent_network",
    "terminal_resume",
    "resident_start",
    "prompt_admission",
    "prompt_dispatch",
]


@pytest.fixture(autouse=True)
def _no_leftover_profiling() -> Iterator[None]:
    forget_profiling()
    yield
    forget_profiling()


class _Told:
    """The control plane at the far end of a startup: its events, and the spans they are."""

    def __init__(self) -> None:
        self.events: list[NormalizedEvent] = []

    def append_quietly(self, event: NormalizedEvent) -> None:
        # What the wire would carry.
        json.dumps(event.payload)
        self.events.append(event)

    def spans(self) -> list[Any]:
        reader = EventReader("claude-code")
        for number, event in enumerate(self.events, start=1):
            assert event.event_type == STAGE
            reader.read(ReportedEvent(STAGE, event.payload, number, event.occurred_at))
        spans = fold(list(enumerate(reader.records, start=1)))
        assert all(span.kind in {"stage", "attempt"} for span in spans.values())
        return [span for span in spans.values() if span.kind == "stage"]

    def tree(self) -> dict[str, list[str]]:
        """The names of the stages by the one that they are inside, in order."""
        spans = self.spans()
        names = {span.no: span.name for span in spans}
        inside: dict[str, list[str]] = {}
        for span in spans:
            inside.setdefault(names.get(span.parent, ""), []).append(span.name)
        return inside

    def states(self) -> dict[str, str]:
        return {span.name: span.state for span in self.spans()}


def _startup(told: _Told, *, reads: bool = True, **options: Any) -> StartupStages:
    startup = StartupStages(**options)
    startup.send_with(told, replace(_JOB, reads_stages=reads))  # type: ignore[arg-type]
    return startup


def _manager_stages(*names: str, state: str | None = None) -> list[dict[str, Any]]:
    log = StageLog()
    for name in names:
        with log.stage(name):
            pass
    told = log.told()
    if state is not None:
        told[-1]["state"] = state
    return told


def _to_the_prompt(
    monkeypatch: pytest.MonkeyPatch, then: Callable[..., None] | None = None
) -> Callable[..., None]:
    """Let a turn hand its prompt over as it does, to a sandbox manager that answers."""
    stream = turn_stream._stream_shared_agent_turn

    def configure(control: Any, supervisor: Any, finish: Any) -> None:
        control.lease_lost = control.cancel_requested = False
        frames = [{"kind": "result", "status": "completed", "exit_code": 0}]
        supervisor.start_shared_turn = _Supervisor(frames).start_shared_turn
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)
        # Its thread would try again, and sleep, into the tests after this one.
        monkeypatch.setattr(shared_live_attempt, "enqueue_delivery", Mock())
        if then is not None:
            then(control, supervisor, finish)

    return configure


def _answering(supervisor: Any, call: str, stages: list[dict[str, Any]]) -> None:
    """Have the sandbox manager's answer to ``call`` tell ``stages``."""
    answer = getattr(supervisor, call).side_effect

    def with_stages(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {**answer(*args, **kwargs), "startup_stages": stages}

    getattr(supervisor, call).side_effect = with_stages


def _follow_up(monkeypatch: pytest.MonkeyPatch, **options: Any) -> tuple[Any, ...]:
    _configure_host(monkeypatch)
    return _run_shared_boundary_case(
        monkeypatch,
        **{
            "code": 0,
            "frame": None,
            "runtime_id": "claude-code",
            "container_action": "reuse",
            "resident_action": "reuse",
            "configure": _to_the_prompt(monkeypatch),
            **options,
        },
    )


# ── a startup that reaches its prompt ─────────────────────────────────


def test_a_turn_tells_the_stages_of_its_startup_and_those_of_the_sandbox_manager(
    monkeypatch,
) -> None:
    told = _Told()

    def manager(_control: Any, supervisor: Any, _finish: Any) -> None:
        _answering(supervisor, "acquire_shared", _manager_stages("group_network", "host_rules"))
        _answering(supervisor, "ensure_shared_resident", _manager_stages("cli_spawn"))

    result, *_ = _follow_up(
        monkeypatch, startup=_startup(told), configure=_to_the_prompt(monkeypatch, manager)
    )

    assert result == 0
    assert told.tree() == {
        "": ["startup"],
        "startup": _FOLLOW_UP,
        "supervisor_acquire": ["group_network", "host_rules"],
        "resident_start": ["cli_spawn"],
    }
    spans = told.spans()
    assert {span.state for span in spans} == {"done"}
    startup = spans[0]
    assert startup.facts == {
        "startup_path": "reuse_live",
        "container_action": "reuse",
        "resident_action": "reuse",
        "workspace_action": "reuse",
    }
    # Each stage begins as the one before it ends, and the last ends with the startup.
    stages = [span for span in spans if span.parent == startup.no]
    ends = [span.started_at + timedelta(milliseconds=span.duration_ms) for span in stages]
    then = [span.started_at for span in stages[1:]]
    then.append(startup.started_at + timedelta(milliseconds=startup.duration_ms))
    for end, following in zip(ends, then, strict=True):
        assert abs(end - following) < timedelta(milliseconds=1)


def test_the_owners_environment_is_a_stage_of_its_own(monkeypatch) -> None:
    told = _Told()
    monkeypatch.setattr(
        shared_live_attempt._SharedLiveAttempt, "_prepare_environment", lambda *_args: None
    )
    _follow_up(monkeypatch, startup=_startup(told), job_changes={"environment": object()})
    stages = told.tree()["startup"]
    at = stages.index("agent_network")
    assert stages[at : at + 3] == ["agent_network", "environment", "terminal_resume"]


def test_a_startup_is_over_before_the_agents_first_event(monkeypatch) -> None:
    told = _Told()
    order: list[str] = []
    told_quietly = told.append_quietly
    told.append_quietly = lambda event: (
        order.append(  # type: ignore[method-assign]
            f"stage:{event.payload.get('ended')}"
        )
        or told_quietly(event)
    )

    def watch(control: Any, _supervisor: Any, _finish: Any) -> None:
        control.append_event.side_effect = lambda event: order.append(
            str(event.payload.get("phase") or event.event_type)
        )

    _follow_up(monkeypatch, startup=_startup(told), configure=_to_the_prompt(monkeypatch, watch))

    assert order.index("stage:startup") + 1 == order.index("turn_started")
    assert not [entry for entry in order[order.index("turn_started") :] if "stage" in entry]


class _FakeTime:
    """A clock that only the work of a startup moves, never by whole milliseconds."""

    def __init__(self) -> None:
        self.began = datetime.now(UTC).timestamp()
        self.ns = 5_000_000_000
        self.step = 0

    def works(self) -> None:
        self.step += 1
        self.ns += 1_700_300 * self.step + 333_333

    def monotonic_ns(self) -> int:
        return self.ns

    def monotonic(self) -> float:
        return self.ns / 1_000_000_000

    def time(self) -> float:
        return self.began + self.monotonic()

    def sleep(self, _seconds: float) -> None: ...


def test_the_spans_of_a_startup_agree_with_its_measurement(monkeypatch, tmp_path) -> None:
    """Stage by stage, for as long as both exist."""
    clock = _FakeTime()
    monkeypatch.setattr(operation_profiling, "time", clock)
    _enable_profiling(monkeypatch, tmp_path / "startup.jsonl")
    measurement = _profiled_measurement()
    assert measurement is not None
    told = _Told()
    kept: list[Any] = []

    def manager(control: Any, supervisor: Any, _finish: Any) -> None:
        def timed(call: str, *names: str) -> None:
            answer = getattr(supervisor, call).side_effect

            def works(*args: Any, **kwargs: Any) -> dict[str, Any]:
                recorder = operation_profiling.StageRecorder()
                observer = operation_profiling.timed_by(StageLog(clock), recorder)
                clock.works()
                for name in names:
                    with operation_profiling.substage(observer, name):
                        clock.works()
                kept.append(recorder.stages)
                return {
                    **answer(*args, **kwargs),
                    "stages": recorder.stages,
                    "startup_stages": recorder.log.told(),
                }

            getattr(supervisor, call).side_effect = works

        timed("acquire_shared", "container_create", "group_network", "host_rules")
        timed("ensure_shared_resident", "cli_spawn")
        reserve = control.reserve_chat_sandbox.side_effect
        control.reserve_chat_sandbox.side_effect = lambda seed: clock.works() or reserve(seed)
        for call in ("suspend_terminals", "resume_terminals", "append_event"):
            getattr(control, call).side_effect = lambda *_args: clock.works()

        def bridge(*, observer: Any) -> None:
            with operation_profiling.substage(observer, "guest_network_sync"):
                clock.works()

        retained = shared_live_attempt.RetainedChatBackend(None, None)
        retained.require_network.side_effect = bridge

    _follow_up(
        monkeypatch,
        measurement=measurement,
        startup=_startup(told, measurement=measurement),
        configure=_to_the_prompt(monkeypatch, manager),
    )

    record = measurement.frozen_payload
    assert record is not None and record["collection_complete"] is True
    spans = told.spans()
    startup = spans[0]
    stages = [span for span in spans if span.parent == startup.no]
    assert [span.name for span in stages] == [stage["stage"] for stage in record["stages"]]
    below = 0
    for span, stage in zip(stages, record["stages"], strict=True):
        assert abs(span.duration_ms * 1000 - stage["duration_us"]) < 1000, span.name
        inside = [child for child in spans if child.parent == span.no]
        assert [child.name for child in inside] == [
            child["stage"] for child in stage.get("children", [])
        ]
        for child, measured in zip(inside, stage.get("children", []), strict=True):
            below += 1
            assert abs(child.duration_ms * 1000 - measured["duration_us"]) < 1000, child.name
    assert below == 5
    assert sum(span.duration_ms for span in stages) > 100, "the clock moved"
    # The measurement of this test starts with the runner; the whole is as long in both.
    assert abs(startup.duration_ms * 1000 - record["duration_us"]) < 1000
    assert startup.facts["startup_path"] == record["facts"]["startup_path"]


def test_a_new_chats_clone_runs_beside_the_other_stages(monkeypatch) -> None:
    told = _Told()
    source = Source(hold=True)

    def acquired() -> None:
        assert source.started.wait(5)

    def configure(manager: Mock, _supervisor: Mock) -> None:
        manager.files.reset_unsettled_state.side_effect = lambda *_a, **_k: source.release.set()

    turn = _run_turn(
        monkeypatch,
        source,
        before_acquire=acquired,
        configure=configure,
        startup=_startup(told),
        container_action="create",
    )

    assert turn.result == 0
    tree = told.tree()
    assert "clone" in tree["startup"]
    assert tree["checkout"] == ["source_wait", "source_import"]
    spans = {span.name: span for span in told.spans()}
    clone, acquire, checkout = spans["clone"], spans["supervisor_acquire"], spans["checkout"]
    assert clone.state == "done"
    assert clone.started_at < acquire.started_at + timedelta(milliseconds=acquire.duration_ms + 1)
    ended = clone.started_at + timedelta(milliseconds=clone.duration_ms)
    assert ended >= acquire.started_at + timedelta(milliseconds=acquire.duration_ms)
    assert checkout.state == "done"


@pytest.mark.parametrize("error", [None, RuntimeError("no disk")])
def test_a_startup_ends_its_clone_with_it(monkeypatch, error) -> None:
    """One that cannot finish, or does not: the clone's thread may outlast the attempt."""
    told = _Told()
    source = Source(error=error, hold=error is None)

    def refuse() -> None:
        assert source.started.wait(5)
        if error is None:
            raise SandboxManagerError(500, "docker refused")

    _run_turn(monkeypatch, source, before_acquire=refuse, startup=_startup(told))
    source.release.set()

    assert told.states()["clone"] == told.states()["startup"] == "failed"


# ── a startup that does not ───────────────────────────────────────────


def _failing(stages: list[dict[str, Any]], *, status: int = 500) -> Callable[..., None]:
    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.ready.return_value = True
        supervisor.acquire_shared.side_effect = SandboxManagerError(
            status, "docker refused", call_facts=StagesHad(startup_stages=stages)
        )

    return configure


def test_a_failed_call_leaves_its_stages_under_the_stage_that_failed(monkeypatch) -> None:
    told = _Told()
    stages = _manager_stages("group_network", "container_create", state="failed")
    result, control, *_ = _follow_up(
        monkeypatch, startup=_startup(told), configure=_failing(stages)
    )

    assert result == 2
    assert told.tree() == {
        "": ["startup"],
        "startup": ["validate", "reserve", "supervisor_acquire"],
        "supervisor_acquire": ["group_network", "container_create"],
    }
    assert told.states() == {
        "startup": "failed",
        "validate": "done",
        "reserve": "done",
        "supervisor_acquire": "failed",
        "group_network": "done",
        "container_create": "failed",
    }
    control.abandon_chat_sandbox.assert_called_once()


def test_a_call_without_an_answer_leaves_the_runners_stage_alone(monkeypatch) -> None:
    told = _Told()

    def silent(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.ready.return_value = True
        supervisor.acquire_shared.side_effect = httpx.ReadTimeout("no answer")

    _follow_up(monkeypatch, startup=_startup(told), configure=silent)

    assert "supervisor_acquire" not in told.tree()
    acquire = told.spans()[-1]
    assert (acquire.name, acquire.state) == ("supervisor_acquire", "failed")
    assert acquire.duration_ms is not None


def test_a_refused_probe_of_the_agents_process_tells_its_stages_too(monkeypatch) -> None:
    told = _Told()

    def refused_once(control: Any, supervisor: Any, _finish: Any) -> None:
        control.establish_shared_residency.return_value = {"generation": 12, "credential": "grant"}
        opened = supervisor.ensure_shared_resident.side_effect

        def ensure(*args: Any, **kwargs: Any) -> dict[str, Any]:
            if kwargs.get("borrow_only"):
                raise SandboxManagerError(
                    409,
                    "differs",
                    call_facts=StagesHad(startup_stages=_manager_stages("network_ensure")),
                )
            return {**opened(*args, **kwargs), "startup_stages": _manager_stages("cli_spawn")}

        supervisor.ensure_shared_resident.side_effect = ensure
        monkeypatch.setattr(shared_live_attempt, "require_residency_connection", lambda *_: None)

    _follow_up(
        monkeypatch, startup=_startup(told), configure=_to_the_prompt(monkeypatch, refused_once)
    )

    assert told.tree()["resident_start"] == ["network_ensure", "cli_spawn"]


@pytest.mark.parametrize(("stopped", "state"), [(False, "failed"), (True, "stopped")])
def test_a_startup_ends_before_the_attempt_does(monkeypatch, stopped, state) -> None:
    """What ends the attempt first delivers every event that was told."""
    told = _Told()
    at_the_end: list[str] = []
    heart = lease_heart()

    def configure(control: Any, supervisor: Any, finish: Any) -> None:
        def away(*_args: Any, **_kwargs: Any) -> None:
            heart.cancel_requested = stopped
            raise SandboxManagerError(503, MANAGER_STOPPING)

        supervisor.acquire_shared.side_effect = away
        ends = lambda *_args, **_kwargs: at_the_end.append(told.states()["startup"])  # noqa: E731
        control.release_turn.side_effect = ends
        finish.side_effect = ends

    _follow_up(monkeypatch, startup=_startup(told), configure=configure, heart=heart)

    assert at_the_end == [state]
    assert told.states()["supervisor_acquire"] == state


def test_a_stage_is_no_longer_for_what_its_end_asks_of_the_control_plane(monkeypatch) -> None:
    """That can take long: a turn often goes back because a server does not answer."""
    told = _Told()
    before_it_asked: list[str] = []

    def configure(control: Any, _supervisor: Any, _finish: Any) -> None:
        control.resume_terminals.side_effect = lambda: before_it_asked.append(
            told.states()["runtime_preflight"]
        )

    monkeypatch.setattr(
        shared_live_attempt._SharedLiveAttempt,
        "_preflight_runtime",
        lambda attempt: attempt.begin_stage("runtime_preflight") or _goes_back(),
    )
    _follow_up(monkeypatch, startup=_startup(told), configure=configure)

    assert before_it_asked == ["failed"]


def _goes_back() -> None:
    raise HandBack(SANDBOX_STOPPED, "The sandbox stopped.")


def test_a_startup_without_a_sandbox_group_ends_before_its_attempt(monkeypatch) -> None:
    told = _Told()
    at_the_end: list[str] = []

    def configure(control: Any, _supervisor: Any, finish: Any) -> None:
        control.reserve_chat_sandbox.side_effect = RuntimeError("no such group")
        finish.side_effect = lambda *_args: at_the_end.append(told.states()["startup"])

    result, *_ = _follow_up(monkeypatch, startup=_startup(told), configure=configure)

    assert result == 2
    assert at_the_end == ["failed"]
    assert told.states()["reserve"] == "failed"


def test_a_turn_that_lost_its_lease_leaves_its_stage_open(monkeypatch) -> None:
    """The control plane then reads it as lost, once the attempt has ended."""
    told = _Told()

    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.acquire_shared.side_effect = LeaseLost("another host has the turn")

    result, *_ = _follow_up(monkeypatch, startup=_startup(told), configure=configure)

    assert result == 3
    assert told.states()["startup"] == told.states()["supervisor_acquire"] == "open"


def test_a_failure_to_record_changes_nothing_for_the_turn(monkeypatch) -> None:
    class _Broken:
        def append_quietly(self, _event: NormalizedEvent) -> None:
            raise RuntimeError("can't start new thread")

    result, control, *_ = _follow_up(
        monkeypatch,
        startup=_startup(_Broken()),  # type: ignore[arg-type]
    )

    assert result == 0
    control.settle_chat_sandbox.assert_called_once()


# ── the control plane and the host of two releases ────────────────────


def test_a_control_plane_that_does_not_read_stages_is_sent_none(monkeypatch, tmp_path) -> None:
    """The turn is measured as before."""
    _enable_profiling(monkeypatch, tmp_path / "startup.jsonl")
    measurement = _profiled_measurement()
    told = _Told()
    result, *_ = _follow_up(
        monkeypatch,
        measurement=measurement,
        startup=_startup(told, reads=False, measurement=measurement),
    )

    assert result == 0
    assert told.events == []
    assert measurement is not None and measurement.frozen_payload is not None
    assert [stage["stage"] for stage in measurement.frozen_payload["stages"]] == _FOLLOW_UP


@pytest.mark.parametrize(
    ("said", "reads"), [({}, False), ({"reads_stages": True}, True), ({"reads_stages": 1}, False)]
)
def test_a_claim_of_an_earlier_release_reads_no_stages(said, reads) -> None:
    assert ClaimedJob.from_response({**_PAYLOAD, **said}).reads_stages is reads


# ── before the attempt ────────────────────────────────────────────────


def _claimed(ago_s: float, took_ms: int) -> dict[str, Any]:
    began = datetime.now(UTC) - timedelta(seconds=ago_s)
    return {
        "name": CLAIM,
        "started_at": began.isoformat(timespec="milliseconds"),
        "duration_ms": took_ms,
    }


def test_a_startup_begins_with_the_claim_that_the_host_service_made(monkeypatch) -> None:
    claimed = _claimed(3, 250)
    kwargs = _serve(monkeypatch, {**_PAYLOAD, "reads_stages": True, CLAIM_KEY: claimed})
    told = _Told()
    kwargs["startup"].send_with(told, replace(_JOB, reads_stages=True))
    kwargs["startup"].mark("validate")

    assert told.tree() == {
        "": ["startup"],
        "startup": ["claim", "preflight", "handover", "validate"],
    }
    startup, claim, *_ = told.spans()
    assert startup.started_at == claim.started_at == datetime.fromisoformat(claimed["started_at"])
    assert (claim.duration_ms, claim.state) == (250, "done")


@pytest.mark.parametrize("claimed", [None, "soon", {"started_at": 7}, {"started_at": "soon"}])
def test_a_startup_without_the_claims_time_begins_with_its_process(claimed) -> None:
    told = _Told()
    before = datetime.now(UTC) - timedelta(milliseconds=1)
    _startup(told, claimed=claimed).mark("preflight")
    assert told.tree() == {"": ["startup"], "startup": ["preflight"]}
    assert told.spans()[0].started_at >= before.replace(
        microsecond=before.microsecond // 1000 * 1000
    )


def test_the_host_service_hands_the_claims_time_over() -> None:
    handed: list[dict[str, Any]] = []

    class _Turns:
        def launch(self, payload: dict[str, Any]) -> LaunchResult:
            handed.append(child_turn_payload(payload))
            return LaunchResult(LAUNCH_STARTED, None)

    claimed = _claimed(1, 20)
    host_service._hand_over_turn(
        # No claim says it for itself.
        {**_PAYLOAD, CLAIM_KEY: "of the control plane"},
        turns=_Turns(),
        base_url="http://control",
        worker_id="runner-a-1",
        host_settings={},
        measurement=None,
        client=None,
        claimed=claimed,
    )
    assert handed[0][CLAIM_KEY] == claimed


@pytest.mark.parametrize("fails_at", ["runtime", "dispatch"])
def test_a_turn_that_fails_before_its_attempt_ends_its_startup(monkeypatch, fails_at) -> None:
    told = _Told()
    ended_as: list[str] = []
    control = Mock(append_quietly=told.append_quietly, cancel_requested=False, lease_lost=False)
    control.finish.side_effect = lambda *_args, **_kwargs: ended_as.append(told.states()["startup"])
    monkeypatch.setattr(turn_child, "ControlPlane", lambda *_args, **_kwargs: control)
    monkeypatch.setattr(
        turn_child,
        "Heartbeater",
        lambda *_args, **_kwargs: lease_heart(start=lambda: None, stop=lambda: None),
    )
    if fails_at == "dispatch":
        monkeypatch.setattr(
            turn_child, "_run_shared_live_attempt", Mock(side_effect=RuntimeError("broken"))
        )

    turn_child.run_turn(
        replace(_JOB, reads_stages=True, runtime="none" if fails_at == "runtime" else _JOB.runtime),
        base_url="http://control",
        worker_id="runner-a",
        backend=ProcessBackend(acknowledged_unsafe=True),
        host="host-a",
    )

    assert ended_as == ["failed"]


# ── what it costs ─────────────────────────────────────────────────────


def test_the_stages_of_a_startup_add_no_upload_before_its_prompt(monkeypatch) -> None:
    """Over the real client: every upload on the wire also carries an event that is sent anyway."""
    uploads: dict[bool, list[list[str]]] = {}
    for reads in (False, True):
        plane = _Plane()
        control = _control(plane)
        startup = StartupStages(claimed=_claimed(1, 20))
        startup.send_with(control, replace(_JOB, reads_stages=reads))

        def wire(stand_in: Any, _supervisor: Any, _finish: Any, control: Any = control) -> None:
            stand_in.append_event.side_effect = control.append_event
            for write in ("suspend_terminals", "resume_terminals"):
                getattr(stand_in, write).side_effect = lambda *_args, to=control: to.flush()

        try:
            result, *_ = _follow_up(
                monkeypatch, startup=startup, configure=_to_the_prompt(monkeypatch, wire)
            )
            assert result == 0
            control.flush()
        finally:
            control.close()
        uploads[reads] = [
            [event["event_type"] for event in body["events"]]
            for endpoint, body in plane.requests
            if endpoint == "events:batch"
        ]

    assert any(STAGE in upload for upload in uploads[True])
    without = [[kind for kind in upload if kind != STAGE] for upload in uploads[True]]
    assert [kind for upload in without for kind in upload] == [
        kind for upload in uploads[False] for kind in upload
    ]
    assert all(without), "no upload held stages alone"


def test_the_stages_of_two_threads_keep_their_order() -> None:
    """The clone tells of itself while the runner goes on."""
    told = _Told()
    startup = _startup(told)
    began = threading.Barrier(2)

    def clone() -> None:
        began.wait()
        with startup.clone():
            pass

    thread = threading.Thread(target=clone)
    thread.start()
    began.wait()
    for _ in range(50):
        startup.mark("reserve")
    thread.join()
    startup.end()

    spans = told.spans()
    assert {span.state for span in spans} == {"done"}
    assert len(spans) == 52
