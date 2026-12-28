"""A running turn ends when the host's listing shows that its container has ended.

Under Kata the ``docker exec`` client of a killed container goes on waiting, so the CLI's stream
says nothing.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxStatus
from cloud_agent_host.container.chat_sandbox_listing import SandboxListing
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable

FIRST_START, SECOND_START = "2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z"


class _Manager(StandInManager):
    """Lists the container as ``listed`` when that is set, however it is now.

    ``during_listing`` runs once, after a listing was read and before it is answered. A stopped
    container keeps the time of its last start, as Docker keeps it.
    """

    listed: ChatSandboxInspection | None = None
    during_listing: Callable[[], None] | None = None

    @staticmethod
    def _inspection(spec: Any, *, running: bool = True) -> ChatSandboxInspection:
        return replace(StandInManager._inspection(spec, running=running), started_at=FIRST_START)

    @property
    def now(self) -> ChatSandboxInspection:
        return self.items[_spec().container_name]

    @now.setter
    def now(self, inspection: ChatSandboxInspection) -> None:
        self.items[_spec().container_name] = inspection

    def list(self) -> SandboxListing:
        if self.listed is not None:
            return SandboxListing(readable=(self.listed,))
        listing = super().list()
        happens, self.during_listing = self.during_listing, None
        if happens is not None:
            happens()
        return listing

    def start(self, spec: Any, **kwargs: Any) -> ChatSandboxInspection:
        stopped = not self.items[spec.container_name].running
        current = super().start(spec, **kwargs)
        if stopped:
            self.now = current = replace(current, started_at=SECOND_START)
        return current


def _host() -> tuple[_Manager, StandInTransportFactory, Any]:
    """The manager, the CLIs it starts and the supervisor."""
    manager, factory = _Manager(), StandInTransportFactory()
    return manager, factory, hooked_supervisor(manager, transport_factory=factory)


def _open_chat(supervisor: Any, thread_id: str = "athr_source") -> Any:
    """Activate a chat of the sandbox and bring its CLI up; its lease."""
    lease = supervisor.acquire(
        _spec(),
        thread_id=thread_id,
        owner=f"attempt:{thread_id}",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    native, slot = ("native-source", 0) if thread_id == "athr_source" else ("native-peer", 1)
    supervisor.ensure_resident(
        thread_id, lease.token, _launch(thread_id, native_session_id=native, slot=slot)
    )
    return lease


def _start_turn(supervisor: Any, lease: Any, thread_id: str = "athr_source") -> Any:
    return supervisor.start_turn(
        thread_id, lease.token, prompt="go", model="glm-5.1", reasoning_effort=None
    )


def _running_turn() -> tuple[_Manager, Any, Any, Any, Any]:
    """The manager, the supervisor, its running turn, that turn's CLI and its lease."""
    manager, factory, supervisor = _host()
    lease = _open_chat(supervisor)
    turn = _start_turn(supervisor, lease)
    return manager, supervisor, turn, factory.transports[-1], lease


def _stopped(
    inspection: ChatSandboxInspection, status: ChatSandboxStatus = ChatSandboxStatus.STOPPED
) -> ChatSandboxInspection:
    return replace(inspection, running=False, status=status)


@pytest.mark.parametrize("status", [ChatSandboxStatus.STOPPED, ChatSandboxStatus.DEAD])
def test_a_turn_ends_when_its_container_is_listed_as_stopped(status: ChatSandboxStatus) -> None:
    manager, supervisor, turn, cli, lease = _running_turn()
    manager.now = _stopped(manager.now, status)

    supervisor.inventory()

    assert not cli.alive, "the closed CLI ends the turn's stream"
    supervisor.complete_turn("athr_source", lease.token, turn)
    assert supervisor.state.members["athr_source"].members["athr_source"].current_turn is None


def test_a_turn_ends_when_its_container_was_started_again() -> None:
    manager, supervisor, _turn, cli, _lease = _running_turn()
    manager.now = replace(manager.now, started_at=SECOND_START)

    supervisor.inventory()

    assert not cli.alive


def _failed_look(manager: _Manager) -> None:
    manager.listed = _stopped(manager.now)

    def inspect(_name: str) -> ChatSandboxInspection:
        raise SandboxError("docker did not answer")

    manager.inspect = inspect  # type: ignore[method-assign]


def _missing(manager: _Manager) -> None:
    manager.listed = _stopped(manager.now)
    manager.items.clear()


def _replaced(manager: _Manager) -> None:
    manager.listed = _stopped(manager.now)
    manager.now = replace(_stopped(manager.now), container_id="another-container")


def _paused(manager: _Manager) -> None:
    manager.now = _stopped(manager.now, ChatSandboxStatus.PAUSED)


def _unknown(manager: _Manager) -> None:
    manager.now = _stopped(manager.now, ChatSandboxStatus.UNKNOWN)


def _nothing_happened(_manager: _Manager) -> None:
    pass


@pytest.mark.parametrize(
    "happens",
    [_nothing_happened, _failed_look, _missing, _replaced, _paused, _unknown],
)
def test_a_turn_goes_on_unless_its_own_container_is_known_to_have_ended(
    happens: Callable[[_Manager], None],
) -> None:
    manager, supervisor, turn, cli, _lease = _running_turn()
    happens(manager)

    supervisor.inventory()

    assert cli.alive
    assert supervisor.state.members["athr_source"].members["athr_source"].current_turn is turn


