"""A turn's suspension of the terminals ends when the turn is done with the workspace, not before.

The supervisor, the routes, the runner's client and the registry of terminals are the real ones.
The container, the agent and the shell are stand-ins. ``test_terminal_suspension_db`` does the same
with real shells and a real control plane.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from anyio.from_thread import start_blocking_portal
from tests.support.archive_policy import hooked_supervisor
from tests.support.manager_wire import ManagerWire
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.support.workspace_manager import prepared
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host import session_lifecycle
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.supervisor import turn_leases
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_host.supervisor.workspace_history import held_still
from cloud_agent_shared.contract.manager_members import (
    ACTIVATION_UNKNOWN,
    BUSY,
    LEASE_LOST,
    RESUME_UNDER_LEASE,
    SETTLE,
    SUSPEND_UNDER_LEASE,
    SharedSettleRequest,
    SharedSuspensionRequest,
)
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Future
    from contextlib import AbstractContextManager

    from anyio.abc import BlockingPortal

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_CHAT, _PEER = "athr_source", "athr_peer"


class _Shell:
    """A terminal of the group. While it is ``broken`` it answers neither step."""

    frozen = False
    broken = False
    #: Done while the shell is being resumed.
    meanwhile: Callable[[], None] | None = None

    def hurry_input(self, _by: float | None) -> None:
        pass

    def suspend(self) -> None:
        self._set(True)

    def resume(self) -> None:
        if self.meanwhile is not None:
            self.meanwhile()
        self._set(False)

    def _set(self, frozen: bool) -> None:
        if self.broken:
            raise OSError("docker did not answer")
        self.frozen = frozen


class _Host:
    """A sandbox of two chats with one open terminal, and the turns that its runner sends."""

    def __init__(self, portal: BlockingPortal) -> None:
        self.manager = StandInManager()
        self.supervisor: SharedChatSessionSupervisor = hooked_supervisor(
            self.manager,  # type: ignore[arg-type]
            idle_timeout_s=600,
            transport_factory=StandInTransportFactory(),
        )
        app = manager_app(self.supervisor)  # type: ignore[arg-type]
        self._context = app.state.context
        self._portal = portal
        self.client = ManagerWire(app, portal=portal).client
        self.shell = _Shell()
        self.terminals = self._context.terminals
        self.terminals._sessions = {_spec().thread_id: {"terminal": self.shell}}

    def acquire(self, attempt: int, *, chat: str = _CHAT) -> str:
        lease = self.client.acquire_shared(
            _spec(),
            thread_id=chat,
            activation_generation=attempt,
            owner=f"attempt:{attempt}",
            has_settled_context=False,
            members=[asdict(member) for member in _members()],
        )
        return str(lease["token"])

    def suspend(self, token: str, *, job: str = "ajob_1", chat: str = _CHAT) -> None:
        asked = SharedSuspensionRequest(token=token, job_id=job)
        self.client.send_step(SUSPEND_UNDER_LEASE, chat, asked)

    def resume(self, token: str, *, job: str = "ajob_1", chat: str = _CHAT) -> None:
        asked = SharedSuspensionRequest(token=token, job_id=job)
        self.client.send_step(RESUME_UNDER_LEASE, chat, asked)

    def abandon(self, token: str) -> None:
        self.client.abandon_shared(_CHAT, token=token, lost=False)

    def supervisor_ends_the_lease(self) -> None:
        """As the stop of the container and the sweep of lost turns do, with no request."""
        _, member = self.supervisor._state.member(_CHAT)
        with self.supervisor._state.lock:
            member.lease_token = member.lease_owner = None

    def run_step(self, step: str, token: str, meanwhile: Callable[[], None]) -> None:
        """Send the turn's request for a setup or for forgetting one, and do ``meanwhile`` in it."""

        def work(*_args: Any, **_more: Any) -> dict[str, Any]:
            meanwhile()
            return {}

        self._context.environment_preparation = SimpleNamespace(
            status=lambda *_args: {}, prepare=work, forget_installation=work
        )
        # The turn has stopped waiting, so what its request answers tells nobody anything.
        with contextlib.suppress(SandboxManagerError):
            if step == "setup":
                environment = BoundEnvironment(binding_id="bind", setup_script="make")
                self.client.prepare_environment(_CHAT, environment, activation_owner=token)
            else:
                self.client.forget_installation(_CHAT, token=token)
        self.later_resumes_end()

    @contextlib.contextmanager
    def forgetting_setup(self, token: str) -> Iterator[None]:
        """The step in which a turn has the records of the last setup deleted."""
        group, _ = self.supervisor._state.member(_CHAT)
        group.operation_tokens[token] = _CHAT
        try:
            yield
        finally:
            del group.operation_tokens[token]

    def setup_running(self, _token: str = "") -> AbstractContextManager[None]:
        """The setup script of a turn, which this host runs whatever becomes of its caller."""
        return self.workspace_held(ExclusiveHolder.ENVIRONMENT)

    @contextlib.contextmanager
    def workspace_held(self, holder: ExclusiveHolder) -> Iterator[None]:
        """A step of any kind that holds the workspace, and what its end starts."""
        state = self.supervisor._state
        group, _ = state.member(_CHAT)
        with state.lock:
            hold = group.life.begin_exclusive_locked(holder)
        try:
            yield
        finally:
            with state.lock:
                group.life.end_exclusive_locked(hold)
            self.later_resumes_end()

    def later_resumes_end(self) -> None:
        """Wait for what the last releases of the workspace started."""

        async def end() -> None:
            while self._context.later_resumes:
                await asyncio.sleep(0.001)

        self._portal.call(end)


