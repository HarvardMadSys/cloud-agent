"""A momentary conflict on a turn's first sandbox request is asked again, not queued.

A new chat's first message on staging met a 409 a second or two into its
sandbox request, and the turn went back to the queue: thirty seconds of retry
delay, a stop of the container it had just created, and a fresh start, before
"hello" was answered. The sandbox manager now names its conflicts, and the
runner asks again, briefly, for the ones that are over in a moment: an
operation in progress, and a group that moved on during the request. A
conflict that lasts still goes back to the queue at once.

A repeat carries what is left of the runner's budget, counted from the first
conflict, and every conflict wait inside it ends there. A refusal says what it
had done to the container, so a cold start that was asked again is still
recorded as one.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from tests.support.owners import residency_connection
from tests.support.process_state import flush_profiling_sink, forget_profiling
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_agent_runner import (
    _JOB,
    _configure_host,
    _enable_profiling,
    _profiled_measurement,
    _run_shared_boundary_case,
)
from tests.unit.test_agent_sandbox_manager import _identity
from tests.unit.test_runner_host_settings import _run_new_chat
from tests.unit.test_shared_session_supervisor import (
    SharedChatSessionSupervisor,
    _members,
    _spec,
)

from cloud_agent_host import session_lifecycle
from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.manager_api import calls, shared_sessions
from cloud_agent_host.manager_api.context import shared_manifest, shared_spec, supervisor_error
from cloud_agent_host.manager_api.models import SharedSandboxAcquireRequest
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import (
    CONFLICT_HEADER,
    CONTAINER_ACTION_HEADER,
    SessionBusy,
    SessionChanged,
    SessionInTransition,
    SessionLeaseLost,
    StaleStartFence,
)
from cloud_agent_host.supervisor import group_registration, shared_session_state
from cloud_agent_host.supervisor.group_lifecycle import GroupLifecycle, Operation
from cloud_agent_host.turn import acquire_retry, shared_live_attempt
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.profiling.schema import ENV_PROFILING_SINK


@pytest.fixture(autouse=True)
def _reset_profiling_cache():
    """Keep the profiler's process-wide cache from leaking into later tests."""
    forget_profiling()
    yield
    forget_profiling()


# ── the sandbox manager names its conflicts ────────────────────────────────


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (SessionInTransition("shared sandbox lifecycle check is in progress"), "transition"),
        (SessionBusy("chat 'athr_a' already has an active turn"), "busy"),
        (SessionChanged("shared sandbox lifecycle changed during activation"), "changed"),
        (SessionLeaseLost("member activation generation is stale"), "lease_lost"),
        (StaleStartFence("start fence is sealed"), "lease_lost"),
    ],
)
def test_every_409_says_which_conflict_it_is(error, kind):
    refusal = supervisor_error(error)

    assert isinstance(refusal, HTTPException)
    assert refusal.status_code == 409
    assert refusal.detail == str(error)
    assert refusal.headers == {CONFLICT_HEADER: kind}


def _group_in(**life) -> SimpleNamespace:
    """A running, idle group whose lifecycle state is ``life``, as the admission table reads it."""
    return SimpleNamespace(
        life=SimpleNamespace(
            **{
                "check": None,
                "exclusive": None,
                "start": None,
                "stop": None,
                "container_lost": False,
                "initial_preservation": False,
                "final_archive_pending": False,
                "final_archive_blocked": False,
                "orphan": None,
                "start_completion_pending": False,
                "archive_request_id": None,
                **life,
            }
        ),
        inspection=SimpleNamespace(running=True),
        operation_tokens=set(),
        terminal_tokens=set(),
        members={},
    )


_HELD = object()


@pytest.mark.parametrize(
    ("operation", "life", "refusal"),
    [
        # What an acquire meets while an operation is in progress: over by itself.
        (Operation.MANIFEST, {"check": _HELD}, SessionInTransition),
        (Operation.START, {"check": _HELD}, SessionInTransition),
        (Operation.START, {"stop": _HELD}, SessionInTransition),
        (Operation.MUTATION, {"check": _HELD}, SessionInTransition),
        (Operation.MUTATION, {"exclusive": _HELD}, SessionInTransition),
        (Operation.MUTATION, {"start": _HELD}, SessionInTransition),
        (Operation.MUTATION, {"stop": _HELD}, SessionInTransition),
        # And what lasts until someone acts.
        (Operation.MANIFEST, {"archive_request_id": "arch_1"}, SessionBusy),
        (Operation.RUN, {"final_archive_pending": True}, SessionBusy),
        (Operation.RUN, {"orphan": _HELD}, SessionBusy),
        (Operation.START, {"final_archive_pending": True}, SessionBusy),
        (Operation.START, {"final_archive_blocked": True}, SessionBusy),
        (Operation.START, {"orphan": _HELD}, SessionBusy),
        (Operation.MUTATION, {"final_archive_blocked": True}, SessionBusy),
        (Operation.MUTATION, {"start_completion_pending": True}, SessionBusy),
    ],
)
def test_only_an_operation_in_progress_refuses_as_a_transition(operation, life, refusal):
    refused = GroupLifecycle(_group_in(**life)).refusal(operation)

    assert type(refused) is refusal


