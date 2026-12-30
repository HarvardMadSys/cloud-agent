"""Reconciling a group that this manager already holds finishes the stop it is in, once."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.group_lifecycle import set_flags
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.group_lifecycle_state import StopCheckpoint

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec


class _Stops(_Manager):
    """Records whether each stop released the bridge; the first release fails as scripted."""

    def __init__(self) -> None:
        super().__init__()
        self.stops: list[bool] = []
        self.release_error: BaseException | None = None

    def stop(self, spec: ChatSandboxSpec, **kwargs: Any) -> Any:
        releases = kwargs.get("release_networks", True)
        self.stops.append(releases)
        if releases and self.release_error is not None:
            error, self.release_error = self.release_error, None
            raise error
        return super().stop(spec, **kwargs)


def _held(
    unfinished: StopCheckpoint | None, *, running: bool, networks: tuple[str, ...] = ("agent-net",)
) -> tuple[Any, Any, _Stops, list[str]]:
    """A supervisor holding one group, and what was done about its checkpoint."""
    manager = _Stops()
    spec = _spec()
    manager.items[spec.container_name] = replace(
        manager._inspection(spec, running=running), networks=networks
    )
    done: list[str] = []
    supervisor = hooked_supervisor(
        manager,
        owe_checkpoint=lambda *_args: done.append("owed"),
        stopped=lambda *_args: done.append("taken"),
        leave_checkpoint=lambda *_args: done.append("left"),
    )
    supervisor.register_manifest(spec, _members(), expected_container_id="container-shared")
    group = supervisor.state.members[spec.thread_id]
    set_flags(group, unfinished_stop=unfinished)
    return supervisor, group, manager, done


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize(
    ("unfinished", "checkpoint"),
    [
        (StopCheckpoint.TAKE, ["taken"]),
        (StopCheckpoint.LEAVE, ["left"]),
        (StopCheckpoint.DONE, []),
    ],
)
def test_an_unfinished_stop_goes_on_where_it_ended(
    unfinished: StopCheckpoint, checkpoint: list[str], running: bool
) -> None:
    supervisor, group, manager, done = _held(unfinished, running=running)
    with pytest.raises(SessionBusy, match="stop is not finished"):
        supervisor.operation_opened("athr_source")

    supervisor.reconcile()
    supervisor.reconcile()

    # The bridge is kept until the checkpoint is taken or left.
    assert manager.stops == ([False, True] if running else [True])
    owes = running and unfinished is StopCheckpoint.TAKE
    assert done == (["owed", *checkpoint] if owes else checkpoint)
    assert group.life.unfinished_stop is None
    supervisor.operation_opened("athr_source")


@pytest.mark.parametrize("unfinished", list(StopCheckpoint))
def test_a_bridge_that_is_not_released_at_once_costs_no_second_checkpoint(
    unfinished: StopCheckpoint,
) -> None:
    supervisor, group, manager, done = _held(unfinished, running=False)
    manager.release_error = SandboxError("bridge release failed")

    supervisor.reconcile()

    assert group.life.unfinished_stop is StopCheckpoint.DONE
    assert group.life.stop is None
    before = list(done)
    supervisor.reconcile()

    assert done == before
    assert manager.stops == [True, True]
    assert group.life.unfinished_stop is None


def test_a_group_that_stopped_and_kept_its_bridge_loses_it() -> None:
    """It ended by itself, so only what is on record says which run its state is of."""
    supervisor, group, manager, done = _held(None, running=False)

    supervisor.reconcile()

    assert (done, manager.stops) == (["left"], [True])
    assert group.life.unfinished_stop is None


def test_a_stopped_group_without_a_bridge_owes_nothing_more() -> None:
    supervisor, _group, manager, done = _held(None, running=False, networks=())

    supervisor.reconcile()

    assert (done, manager.stops) == ([], [])


class _Interrupted(BaseException):
    """An error no ``except Exception`` catches, as an interrupt would be."""


def test_the_stop_hold_is_released_however_the_stop_ends() -> None:
    supervisor, group, manager, _done = _held(StopCheckpoint.TAKE, running=False)
    manager.release_error = _Interrupted()

    with pytest.raises(_Interrupted):
        supervisor.reconcile()

    assert group.life.stop is None
    assert group.life.unfinished_stop is StopCheckpoint.DONE