def test_a_listing_read_before_a_start_ends_no_turn() -> None:
    """Another chat wakes the stopped sandbox while the host's listing is still being answered."""
    manager, factory, supervisor = _host()
    _open_chat(supervisor)
    manager.now = replace(_stopped(manager.now), networks=())
    leases: list[Any] = []
    manager.during_listing = lambda: leases.append(_open_chat(supervisor, "athr_peer"))

    supervisor.inventory()

    group = supervisor.state.members["athr_peer"]
    assert group.inspection == manager.now, "the old listing must not hide the start"
    turn = _start_turn(supervisor, leases[0], "athr_peer")
    supervisor.inventory()
    assert factory.transports[-1].alive
    assert group.members["athr_peer"].current_turn is turn


def test_a_listing_read_before_a_start_does_not_stop_the_sandbox_again() -> None:
    """A stop that kept the bridge is finished from a listing, but not once the sandbox runs."""
    manager, _factory, supervisor = _host()
    supervisor.release_unanswered("athr_source", _open_chat(supervisor).token)
    manager.now = _stopped(manager.now)

    def read_a_file() -> None:
        token, _ = supervisor.operation_opened("athr_source")
        supervisor.operation_closed("athr_source", token)

    manager.during_listing = read_a_file

    supervisor.inventory()

    assert manager.now.running


def test_a_turn_begins_in_the_container_that_docker_has_then() -> None:
    """What the group remembers may be older than the container's last start."""
    manager, factory, supervisor = _host()
    lease = _open_chat(supervisor)
    manager.now = replace(manager.now, started_at=SECOND_START)
    _start_turn(supervisor, lease)

    supervisor.inventory()

    assert factory.transports[-1].alive


@pytest.mark.parametrize("error", [SandboxError("docker did not answer"), OSError("no memory")])
def test_a_turn_begins_though_docker_does_not_say_where(error: Exception) -> None:
    manager, _factory, supervisor = _host()
    lease = _open_chat(supervisor)

    def inspect(_name: str) -> ChatSandboxInspection:
        raise error

    manager.inspect = inspect  # type: ignore[method-assign]
    turn = _start_turn(supervisor, lease)

    member = supervisor.state.members["athr_source"].members["athr_source"]
    assert member.current_turn is turn
    supervisor.complete_turn("athr_source", lease.token, turn)
    assert not member.turn_lock.locked()


def test_a_turn_that_began_meanwhile_keeps_its_cli() -> None:
    """The next turn may start while the ended container is looked at once more."""
    manager, supervisor, turn, cli, _lease = _running_turn()
    manager.now = _stopped(manager.now)
    ended = manager.now

    def inspect(_name: str) -> ChatSandboxInspection:
        with supervisor.state.lock:
            member = supervisor.state.members["athr_source"].members["athr_source"]
            if member.current_turn is turn:
                member.current_turn = object()
        return ended

    manager.inspect = inspect  # type: ignore[method-assign]

    supervisor.inventory()

    assert cli.alive


def test_the_cli_is_closed_without_the_state_lock() -> None:
    manager, supervisor, _turn, cli, _lease = _running_turn()
    manager.now = _stopped(manager.now)
    free: list[bool] = []
    close = cli.close

    def closing() -> None:
        def probe() -> None:
            if supervisor.state.lock.acquire(timeout=1.0):
                supervisor.state.lock.release()
                free.append(True)

        other = threading.Thread(target=probe)
        other.start()
        other.join()
        close()

    cli.close = closing

    supervisor.inventory()

    assert free == [True]


def _idle_chat() -> tuple[_Manager, StandInTransportFactory, Any]:
    """A chat whose turn has ended, its CLI kept for the next message."""
    manager, factory, supervisor = _host()
    lease = _open_chat(supervisor)
    supervisor.settle("athr_source", lease.token, job_id="job", context_status="live")
    return manager, factory, supervisor


def _next_message(supervisor: Any) -> Any:
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:next",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )
    supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )
    return lease


@pytest.mark.parametrize("swept", [False, True])
def test_a_message_after_an_idle_container_ended_gets_a_new_cli(swept: bool) -> None:
    """The client of the old CLI still waits, so it reads as alive in the container's next run."""
    manager, factory, supervisor = _idle_chat()
    old = factory.transports[-1]
    manager.now = _stopped(manager.now)
    if swept:
        supervisor.inventory()
    assert old.alive

    lease = _next_message(supervisor)

    assert not old.alive, "the old client is closed"
    assert len(factory.transports) == 2
    assert factory.transports[-1].launch.native_session_id == "native-source"
    turn = _start_turn(supervisor, lease)
    supervisor.inventory()
    assert factory.transports[-1].alive
    supervisor.complete_turn("athr_source", lease.token, turn)


def test_a_message_keeps_the_cli_of_a_container_that_runs_on() -> None:
    _manager, factory, supervisor = _idle_chat()

    _next_message(supervisor)

    assert len(factory.transports) == 1


def test_a_message_keeps_the_cli_when_docker_does_not_say() -> None:
    """A listing that shows the container started again is not proof enough to end the CLI."""
    manager, factory, supervisor = _idle_chat()
    lease = _next_message(supervisor)
    supervisor.settle("athr_source", lease.token, job_id="job", context_status="live")
    group = supervisor.state.members["athr_source"]
    group.inspection = replace(group.inspection, started_at=SECOND_START)
    _failed_look(manager)

    supervisor._sessions.ensure_transport(
        group,
        group.members["athr_source"],
        _launch("athr_source", native_session_id="native-source", slot=0),
    )

    assert len(factory.transports) == 1