def test_a_transition_is_still_a_busy_session_to_every_older_caller():
    """Callers that catch a busy session keep catching this one."""
    assert issubclass(SessionInTransition, SessionBusy)


def test_another_owners_turn_is_a_conflict_that_lasts():
    supervisor = SharedChatSessionSupervisor(StandInManager())
    supervisor.register_manifest(_spec(), _members())
    supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:other",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )

    with pytest.raises(SessionBusy, match="already has an active turn") as refused:
        _acquire(supervisor)

    assert session_lifecycle.conflict_kind(refused.value) == "busy"


@pytest.mark.asyncio
async def test_the_acquire_route_answers_the_conflict_and_names_it_in_its_own_log(
    monkeypatch, caplog
):
    supervisor = SharedSupervisor()
    monkeypatch.setattr(shared_sessions, "time", SimpleNamespace(monotonic=lambda: 100.0))

    asked: list[dict] = []

    def refuse(*_args, **kwargs):
        asked.append(kwargs)
        refusal = SessionBusy("chat 'athr_source' already has an active turn")
        refusal.container_action = "create"
        raise refusal

    supervisor.acquire = refuse
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.sandbox_manager")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=manager_app(supervisor)),
        base_url="http://sandbox_manager",
    ) as client:
        answer = await client.post(
            "/shared-sandboxes/athr_source/acquire",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json={
                **_identity(),
                "owner": "attempt:1",
                "activation_generation": 4,
                "conflict_wait_s": 2.5,
            },
        )

    assert answer.status_code == 409
    assert answer.headers[CONFLICT_HEADER] == "busy"
    assert answer.headers[CONTAINER_ACTION_HEADER] == "create"
    assert answer.json() == {"detail": "chat 'athr_source' already has an active turn"}
    # The wait ends 2.5 s after the request arrived, on the supervisor's clock.
    assert asked[0]["wait_until"] == 102.5
    logged = [r.getMessage() for r in caplog.records if "shared_acquire_conflict" in r.msg]
    assert logged == [
        "shared_acquire_conflict thread_id=athr_source owner=attempt:1 conflict=busy "
        "container_action=create conflict_wait_s=2.50 "
        "detail=chat 'athr_source' already has an active turn"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [-1, "Infinity"])
async def test_the_acquire_route_refuses_a_wait_it_cannot_honour(wait):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=manager_app(SharedSupervisor())),
        base_url="http://sandbox_manager",
    ) as client:
        answer = await client.post(
            "/shared-sandboxes/athr_source/acquire",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json={
                **_identity(),
                "owner": "attempt:1",
                "activation_generation": 4,
                "conflict_wait_s": wait,
            },
        )

    assert answer.status_code == 422


def test_a_refused_acquire_also_says_what_it_did_to_the_container():
    refusal = SessionChanged("shared sandbox lifecycle changed during activation")
    refusal.container_action = "create"

    assert supervisor_error(refusal).headers == {
        CONFLICT_HEADER: "changed",
        CONTAINER_ACTION_HEADER: "create",
    }


def test_a_changed_lifecycle_is_still_a_lost_lease_to_every_older_caller():
    """Callers that catch a lost lease keep catching this one."""
    assert issubclass(SessionChanged, SessionLeaseLost)


def _refusing_client(status: int, headers: dict[str, str]) -> SandboxManagerClient:
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers=headers, json={"detail": "refused"})

    client = SandboxManagerClient("http://sandbox_manager", "secret")
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(refuse))
    return client


@pytest.mark.parametrize(
    ("status", "headers", "conflict"),
    [
        (409, {CONFLICT_HEADER: "transition"}, "transition"),
        (409, {CONFLICT_HEADER: "busy"}, "busy"),
        (409, {CONFLICT_HEADER: "changed"}, "changed"),
        (409, {CONFLICT_HEADER: "lease_lost"}, "lease_lost"),
        # A 409 naming nothing, or a value this runner does not know, names
        # no conflict.
        (409, {}, None),
        (409, {CONFLICT_HEADER: "maybe-later"}, None),
        (503, {CONFLICT_HEADER: "busy"}, None),
    ],
)
def test_the_runner_reads_the_conflict_only_from_a_409(status, headers, conflict):
    client = _refusing_client(status, headers)
    try:
        with pytest.raises(SandboxManagerError) as caught:
            client.list()
    finally:
        client.close()

    assert caught.value.status_code == status
    assert caught.value.conflict == conflict
    assert str(caught.value) == "refused"