@pytest.fixture
def host() -> Iterator[_Host]:
    with start_blocking_portal() as portal:
        yield _Host(portal)


def test_a_turn_freezes_the_terminals_until_it_resumes_them(host):
    token = host.acquire(1)

    host.suspend(token)
    assert host.shell.frozen

    host.resume(token)
    assert not host.shell.frozen


def test_a_token_that_holds_no_lease_freezes_nothing(host):
    host.acquire(1)

    with pytest.raises(SandboxManagerError) as refused:
        host.suspend("another-token")

    assert refused.value.refusal == ACTIVATION_UNKNOWN
    assert not host.shell.frozen


@pytest.mark.parametrize("end", ["abandon", "settle"])
def test_a_turn_that_gives_its_lease_back_ends_its_suspension(host, end: str):
    token = host.acquire(1)
    if end == "settle":
        launch = _launch(_CHAT, native_session_id="native-source", slot=0)
        host.supervisor.ensure_resident(_CHAT, token, launch)
        turn = host.supervisor.start_turn(
            _CHAT, token, prompt="work", model="m", reasoning_effort=None
        )
        host.supervisor.complete_turn(_CHAT, token, turn)
    host.suspend(token)

    if end == "settle":
        settled = SharedSettleRequest(token=token, job_id="ajob_1", context_status="live")
        host.client.send_step(SETTLE, _CHAT, settled)
    else:
        host.abandon(token)

    assert not host.shell.frozen


@pytest.mark.parametrize("last_request", ["resume", "abandon"])
def test_a_turn_whose_lease_the_supervisor_ended_thaws_with_its_refused_request(
    host, last_request: str
):
    """Its commands may still run when the lease ends, so the end alone thaws nothing."""
    token = host.acquire(1)
    host.suspend(token)

    host.supervisor_ends_the_lease()
    assert host.shell.frozen

    with pytest.raises(SandboxManagerError) as refused:
        getattr(host, last_request)(token)
    assert refused.value.refusal == LEASE_LOST
    assert not host.shell.frozen


