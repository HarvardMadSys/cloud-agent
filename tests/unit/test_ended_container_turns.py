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
    """Lists the container as ``listed`` when that is set, however it is now."""

    listed: ChatSandboxInspection | None = None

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
        return super().list() if self.listed is None else SandboxListing(readable=(self.listed,))


def _running_turn() -> tuple[_Manager, Any, Any, Any, Any]:
    """The manager, the supervisor, its running turn, that turn's CLI and its lease."""
    manager, factory = _Manager(), StandInTransportFactory()
    supervisor = hooked_supervisor(manager, transport_factory=factory)
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor.ensure_resident("athr_source", lease.token, launch)
    turn = supervisor.start_turn(
        "athr_source", lease.token, prompt="go", model="glm-5.1", reasoning_effort=None
    )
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


def _old_listing(manager: _Manager) -> None:
    """Read before the container was started for this turn."""
    manager.listed = replace(_stopped(manager.now), started_at="")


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
    [_nothing_happened, _old_listing, _failed_look, _missing, _replaced, _paused, _unknown],
)
def test_a_turn_goes_on_unless_its_own_container_is_known_to_have_ended(
    happens: Callable[[_Manager], None],
) -> None:
    manager, supervisor, turn, cli, _lease = _running_turn()
    happens(manager)

    supervisor.inventory()

    assert cli.alive
    assert supervisor.state.members["athr_source"].members["athr_source"].current_turn is turn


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