@pytest.mark.parametrize(
    ("status", "headers", "action"),
    [
        (409, {CONTAINER_ACTION_HEADER: "create"}, "create"),
        (409, {CONTAINER_ACTION_HEADER: "none"}, "none"),
        (409, {}, None),
        (409, {CONTAINER_ACTION_HEADER: "created"}, None),
        (503, {CONTAINER_ACTION_HEADER: "create"}, None),
    ],
)
def test_the_runner_reads_what_a_refused_acquire_did_only_from_a_409(status, headers, action):
    client = _refusing_client(status, headers)
    try:
        with pytest.raises(SandboxManagerError) as caught:
            client.list()
    finally:
        client.close()

    assert caught.value.container_action == action


def test_only_a_repeat_tells_the_sandbox_manager_how_long_it_may_wait():
    sent: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"token": "lease"})

    client = SandboxManagerClient("http://sandbox_manager", "secret")
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(answer))
    try:
        for wait in (None, 2.5):
            client.acquire_shared(
                _spec(),
                thread_id="athr_source",
                activation_generation=1,
                owner="attempt:1",
                has_settled_context=True,
                members=_identity()["members"],
                conflict_wait_s=wait,
            )
    finally:
        client.close()

    assert "conflict_wait_s" not in sent[0]
    assert sent[1]["conflict_wait_s"] == 2.5


# ── the activation race is a changed lifecycle, not a lost lease ────────────


def _acquire(supervisor: SharedChatSessionSupervisor):
    return supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )


def test_a_group_that_moved_on_during_activation_can_be_asked_again(monkeypatch):
    """A lifecycle check that begins or ends while Docker answers changes nothing of the turn's."""
    manager = StandInManager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.members["athr_source"]
    inspect = manager.inspect

    def moved_on(container_name):
        with supervisor.state.lock:
            group.life.generation += 1
        return inspect(container_name)

    monkeypatch.setattr(manager, "inspect", moved_on)
    with pytest.raises(SessionChanged, match="lifecycle changed during activation"):
        _acquire(supervisor)

    monkeypatch.setattr(manager, "inspect", inspect)
    assert _acquire(supervisor).token


def test_a_member_replaced_during_activation_is_still_a_lost_lease(monkeypatch):
    manager = StandInManager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.members["athr_source"]
    inspect = manager.inspect

    def replaced(container_name):
        with supervisor.state.lock:
            group.members["athr_source"] = dataclasses.replace(group.members["athr_source"])
        return inspect(container_name)

    monkeypatch.setattr(manager, "inspect", replaced)
    with pytest.raises(SessionLeaseLost, match="lifecycle changed during activation") as caught:
        _acquire(supervisor)
    assert not isinstance(caught.value, SessionChanged)


def test_a_container_lost_during_activation_is_lost_not_changed(monkeypatch):
    """Losing the container moves the group on too; asked again, it would only be lost."""
    manager = StandInManager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    state = supervisor.state
    group = state.members["athr_source"]
    start_and_prove = supervisor._lifecycle.start_and_prove

    def started_then_lost(*args, **kwargs):
        inspection = start_and_prove(*args, **kwargs)
        with state.lock:
            state.mark_container_lost_locked(group)
        return inspection

    monkeypatch.setattr(supervisor._lifecycle, "start_and_prove", started_then_lost)
    with pytest.raises(RetainedChatLost, match="container identity was lost"):
        _acquire(supervisor)


def test_a_member_a_newer_activation_took_during_activation_is_a_stale_lease(monkeypatch):
    """Whatever moved the member on moved the group too; asked again, the lease stays stale."""
    manager = StandInManager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.members["athr_source"]
    inspect = manager.inspect

    def superseded(container_name):
        with supervisor.state.lock:
            group.members["athr_source"].activation_generation = 7
            group.life.generation += 1
        return inspect(container_name)

    monkeypatch.setattr(manager, "inspect", superseded)
    with pytest.raises(SessionLeaseLost, match="activation generation is stale") as caught:
        _acquire(supervisor)
    assert not isinstance(caught.value, SessionChanged)


# ── one deadline for every conflict wait of a repeat ───────────────────────


class _Clock:
    """One clock for the runner and the sandbox manager, moved only by their waits.

    Every other ``time`` function is the real one.
    """

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def __getattr__(self, name: str):
        return getattr(time, name)