@pytest.mark.parametrize("last_request", ["resume", "abandon"])
def test_a_setup_that_still_runs_keeps_the_terminals_frozen(host, last_request: str):
    """The turn's request for it broke off, so the turn gives up beside its own script."""
    token = host.acquire(1)
    host.suspend(token)

    with host.setup_running():
        with contextlib.suppress(SandboxManagerError):
            getattr(host, last_request)(token)
        assert host.shell.frozen

    newer = host.acquire(2)
    host.suspend(newer, job="ajob_2")
    host.resume(newer, job="ajob_2")
    assert not host.shell.frozen


@pytest.mark.parametrize("step", ["setup", "forgetting"])
def test_the_last_step_of_a_turn_that_gave_up_ends_its_suspension(host, step: str):
    """After a hand-back nothing else would, if no later turn comes."""
    token = host.acquire(1)
    host.suspend(token)
    frozen: list[bool] = []

    def gives_up() -> None:
        host.abandon(token)
        frozen.append(host.shell.frozen)

    host.run_step(step, token, gives_up)

    assert frozen == [True]
    assert not host.shell.frozen


def test_a_setup_that_fails_after_its_turn_gave_up_ends_the_suspension_too(host):
    token = host.acquire(1)
    host.suspend(token)

    def gives_up() -> None:
        host.abandon(token)
        raise SandboxError("the script was ended")

    host.run_step("setup", token, gives_up)

    assert not host.shell.frozen


@pytest.mark.parametrize("holder", list(ExclusiveHolder))
def test_any_holder_of_the_workspace_ends_the_suspension_as_it_lets_go(host, holder):
    """Also one that belongs to no turn, such as a restore of the files."""
    token = host.acquire(1)
    host.suspend(token)

    with host.workspace_held(holder):
        host.abandon(token)
        assert host.shell.frozen

    assert not host.shell.frozen


@pytest.mark.parametrize("by_a_stop", [False, True])
def test_an_archive_that_is_released_late_ends_the_suspension(host, by_a_stop: bool):
    """It keeps the workspace after a failure, until its own release or the container's stop."""
    token = host.acquire(1)
    host.suspend(token)
    state = host.supervisor._state
    group, _ = state.member(_CHAT)
    with state.lock:
        hold = group.life.begin_exclusive_locked(ExclusiveHolder.INITIAL_ARCHIVE)
        group.life.preserve_initial_locked(hold)
    host.abandon(token)
    assert host.shell.frozen

    with state.lock:
        if by_a_stop:
            group.life.accepted_stopped_locked()
        else:
            group.life.release_initial_locked(hold)
    host.later_resumes_end()

    assert not host.shell.frozen


def test_a_second_holder_that_follows_at_once_keeps_the_terminals_frozen(host):
    token = host.acquire(1)
    host.suspend(token)
    state = host.supervisor._state
    group, _ = state.member(_CHAT)
    with state.lock:
        first = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
    host.abandon(token)

    with state.lock:
        group.life.end_exclusive_locked(first)
        second = group.life.begin_exclusive_locked(ExclusiveHolder.HISTORY)
    host.later_resumes_end()
    assert host.shell.frozen

    with state.lock:
        group.life.end_exclusive_locked(second)
    host.later_resumes_end()
    assert not host.shell.frozen


def test_a_newer_turn_that_came_before_the_release_keeps_its_suspension(host):
    """It waits for the workspace, and may work on the same job."""
    older = host.acquire(1)
    host.suspend(older)
    state = host.supervisor._state
    group, _ = state.member(_CHAT)
    with state.lock:
        hold = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
    host.abandon(older)
    with ThreadPoolExecutor(1) as waiting:
        acquired = waiting.submit(host.acquire, 2)
        with state.lock:
            group.life.end_exclusive_locked(hold)
        newer = acquired.result(timeout=10)
    host.suspend(newer)
    host.later_resumes_end()
    assert host.shell.frozen

    host.resume(newer)
    assert not host.shell.frozen


