"""Reconciling a group this runner already holds settles what it still owes.

These cover the decisions for a held group that the other reconciliation
tests do not reach: an orphan whose marker could not be read before, an
orphan finalization still owed, and a stopped group that kept its bridge; and
that a reconciliation's stop hold is released however its block marker write
ends.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.group_lifecycle import set_flags
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.chat_sandbox import ChatSandboxStatus
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec


class _MarkerManager(_Manager):
    """A manager whose final marker reads as ``marker``: bytes, ``None`` or an error."""

    def __init__(self, marker: bytes | Exception | None) -> None:
        super().__init__()
        self.marker = marker
        self.stops: list[bool] = []

    def _read(self) -> bytes | None:
        if isinstance(self.marker, Exception):
            raise self.marker
        return self.marker

    def read_running_final_archive_marker(
        self, _spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        del expected_container_id
        return self._read()

    def read_stopped_final_archive_marker_optional(
        self, _spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        del expected_container_id
        return self._read()

    def stop(self, spec: ChatSandboxSpec, **kwargs: Any) -> Any:
        self.stops.append(kwargs.get("release_networks", True))
        return super().stop(spec, **kwargs)


def _held(
    marker: bytes | Exception | None, *, running: bool, networks: tuple[str, ...] | None = None
) -> tuple[Any, Any, _MarkerManager, list[Any]]:
    """A hooked supervisor holding one group, its container as described."""
    manager = _MarkerManager(marker)
    spec = _spec()
    inspection = manager._inspection(spec, running=running)
    if not running:
        inspection = replace(inspection, status=ChatSandboxStatus.STOPPED)
    if networks is not None:
        inspection = replace(inspection, networks=networks)
    manager.items[spec.container_name] = inspection
    archived: list[Any] = []
    supervisor = hooked_supervisor(
        manager,
        prepare_final=lambda *_args: None,
        stopped=lambda *args: archived.append(args),
    )
    supervisor.register_manifest(spec, _members(), expected_container_id=inspection.container_id)
    group = supervisor.state.members[spec.thread_id]
    return supervisor, group, manager, archived


def test_an_unreadable_orphan_whose_marker_now_reads_is_finalized() -> None:
    supervisor, group, manager, archived = _held(b"durable-marker", running=True)
    set_flags(group, orphan_finalization_pending=True, orphan_marker_unreadable=True)

    supervisor.reconcile()

    assert len(archived) == 1
    assert manager.stops[0] is False, "the bridge is kept until the upload succeeds"
    assert group.life.orphan is None


def test_an_orphan_marker_that_stays_unreadable_keeps_the_fence_and_the_bridge() -> None:
    supervisor, group, manager, archived = _held(SandboxError("unreadable"), running=True)
    set_flags(group, orphan_finalization_pending=True, orphan_marker_unreadable=True)

    supervisor.reconcile()

    assert archived == []
    assert manager.stops == [False]
    assert group.life.orphan_marker_unreadable is True


def test_a_running_orphan_without_a_marker_is_blocked_not_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor, group, manager, archived = _held(None, running=True)
    set_flags(group, orphan_finalization_pending=True, orphan_marker_unreadable=True)
    archive = type(supervisor.state.archive)
    invalidate = archive.invalidate_final
    invalidated: list[bool] = []

    def recorded(self: Any, spec: ChatSandboxSpec, inspection: Any) -> bool:
        invalidated.append(inspection.running)
        return invalidate(self, spec, inspection)

    monkeypatch.setattr(archive, "invalidate_final", recorded)

    supervisor.reconcile()

    assert invalidated[:1] == [True], "the running orphan's unknown history is blocked first"
    assert archived == []
    assert group.life.final_archive_blocked is True
    assert group.life.orphan is None
    assert manager.stops, "a running group whose history is unknown is stopped"
    assert all(release is False for release in manager.stops)


def test_a_stopped_orphan_without_a_marker_or_bridge_owes_nothing_more() -> None:
    supervisor, group, manager, archived = _held(None, running=False, networks=())
    set_flags(group, orphan_finalization_pending=True, orphan_marker_unreadable=True)

    supervisor.reconcile()

    assert archived == []
    assert manager.stops == []
    assert group.life.orphan is None
    assert group.life.final_archive_blocked is False


def test_an_owed_orphan_finalization_is_archived() -> None:
    supervisor, group, manager, archived = _held(None, running=True)
    set_flags(group, orphan_finalization_pending=True)

    supervisor.reconcile()

    assert len(archived) == 1
    assert manager.stops[0] is False
    assert group.life.orphan is None


def test_a_stopped_group_keeping_its_bridge_with_an_unreadable_marker_is_fenced() -> None:
    supervisor, group, manager, archived = _held(
        SandboxError("unreadable"), running=False, networks=("agent-net",)
    )

    supervisor.reconcile()

    assert archived == []
    assert manager.stops == []
    assert group.life.orphan_marker_unreadable is True


class _Interrupted(BaseException):
    """An error no ``except Exception`` catches, as an interrupt would be."""


def test_the_stop_hold_is_released_however_the_block_marker_write_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor, group, manager, _archived = _held(None, running=True)
    set_flags(group, orphan_finalization_pending=True, orphan_marker_unreadable=True)

    def interrupted(_self: Any, _spec: ChatSandboxSpec, _inspection: Any) -> bool:
        raise _Interrupted

    monkeypatch.setattr(type(supervisor.state.archive), "invalidate_final", interrupted)

    with pytest.raises(_Interrupted):
        supervisor.reconcile()

    assert group.life.stop is None, "the reconciliation's stop hold was released"
    assert manager.stops == [], "nothing is stopped past an interrupted block marker"