def _clocked(monkeypatch, supervisor: SharedChatSessionSupervisor, *, on_wait=None) -> _Clock:
    """Run the runner's pauses and the sandbox manager's waits on one :class:`_Clock`.

    A wait on the sandbox manager's condition returns at once, its timeout
    added to the clock, after ``on_wait`` (called with the lock held) has had
    its chance to change the group, as another thread would have.
    """
    clock = _Clock()
    for module in (
        shared_live_attempt,
        acquire_retry,
        shared_sessions,
        session_lifecycle,
        group_registration,
        shared_session_state,
    ):
        monkeypatch.setattr(module, "time", clock)

    def wait(timeout=None):
        clock.now += timeout or 0.0
        if on_wait is not None:
            on_wait(clock.now)
        return False

    monkeypatch.setattr(supervisor.state.condition, "wait", wait)
    return clock


@pytest.mark.parametrize(
    ("wait_until", "refused_at"),
    [
        # A first request: each wait has its own thirty seconds, as before.
        (None, 1.5 + 30.0),
        # A repeat's deadline ends both waits it meets.
        (2.0, 2.0),
    ],
)
def test_a_repeats_conflict_waits_share_one_deadline(monkeypatch, wait_until, refused_at):
    """A lifecycle check holds registration, then a start holds the activation."""
    manager = StandInManager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    state = supervisor.state
    group = state.members["athr_source"]
    with state.lock:
        check = state.begin_lifecycle_check_locked(group)

    def check_ends_then_a_start_begins(now):
        if now >= 1.5 and group.life.check is check:
            state.end_lifecycle_check_locked(check)
            group.life.begin_start_locked()

    clock = _clocked(monkeypatch, supervisor, on_wait=check_ends_then_a_start_begins)

    with pytest.raises(SessionBusy, match="start is in progress") as refused:
        supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:1",
            activation_generation=1,
            has_settled_context=True,
            manifest=_members(),
            **({} if wait_until is None else {"wait_until": wait_until}),
        )

    assert clock.now == pytest.approx(refused_at)
    # A transition waited out is a conflict that lasts: it is not asked again.
    assert session_lifecycle.conflict_kind(refused.value) == "busy"
    # It got as far as the activation wait, and did nothing to the container.
    assert refused.value.container_action == "none"
    assert group.members["athr_source"].lease_token is None
    assert manager.starts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wait", "refused_at"),
    [
        # Its deadline passed while it was queued: refused as a worker takes it.
        (2.5, 3.0),
        # And no more than the thirty seconds a single wait ever had.
        (45.0, 30.0),
    ],
)
async def test_a_repeats_wait_is_counted_from_its_arrival(monkeypatch, wait, refused_at):
    """Every worker thread was busy for three seconds when the repeat arrived."""
    body = {**_identity(), "owner": "attempt:1", "activation_generation": 4}
    request = SharedSandboxAcquireRequest(**body)
    spec = shared_spec(request)
    manager = StandInManager()
    manager.items[spec.container_name] = manager._inspection(spec)
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(
        spec, shared_manifest(request.members), expected_container_id="container-shared"
    )
    state = supervisor.state
    with state.lock:
        state.begin_lifecycle_check_locked(state.groups[spec.sandbox_id])
    clock = _clocked(monkeypatch, supervisor)
    run_on = calls._EndpointLifecycleCalls.run_on

    async def queued(self, *args, **kwargs):
        clock.now += 3.0
        return await run_on(self, *args, **kwargs)

    monkeypatch.setattr(calls._EndpointLifecycleCalls, "run_on", queued)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=manager_app(supervisor)),
        base_url="http://sandbox_manager",
    ) as client:
        answer = await client.post(
            "/shared-sandboxes/athr_source/acquire",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json={**body, "conflict_wait_s": wait},
        )

    assert answer.status_code == 409
    assert answer.headers[CONFLICT_HEADER] == "busy"
    assert answer.json() == {"detail": "shared sandbox lifecycle check is in progress"}
    assert clock.now == pytest.approx(refused_at)


# ── the runner asks again for a momentary conflict ─────────────────────────


def _fake_clock(monkeypatch, *, on_sleep=None) -> SimpleNamespace:
    """The runner's pauses advance a clock of their own instead of real time."""
    clock = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(seconds):
        clock.sleeps.append(seconds)
        clock.now += seconds
        if on_sleep is not None:
            on_sleep()

    fake = SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep)
    monkeypatch.setattr(shared_live_attempt, "time", fake)
    monkeypatch.setattr(acquire_retry, "time", fake)
    return clock


def _refuse_first(*errors: SandboxManagerError, calls: list[dict] | None = None):
    """Make the harness's sandbox manager refuse ``errors`` in turn, then answer as before."""

    def configure(_control, supervisor, _finish):
        answer = supervisor.acquire_shared.side_effect
        refusals = iter(errors)

        def acquire(*args, **kwargs):
            if calls is not None:
                calls.append(kwargs)
            error = next(refusals, None)
            if error is not None:
                raise error
            return answer(*args, **kwargs)

        supervisor.acquire_shared.side_effect = acquire

    return configure