def test_whoever_stops_the_writers_waits_for_a_resume_that_has_begun(host):
    """The resume reaches every process of the shell, also those that a restore has just stopped."""
    token = host.acquire(1)
    host.suspend(token)
    state = host.supervisor._state
    order: list[str] = []
    freeze = host.manager.freeze_shared_writers

    def stops(*asked: Any, **more: Any) -> str:
        order.append("a restore stops the writers")
        return str(freeze(*asked, **more))

    host.manager.freeze_shared_writers = stops

    def restore() -> None:
        with held_still(state, host.supervisor._lifecycle, _CHAT, start_seq=None):
            pass

    with ThreadPoolExecutor(1) as beside:
        restores: list[Future[None]] = []

        def begins_a_restore() -> None:
            # From a thread of its own, so it also needs the lock that a resume must not hold.
            restores.append(beside.submit(restore))
            group, _ = state.member(_CHAT)
            ends_at = time.monotonic() + 10
            while group.life.exclusive is None:
                assert time.monotonic() < ends_at, "the restore did not take the workspace"
                time.sleep(0.005)
            time.sleep(0.1)
            order.append("the shell goes on")

        host.shell.meanwhile = begins_a_restore
        host.abandon(token)
        restores[0].result(timeout=10)

    assert order == ["the shell goes on", "a restore stops the writers"]
    assert not host.shell.frozen


@pytest.mark.parametrize("step", ["setup", "forgetting"])
@pytest.mark.parametrize("lease_over", [False, True])
def test_a_step_that_ends_thaws_nothing_for_a_turn_that_has_not_said_it_is_done(
    host, step: str, lease_over: bool
):
    """The turn's process may have died, or go on with a command of its own."""
    token = host.acquire(1)
    host.suspend(token)
    reached: list[bool] = []

    def goes_on() -> None:
        if lease_over:
            host.supervisor_ends_the_lease()
        reached.append(True)

    host.run_step(step, token, goes_on)

    assert reached
    assert host.shell.frozen


@pytest.mark.parametrize("step", ["setup_running", "forgetting_setup"])
def test_a_resume_beside_a_running_step_is_refused_and_may_be_repeated(host, step: str):
    token = host.acquire(1)
    host.suspend(token)

    with getattr(host, step)(token), pytest.raises(SandboxManagerError) as refused:
        host.resume(token)
    assert refused.value.refusal == BUSY

    host.resume(token)
    assert not host.shell.frozen


def test_a_next_turn_that_is_refused_leaves_a_dead_turns_terminals_frozen(host, monkeypatch):
    """The process of the first turn died in its setup, which goes on."""
    monkeypatch.setattr(session_lifecycle, "CONFLICT_WAIT_S", 0.05)
    host.suspend(host.acquire(1))

    with host.setup_running():
        with pytest.raises(SandboxManagerError) as refused:
            host.acquire(2)
        assert refused.value.refusal == BUSY
        assert host.shell.frozen


def test_the_next_turn_ends_an_older_suspension_once_it_has_prepared_the_workspace(host):
    """Its acquire takes the lease of a dead turn, whose checkout may still be running."""
    host.suspend(host.acquire(1))

    newer = host.acquire(2)
    assert host.shell.frozen
    host.suspend(newer, job="ajob_2")
    assert host.shell.frozen

    host.resume(newer, job="ajob_2")
    assert not host.shell.frozen


def test_a_next_turn_that_gives_up_leaves_an_older_suspension_as_it_is(host):
    host.suspend(host.acquire(1))
    newer = host.acquire(2)
    host.suspend(newer, job="ajob_2")

    host.abandon(newer)

    assert host.shell.frozen


def test_a_late_request_of_an_older_turn_leaves_the_newer_one_its_suspension(host):
    """Also when both work on the same job, which is all the registry of terminals knows."""
    older = host.acquire(1)
    host.suspend(older)
    newer = host.acquire(2)
    host.suspend(newer)

    for late in (host.resume, host.abandon):
        with pytest.raises(SandboxManagerError):
            late(older)
        assert host.shell.frozen

    host.resume(newer)
    assert not host.shell.frozen


