"""A turn's suspension of the terminals ends when the turn is done with the workspace, not before.

The supervisor, the routes, the runner's client and the registry of terminals are the real ones.
The container, the agent and the shell are stand-ins. ``test_terminal_suspension_db`` does the same
with real shells and a real control plane.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.manager_wire import ManagerWire
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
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

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_CHAT, _PEER = "athr_source", "athr_peer"


class _Shell:
    """A terminal of the group. While it is ``broken`` it answers neither step."""

    frozen = False
    broken = False

    def hurry_input(self, _by: float | None) -> None:
        pass

    def suspend(self) -> None:
        self._set(True)

    def resume(self) -> None:
        self._set(False)

    def _set(self, frozen: bool) -> None:
        if self.broken:
            raise OSError("docker did not answer")
        self.frozen = frozen


class _Host:
    """A sandbox of two chats with one open terminal, and the turns that its runner sends."""

    def __init__(self) -> None:
        self.supervisor: SharedChatSessionSupervisor = hooked_supervisor(
            StandInManager(),  # type: ignore[arg-type]
            idle_timeout_s=600,
            transport_factory=StandInTransportFactory(),
        )
        app = manager_app(self.supervisor)  # type: ignore[arg-type]
        self._context = app.state.context
        self.client = ManagerWire(app).client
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

    @contextlib.contextmanager
    def forgetting_setup(self, token: str) -> Iterator[None]:
        """The step in which a turn has the records of the last setup deleted."""
        group, _ = self.supervisor._state.member(_CHAT)
        group.operation_tokens[token] = _CHAT
        try:
            yield
        finally:
            del group.operation_tokens[token]

    @contextlib.contextmanager
    def setup_running(self, _token: str = "") -> Iterator[None]:
        """The setup script of a turn, which this host runs whatever becomes of its caller."""
        state = self.supervisor._state
        group, _ = state.member(_CHAT)
        with state.lock:
            hold = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
        try:
            yield
        finally:
            with state.lock:
                group.life.end_exclusive_locked(hold)


@pytest.fixture
def host() -> _Host:
    return _Host()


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


def test_a_next_turn_that_is_refused_leaves_a_dead_turns_terminals_frozen(host):
    """The process of the first turn died in its setup, which goes on."""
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