def _refused(conflict: str | None, detail: str) -> SandboxManagerError:
    return SandboxManagerError(409, detail, conflict=conflict)


def _in_transition() -> SandboxManagerError:
    """A lifecycle check holds the group for a moment."""
    return _refused("transition", "shared sandbox lifecycle check is in progress")


def _changed() -> SandboxManagerError:
    return _refused("changed", "shared sandbox lifecycle changed during activation")


def _busy(conflict: str | None = "busy") -> SandboxManagerError:
    """Another owner's turn holds the member until it ends."""
    return _refused(conflict, "chat 'athr_a' already has an active turn")


def _conflict_records(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "supervisor_acquire_conflict" in r.msg]


def test_a_turn_that_meets_a_momentary_conflict_runs_without_going_back_to_the_queue(
    monkeypatch, caplog
):
    clock = _fake_clock(monkeypatch)
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(_in_transition(), _changed()),
    )

    assert result == 0
    assert supervisor.acquire_shared.call_count == 3
    assert clock.sleeps[:2] == [0.1] * 2  # polled, for a Stop, in short steps
    assert sum(clock.sleeps) == pytest.approx(0.5 + 1.0)
    control.release_turn.assert_not_called()
    control.abandon_chat_sandbox.assert_not_called()
    control.admit_chat_turn.assert_called_once()
    assert finish.call_args.args[0] == "succeeded"
    logged = _conflict_records(caplog)
    assert len(logged) == 2
    assert "conflict=transition retrying=True stopped=False elapsed_s=0.00" in logged[0]
    assert "conflict=changed retrying=True stopped=False elapsed_s=0.50" in logged[1]
    # The runner's failure records leave the sandbox manager's words out.
    assert not any("active turn" in line or "lifecycle" in line for line in logged)


@pytest.mark.parametrize("conflict", ["busy", "lease_lost", None])
def test_a_lasting_conflict_a_stale_lease_or_an_unnamed_one_goes_back_at_once(
    monkeypatch, caplog, conflict
):
    """Another owner's turn, a newer activation, or a 409 that named nothing."""
    clock = _fake_clock(monkeypatch)
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=_refuse_first(_busy(conflict))
    )

    assert result == 0
    supervisor.acquire_shared.assert_called_once()
    assert clock.sleeps == []
    control.release_turn.assert_called_once_with("sandbox_busy")
    control.admit_chat_turn.assert_not_called()
    finish.assert_not_called()
    logged = _conflict_records(caplog)
    assert len(logged) == 1
    assert logged[0].endswith(
        f"conflict={conflict or 'unknown'} retrying=False stopped=False elapsed_s=0.00"
    )


def test_a_conflict_that_outlasts_the_budget_goes_back_to_the_queue(monkeypatch):
    clock = _fake_clock(monkeypatch)
    calls: list[dict] = []

    result, control, supervisor, _finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(*[_in_transition()] * 20, calls=calls),
    )

    assert result == 0
    # 0.5 + 1 + 2 + 4 seconds of pauses; the next, 8, would pass the budget.
    assert supervisor.acquire_shared.call_count == 5
    assert sum(clock.sleeps) == pytest.approx(7.5)
    assert sum(clock.sleeps) <= acquire_retry.ACQUIRE_RETRY_BUDGET_S
    # The first request waits as it always did; each repeat only what is left.
    assert [call["conflict_wait_s"] for call in calls] == [None, 9.5, 8.5, 6.5, 2.5]
    control.release_turn.assert_called_once_with("sandbox_busy")
    control.admit_chat_turn.assert_not_called()


def test_a_slow_first_request_still_has_the_whole_budget_to_ask_again(monkeypatch):
    """A cold start's own work, before its conflict, is not what a repeat waits for."""
    clock = _fake_clock(monkeypatch)
    calls: list[dict] = []
    refuse = _refuse_first(_changed(), calls=calls)

    def configure(control, supervisor, finish):
        refuse(control, supervisor, finish)
        acquire = supervisor.acquire_shared.side_effect

        def slow_first(*args, **kwargs):
            if not calls:
                # The image loaded, and the guest was created, booted and proved.
                clock.now += 9.6
            return acquire(*args, **kwargs)

        supervisor.acquire_shared.side_effect = slow_first

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert result == 0
    assert supervisor.acquire_shared.call_count == 2
    # The repeat is given the budget less the pause, counted from the conflict.
    assert calls[1]["conflict_wait_s"] == pytest.approx(9.5)
    control.release_turn.assert_not_called()
    assert finish.call_args.args[0] == "succeeded"