def test_a_suspension_that_arrives_after_its_turns_resume_does_nothing(host):
    """The turn had stopped waiting for its answer."""
    token = host.acquire(1)
    host.resume(token)

    host.suspend(token)

    assert not host.shell.frozen


def test_a_suspension_whose_lease_ends_on_its_way_leaves_the_next_turn_its_own(host, monkeypatch):
    """The lease is right as the request comes in, and over as it is carried out."""
    older = host.acquire(1)
    origin = _spec().thread_id
    leases = host.supervisor.turn_leases
    holds = leases.holds

    def taken_over_first(thread_id: str, token: str) -> bool:
        monkeypatch.setattr(leases, "holds", holds)
        host.acquire(2)
        # The control plane's request for the newer turn, which works on the same job.
        host.terminals._workspace_suspensions[origin] = {"ajob_1"}
        return holds(thread_id, token)

    monkeypatch.setattr(leases, "holds", taken_over_first)
    host.suspend(older)
    assert not host.shell.frozen, "the late request still froze the terminals"

    with pytest.raises(SandboxManagerError):
        host.abandon(older)
    assert host.terminals._workspace_suspensions[origin] == {"ajob_1"}


def test_a_suspension_that_could_not_be_ended_is_ended_by_the_next_turn(host):
    token = host.acquire(1)
    host.suspend(token)
    host.shell.broken = True
    host.abandon(token)
    assert host.shell.frozen

    host.shell.broken = False
    host.resume(host.acquire(2), job="ajob_2")
    assert not host.shell.frozen


def test_a_turn_ends_no_suspension_of_another_chat_in_the_sandbox(host):
    token = host.acquire(1)
    host.suspend(token)
    peer = host.acquire(7, chat=_PEER)
    host.suspend(peer, job="ajob_peer", chat=_PEER)

    host.resume(token)
    host.abandon(token)
    assert host.shell.frozen

    host.resume(peer, job="ajob_peer", chat=_PEER)
    assert not host.shell.frozen


@pytest.mark.parametrize("arrived", [True, False])
def test_the_control_planes_own_requests_and_the_turns_count_as_one(host, arrived: bool):
    """Both name the job. Whichever resumes first thaws, and the other finds nothing to do.

    That holds too if the turn's own request to suspend did not arrive.
    """
    token = host.acquire(1)
    origin = _spec().thread_id
    host.terminals.suspend(origin, job_id="ajob_1")
    if arrived:
        host.suspend(token)

    host.resume(token)
    assert not host.shell.frozen
    assert host.terminals.resume(origin, job_id="ajob_1") == {"ok": True, "resumed": 0}


def test_a_chat_asks_once_at_each_release_whatever_its_turns_left(host):
    state = host.supervisor._state
    older = host.acquire(1)
    host.suspend(older)
    host.shell.broken = True
    host.abandon(older)
    host.shell.broken = False
    newer = host.acquire(2)
    host.suspend(newer, job="ajob_2")
    group, _ = state.member(_CHAT)
    with state.lock:
        hold = group.life.begin_exclusive_locked(ExclusiveHolder.HISTORY)
    host.abandon(newer)
    assert len(host._context.turn_suspensions.left(_CHAT)) == 2

    for _ in range(8):
        assert len(group.life._at_release) == 1
        with state.lock:
            group.life.end_exclusive_locked(hold)
            hold = group.life.begin_exclusive_locked(ExclusiveHolder.HISTORY)
        host.later_resumes_end()

    with state.lock:
        group.life.end_exclusive_locked(hold)
    host.later_resumes_end()
    assert not host.shell.frozen
    assert host._context.turn_suspensions.left(_CHAT) == []


