"""A Fork the control plane has ended starts nothing more on its host."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.session_lifecycle import SessionLeaseLost

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_FORK: dict[str, Any] = {
    "source_native_session_id": "native-source",
    "source_native_turn_no": 1,
    "target_thread_id": "athr_child",
    "target_slot_id": 2,
    "source_launch": _launch("athr_source", native_session_id="native-source", slot=0),
    "target_launch": _launch("athr_child", native_session_id=None, slot=2),
}


@pytest.fixture
def host() -> tuple[SharedChatSessionSupervisor, list[str]]:
    """A host with the source chat, and the Forks its CLI was asked for."""
    forks: list[str] = []

    def native_forker(_spec: Any, _source: Any, operation_id: str, *_rest: Any) -> str:
        forks.append(operation_id)
        return f"native-of-{operation_id}"

    supervisor = hooked_supervisor(
        StandInManager(),  # type: ignore[arg-type]
        transport_factory=StandInTransportFactory(),  # type: ignore[arg-type]
        native_forker=native_forker,
    )
    supervisor.register_manifest(_spec(), _members())
    return supervisor, forks


def test_a_request_that_arrives_after_the_end_of_its_fork_starts_nothing(
    host: tuple[SharedChatSessionSupervisor, list[str]],
) -> None:
    supervisor, forks = host

    assert supervisor.end_fork(
        "late", source_thread_id="athr_source", target_thread_id="athr_child"
    )

    with pytest.raises(SessionLeaseLost, match="this native session fork has ended"):
        supervisor.fork_native("athr_source", operation_id="late", **_FORK)
    assert forks == []
    assert not supervisor.owns("athr_child")
    # Another Fork of the same chat is not affected.
    supervisor.fork_native("athr_source", operation_id="next", **_FORK)
    assert supervisor.status("athr_child").native_session_id == "native-of-next"


def test_a_child_that_has_a_turn_is_not_ended(
    host: tuple[SharedChatSessionSupervisor, list[str]],
) -> None:
    supervisor, _forks = host
    supervisor.fork_native("athr_source", operation_id="made", **_FORK)
    child = [*_members(), replace(_members()[0], thread_id="athr_child", resident_slot_id=2)]
    child[-1] = replace(child[-1], native_session_id="native-of-made")
    supervisor.acquire(
        _spec(),
        thread_id="athr_child",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=child,
        expected_container_id="container-shared",
    )

    assert not supervisor.end_fork(
        "made", source_thread_id="athr_source", target_thread_id="athr_child"
    )

    assert supervisor.owns("athr_child")


def test_the_end_of_a_fork_removes_the_copy_of_the_session_it_left(
    host: tuple[SharedChatSessionSupervisor, list[str]],
) -> None:
    supervisor, _forks = host
    supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )

    ended = supervisor.end_fork(
        "failed", source_thread_id="athr_source", target_thread_id="athr_child"
    )

    assert ended
    factory: Any = supervisor._forks._transport_factory
    assert factory.cleared == [(_spec().sandbox_id, "failed", "athr_child")]

    # Files that vanish while another Fork copies them would fail it.
    with supervisor._state.members["athr_source"].fork_mutex:
        assert supervisor.end_fork(
            "failed", source_thread_id="athr_source", target_thread_id="athr_child"
        )
    assert len(factory.cleared) == 1