def test_a_conflict_after_the_sandbox_managers_own_long_wait_is_not_asked_again(monkeypatch):
    """A snapshot capture can outlast the manager's 30-second wait, which names it lasting."""
    clock = _fake_clock(monkeypatch)

    def configure(control, supervisor, finish):
        def waited_then_refused(*_args, **_kwargs):
            clock.now += 30.0
            raise _refused("busy", "shared workspace snapshot is in progress")

        supervisor.acquire_shared.side_effect = waited_then_refused

    result, control, supervisor, _finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert result == 0
    supervisor.acquire_shared.assert_called_once()
    assert clock.sleeps == []
    control.release_turn.assert_called_once_with("sandbox_busy")


@pytest.mark.parametrize(
    "failed",
    [
        SandboxManagerError(503, "sandbox manager is shutting down"),
        # A transport error, as the client names it.
        SandboxManagerError(503, "shared Session Supervisor is unavailable"),
    ],
)
def test_a_repeat_that_fails_with_a_503_goes_back_to_the_queue(monkeypatch, caplog, failed):
    """Nothing ran: the conflict alone would have sent the turn back, so it still does."""
    _fake_clock(monkeypatch)
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(_in_transition(), failed),
    )

    assert result == 0
    assert supervisor.acquire_shared.call_count == 2
    control.release_turn.assert_called_once_with("sandbox_busy")
    control.admit_chat_turn.assert_not_called()
    finish.assert_not_called()
    logged = [r.getMessage() for r in caplog.records if "supervisor_acquire_repeat_failed" in r.msg]
    assert logged == [
        f"supervisor_acquire_repeat_failed job_id={_JOB.job_id} status_code=503 elapsed_s=0.50"
    ]


def test_a_first_request_that_fails_with_a_503_still_fails_the_turn(monkeypatch):
    """With no conflict before it, there is nothing to hand the turn back for."""
    _fake_clock(monkeypatch)

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(SandboxManagerError(503, "sandbox manager is shutting down")),
    )

    assert result == 2
    supervisor.acquire_shared.assert_called_once()
    control.release_turn.assert_not_called()
    assert finish.call_args.args[0] == "failed"


def test_a_stop_during_the_pause_cancels_the_turn(monkeypatch, caplog):
    """Asked again or not, the turn would only be stopped: it ends cancelled, not busy."""
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False)
    clock = _fake_clock(monkeypatch, on_sleep=lambda: setattr(heart, "cancel_requested", True))
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(_in_transition(), _in_transition()),
        heart=heart,
    )

    assert result == 0
    supervisor.acquire_shared.assert_called_once()
    assert clock.sleeps == [0.1]
    control.release_turn.assert_not_called()
    control.admit_chat_turn.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    # Logged once the pause was over, so it says no repeat was sent.
    [logged] = _conflict_records(caplog)
    assert logged.endswith("conflict=transition retrying=False stopped=True elapsed_s=0.00")


def test_a_lease_lost_during_the_pause_ends_the_attempt_as_lost(monkeypatch):
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False)
    clock = _fake_clock(monkeypatch, on_sleep=lambda: setattr(heart, "lease_lost", True))

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=_refuse_first(_in_transition(), _in_transition()),
        heart=heart,
    )

    assert result == 3
    supervisor.acquire_shared.assert_called_once()
    assert clock.sleeps == [0.1]
    control.release_turn.assert_not_called()
    control.admit_chat_turn.assert_not_called()
    finish.assert_not_called()


def test_a_retried_acquire_owes_the_refused_requests_fragment(monkeypatch, tmp_path):
    """Only the granted request answers with its breakdown; the refused one did work too."""
    _configure_host(monkeypatch)
    sink = tmp_path / "startup.jsonl"
    _enable_profiling(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    measurement = _profiled_measurement()
    assert measurement is not None
    _fake_clock(monkeypatch)
    calls: list[dict] = []
    refuse = _refuse_first(_in_transition(), calls=calls)

    def configure(control, supervisor, finish):
        refuse(control, supervisor, finish)

        def stream(**kwargs):
            operation_profiling.finish(kwargs.get("measurement"), outcome="dispatched")
            return 0, "", [], {"kind": "result", "status": "completed", "exit_code": 0}, None

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)

    result, _control, _supervisor, _finish = _run_shared_boundary_case(
        monkeypatch,
        code=0,
        frame={"kind": "result", "status": "completed", "exit_code": 0},
        runtime_id="claude-code",
        configure=configure,
        measurement=measurement,
        container_action="reuse",
        resident_action="reuse",
    )

    assert result == 0
    refused_call, granted_call = (call["profiling"]["call_id"] for call in calls)
    assert refused_call != granted_call
    flush_profiling_sink()
    record = json.loads(sink.read_text().splitlines()[0])
    assert record["outcome"] == "dispatched"
    assert record["collection_complete"] is False
    assert record["missing_fragments"] == [f"sandbox_manager:{refused_call}:supervisor_acquire"]
    assert record["producers"] == ["runner", "sandbox_manager"]