def test_a_resume_gives_way_after_one_shell_and_does_the_rest_at_the_release(host):
    state = host.supervisor._state
    second = _Shell()
    host.terminals._sessions[_spec().thread_id]["second"] = second
    token = host.acquire(1)
    host.suspend(token)
    group, _ = state.member(_CHAT)
    holds: list[Any] = []

    def is_taken() -> None:
        with state.lock:
            holds.append(group.life.begin_exclusive_locked(ExclusiveHolder.HISTORY))

    host.shell.meanwhile = is_taken
    host.abandon(token)

    assert (host.shell.frozen, second.frozen) == (False, True)
    assert not group.operation_tokens, "the holder still waits"

    host.shell.meanwhile = None
    with state.lock:
        group.life.end_exclusive_locked(holds[0])
    host.later_resumes_end()
    assert (host.shell.frozen, second.frozen) == (False, False)


def test_a_newer_turn_stops_the_shells_that_an_unfinished_resume_let_go(host):
    second = _Shell()
    host.terminals._sessions[_spec().thread_id]["second"] = second
    token = host.acquire(1)
    host.suspend(token)
    second.broken = True
    host.abandon(token)
    assert (host.shell.frozen, second.frozen) == (False, True)

    second.broken = False
    newer = host.acquire(2)
    host.suspend(newer, job="ajob_2")
    assert (host.shell.frozen, second.frozen) == (True, True)
    host.resume(newer, job="ajob_2")
    assert (host.shell.frozen, second.frozen) == (False, False)


@pytest.mark.parametrize("ends_in_time", [True, False])
def test_a_setup_for_a_new_terminal_waits_a_little_for_a_resume(host, monkeypatch, ends_in_time):
    monkeypatch.setattr(turn_leases, "RESUME_WAIT_S", 10.0 if ends_in_time else 0.1)
    token = host.acquire(1)
    host.suspend(token)
    host._context.environment_preparation = SimpleNamespace(
        status=lambda *_args: {}, prepare=lambda *_args, **_more: prepared("bind")
    )
    environment = BoundEnvironment(binding_id="bind", setup_script="make")
    with ThreadPoolExecutor(1) as beside:
        setups: list[Future[Any]] = []

        def opens_a_terminal() -> None:
            setups.append(beside.submit(host.client.prepare_environment, _CHAT, environment))
            if ends_in_time:
                time.sleep(0.5)
                assert not setups[0].done()
            else:
                with pytest.raises(SandboxManagerError):
                    setups[0].result(timeout=10)

        host.shell.meanwhile = opens_a_terminal
        host.abandon(token)
        if ends_in_time:
            assert setups[0].result(timeout=10) == prepared("bind")
    assert not host.shell.frozen


def test_a_new_terminal_waits_for_no_resume_when_its_setup_is_ready(host, monkeypatch):
    monkeypatch.setattr(turn_leases, "RESUME_WAIT_S", 60.0)
    token = host.acquire(1)
    host.suspend(token)
    group, _ = host.supervisor._state.member(_CHAT)
    ready = prepared("bind") | {
        "container_id": group.inspection.container_id,
        "boot_id": group.inspection.started_at,
    }
    # Another setup finishes between the two times that the supervisor looks.
    looks = iter([{}, {**ready, "ready": True}])
    host._context.environment_preparation = SimpleNamespace(status=lambda *_args: next(looks))
    environment = BoundEnvironment(binding_id="bind", setup_script="make")
    answers: list[Any] = []
    with ThreadPoolExecutor(1) as beside:

        def opens_a_terminal() -> None:
            setup = beside.submit(host.client.prepare_environment, _CHAT, environment)
            answers.append(setup.result(timeout=10))

        host.shell.meanwhile = opens_a_terminal
        host.abandon(token)
    assert answers == [ready]
    assert not host.shell.frozen


def test_a_later_resume_that_fails_in_an_unforeseen_way_is_logged(host, monkeypatch, caplog):
    token = host.acquire(1)
    host.suspend(token)

    def fails(*_args: Any, **_more: Any) -> None:
        raise RuntimeError("a fault")

    with host.workspace_held(ExclusiveHolder.HISTORY):
        host.abandon(token)
        monkeypatch.setattr(host._context.turn_suspensions, "resume_left", fails)

    assert "shared_terminals_later_resume_failed" in caplog.text