@pytest.mark.parametrize("granted", ["start", "reuse"])
def test_a_new_chat_whose_refused_request_created_the_container_skips_the_marker_probe(
    monkeypatch, granted
):
    """The acquire created the container, whichever of its requests was granted."""
    _fake_clock(monkeypatch)
    refused = SandboxManagerError(
        409,
        "shared sandbox lifecycle check is in progress",
        conflict="transition",
        container_action="create",
    )

    run = _run_new_chat(monkeypatch, None, container_action=granted, acquire_refusals=(refused,))

    assert run.result == 0
    assert run.supervisor.acquire_shared.call_count == 2
    run.supervisor.initial_archive_status.assert_not_called()


# ── through a real sandbox manager ─────────────────────────────────────────


#: The harness's chat.
_THREAD = _JOB.thread_id


@pytest.fixture
def real_sandbox_manager(monkeypatch):
    """Answer the harness's acquire with a real supervisor behind the real route and client.

    The factory takes ``during_activation(state, group)``, which runs once,
    with the lock held, while the first request asks Docker about the
    container outside the lock: what another operation beginning or ending
    there would do. The supervisor's acquire records what each request was
    given, how it ended, and when it began and ended on the shared clock.
    """
    clients: list[SandboxManagerClient] = []

    def build(*, during_activation):
        manager = StandInManager()
        supervisor = SharedChatSessionSupervisor(manager)
        clock = _clocked(monkeypatch, supervisor)
        created: list[str] = []
        create, inspect, acquire = manager.create, manager.inspect, supervisor.acquire
        fired: list[str] = []

        def counted_create(spec, **kwargs):
            if spec.container_name not in manager.items:
                created.append(spec.container_name)
            return create(spec, **kwargs)

        def inspect_once(container_name):
            if not fired:
                fired.append(container_name)
                with supervisor.state.lock:
                    during_activation(supervisor.state, supervisor.state.members[_THREAD])
            return inspect(container_name)

        requests: list[dict] = []

        def recorded_acquire(*args, **kwargs):
            request = {"wait_until": kwargs.get("wait_until"), "began": clock.now}
            requests.append(request)
            try:
                lease = acquire(*args, **kwargs)
            except (SessionBusy, SessionLeaseLost) as exc:
                request["refused"] = session_lifecycle.conflict_kind(exc)
                raise
            else:
                request["container_action"] = lease.container_action
                return lease
            finally:
                request["ended"] = clock.now

        monkeypatch.setattr(manager, "create", counted_create)
        monkeypatch.setattr(manager, "inspect", inspect_once)
        monkeypatch.setattr(supervisor, "acquire", recorded_acquire)
        app = create_app(
            backend=ProcessBackend(acknowledged_unsafe=True),
            token="sandbox-manager-secret",
            shared_session_supervisor=supervisor,
        )
        client = SandboxManagerClient("http://testserver", "sandbox-manager-secret")
        client._client.close()
        client._client = TestClient(app, headers=client._headers)
        clients.append(client)

        def configure(_control, harness_supervisor, _finish):
            harness_supervisor.acquire_shared.side_effect = client.acquire_shared

        return SimpleNamespace(
            configure=configure,
            supervisor=supervisor,
            manager=manager,
            clock=clock,
            created=created,
            requests=requests,
        )

    yield build
    for client in clients:
        client.close()


def test_a_repeat_that_meets_a_check_that_does_not_end_stops_at_the_budget_and_leaves_nothing(
    monkeypatch, caplog, real_sandbox_manager
):
    """A fast refusal, then a lifecycle check that does not end: one hand-back at 10 s.

    Before the repeat carried the budget, the sandbox manager waited its own
    30 s for that check, and the turn went back to the queue after 30.5 s.
    """

    def a_check_begins_and_holds(state, group):
        state.begin_lifecycle_check_locked(group)

    real = real_sandbox_manager(during_activation=a_check_begins_and_holds)
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, harness_supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=real.configure
    )

    assert result == 0
    first, repeat = real.requests
    # The first request created the container and met the check at its start.
    assert first == {
        "wait_until": None,
        "began": 0.0,
        "refused": "transition",
        "ended": 0.0,
    }
    # The repeat, after a 0.5 s pause, was given what was left of the budget,
    # and the sandbox manager stopped waiting for the check exactly there:
    # a check it waited out is a conflict that lasts.
    assert repeat == {
        "wait_until": acquire_retry.ACQUIRE_RETRY_BUDGET_S,
        "began": 0.5,
        "refused": "busy",
        "ended": 10.0,
    }
    assert real.clock.now == acquire_retry.ACQUIRE_RETRY_BUDGET_S
    # Nothing is left behind and nothing ran twice: one container, never
    # started again, no lease, no turn, one hand-back.
    assert len(real.created) == 1
    assert real.manager.starts == []
    member = real.supervisor.state.members[_THREAD].members[_THREAD]
    assert member.lease_token is None
    assert member.lease_owner is None
    harness_supervisor.ensure_shared_resident.assert_not_called()
    control.admit_chat_turn.assert_not_called()
    control.release_turn.assert_called_once_with("sandbox_busy")
    finish.assert_not_called()
    assert [line.split("conflict=")[1] for line in _conflict_records(caplog)] == [
        "transition retrying=True stopped=False elapsed_s=0.00",
        "busy retrying=False stopped=False elapsed_s=10.00",
    ]


def test_a_conflict_that_lasts_goes_back_to_the_queue_without_asking_again(
    monkeypatch, caplog, real_sandbox_manager
):
    """Another owner took the member while the request started the group."""

    def another_owner_takes_the_member(_state, group):
        member = group.members[_THREAD]
        member.lease_token = "another-owners-lease"
        member.lease_owner = "attempt:other"

    real = real_sandbox_manager(during_activation=another_owner_takes_the_member)
    caplog.set_level(logging.WARNING, logger="cloud_agent_host.runner")

    result, control, _harness_supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=real.configure
    )

    assert result == 0
    [only] = real.requests
    assert only["refused"] == "busy"
    assert real.clock.now == 0.0
    assert real.clock.sleeps == []
    control.admit_chat_turn.assert_not_called()
    control.release_turn.assert_called_once_with("sandbox_busy")
    finish.assert_not_called()
    assert [line.split("conflict=")[1] for line in _conflict_records(caplog)] == [
        "busy retrying=False stopped=False elapsed_s=0.00",
    ]


def test_a_cold_start_that_was_asked_again_is_still_a_new_group(
    monkeypatch, tmp_path, real_sandbox_manager
):
    """Create, refused as changed, then reuse: the record says what the user waited for."""
    _configure_host(monkeypatch)
    sink = tmp_path / "startup.jsonl"
    _enable_profiling(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    measurement = _profiled_measurement()
    assert measurement is not None

    def a_check_begins_and_ends(state, group):
        state.end_lifecycle_check_locked(state.begin_lifecycle_check_locked(group))

    real = real_sandbox_manager(during_activation=a_check_begins_and_ends)

    def configure(control, harness_supervisor, finish):
        real.configure(control, harness_supervisor, finish)
        # The real sandbox manager has no process for the member yet: the
        # turn opens a residency for the one it starts.
        control.establish_shared_residency.return_value = {
            "credential": "provider-key-2",
            "generation": 12,
            "model": _JOB.model,
            **residency_connection("claude-code"),
        }

        def stream(**kwargs):
            operation_profiling.finish(kwargs.get("measurement"), outcome="dispatched")
            return 0, "", [], {"kind": "result", "status": "completed", "exit_code": 0}, None

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)

    result, control, _harness_supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        code=0,
        frame={"kind": "result", "status": "completed", "exit_code": 0},
        runtime_id="claude-code",
        configure=configure,
        measurement=measurement,
        resident_action="new",
    )

    assert result == 0
    assert finish.call_args.args[0] == "succeeded"
    control.release_turn.assert_not_called()
    first, repeat = real.requests
    assert first["refused"] == "changed"
    # The repeat found the container the refused request had created.
    assert repeat["container_action"] == "reuse"
    assert len(real.created) == 1
    flush_profiling_sink()
    record = json.loads(sink.read_text().splitlines()[0])
    assert record["facts"]["container_action"] == "create"
    assert record["facts"]["startup_path"] == "new_group"
    assert record["outcome"] == "dispatched"
    # The create's breakdown was in the refused request's answer, which was
    # never given: a per-path sample would undercount it, so it is not one.
    assert record["collection_complete"] is False
    assert [fragment.split(":")[2] for fragment in record["missing_fragments"]] == [
        "supervisor_acquire"
    ]
    assert record["producers"] == ["runner", "sandbox_manager"]


@pytest.mark.parametrize(
    ("refused", "answered", "expected"),
    [
        ([], "create", "create"),
        (["create"], "reuse", "create"),
        (["create"], "start", "create"),
        (["none", "create"], "reuse", "create"),
        (["start"], "reuse", "start"),
        (["none"], "start", "start"),
        (["none", "reuse"], "reuse", "reuse"),
        # A refusal that names no action adds none.
        ([None], "reuse", "reuse"),
        ([None, "create"], "reuse", "create"),
    ],
)
def test_the_acquire_is_reported_by_the_most_any_of_its_requests_did(refused, answered, expected):
    assert acquire_retry.acquire_container_action(refused, answered) == expected
