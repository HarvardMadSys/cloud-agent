"""A stop whose checkpoint is given up is an incident, and one that is tried again is none."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from tests.unit.test_killed_manager_checkpoint import _Node
from tests.unit.test_superseded_archive_lifecycle import _idle_stop_after_files, _spec

from cloud_agent_host import sandbox_manager
from cloud_agent_host.archive import sandbox_checkpoints
from cloud_agent_host.archive.checkpoint_retries import (
    CHECKPOINT_RETRY_DELAYS_S,
    MAX_CHECKPOINT_RECOVERIES,
    MAX_FAILED_BEGINNINGS,
)
from cloud_agent_host.archive.sandbox_archive_presigned import S3ArchiveUnreachable
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.sandbox_incidents import SandboxIncidents
from cloud_agent_shared.sandbox_incidents import SandboxIncident

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from tests.unit.test_superseded_archive_lifecycle import _Host

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager


def _incidents(clock: Callable[[], float] = lambda: 1_000.0) -> SandboxIncidents:
    return SandboxIncidents(read_journals=lambda *_args: None, clock=clock)


def _reported(incidents: SandboxIncidents, sandbox_id: str) -> list[tuple[str, dict[str, Any]]]:
    """What the next heartbeat carries, in rows the control plane accepts."""
    rows = incidents.outbox.pending(sandbox_id)
    assert all(SandboxIncident.model_validate(row).is_valid() for row in rows)
    assert {row["scope"] for row in rows} <= {"sandbox"}
    return [(row["kind"], row["details"]) for row in rows]


def _stop(node: _Node, host: _Host | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Stop the sandbox cleanly; what the next heartbeat says about it."""
    host = host or node.manager()
    incidents = _incidents()
    host.controller._on_unarchived = incidents.observe_unarchived
    _idle_stop_after_files(host, _spec())
    assert node.docker.items[_spec().container_name].networks == ()
    return _reported(incidents, _spec().sandbox_id)


@pytest.mark.parametrize("measured", ["uncompressed", "stored"])
def test_a_checkpoint_over_the_limit_is_an_incident(
    tmp_path, monkeypatch, caplog, measured: str
) -> None:
    node = _Node(tmp_path)
    if measured == "uncompressed":
        node.images.own_bytes = str(4 * node.policy.max_archive_bytes + 1)
    else:
        export = sandbox_checkpoints.export_checkpoint_archive
        monkeypatch.setattr(
            sandbox_checkpoints,
            "export_checkpoint_archive",
            lambda *args, **options: export(*args, **{**options, "max_bytes": 1024}),
        )

    reported = _stop(node)

    assert node.checkpoints() == 0
    assert reported == [("checkpoint_too_large", {"limit": node.policy.max_archive_bytes})]
    assert [
        record.error_type
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_checkpoint_failed"
    ] == ["CheckpointTooLarge"]


@pytest.mark.parametrize("fault", ["full disk", "outage"])
def test_only_the_last_try_of_a_checkpoint_is_an_incident(
    tmp_path, monkeypatch, fault: str
) -> None:
    node = _Node(tmp_path)

    def fail(*_args: Any, **_kwargs: Any) -> None:
        if fault == "outage":
            raise S3ArchiveUnreachable("the connection broke off")
        raise ArchiveNoSpace(17, free_bytes=17)

    monkeypatch.setattr(sandbox_checkpoints, "_require_room", fail)
    host = node.manager()
    reported = [_stop(node, host)]
    for delay in (*CHECKPOINT_RETRY_DELAYS_S, *CHECKPOINT_RETRY_DELAYS_S):
        incidents = _incidents()
        host.controller._on_unarchived = incidents.observe_unarchived
        host.now[0] += delay
        host.supervisor._checkpoints.run_due()
        reported.append(_reported(incidents, _spec().sandbox_id))

    last = {
        "full disk": ("checkpoint_no_space", {"limit": 17}),
        "outage": ("checkpoint_failed", {}),
    }[fault]
    assert reported == [[], [], [last], [], []]
    assert node.checkpoints() == 0


def test_a_checkpoint_that_is_stored_is_no_incident(tmp_path) -> None:
    node = _Node(tmp_path)
    assert (_stop(node), node.checkpoints()) == ([], 1)


def test_a_checkpoint_refused_for_good_is_an_incident_at_once(tmp_path) -> None:
    node = _Node(tmp_path)
    node.bucket.refuses_checkpoints = True
    assert (_stop(node), node.checkpoints()) == ([("checkpoint_failed", {})], 0)


def _manager_after_one_that_left_it(node: _Node) -> tuple[_Host, SandboxIncidents]:
    """A manager that starts with the checkpoint of an earlier one's stop on record."""
    host = node.manager()
    host.controller.leave_checkpoints()
    _idle_stop_after_files(host, _spec())
    assert host.checkpoints.owed(_spec(), node.docker.items[_spec().container_name]) is not None
    host, incidents = node.manager(), _incidents()
    host.controller._on_unarchived = incidents.observe_unarchived
    return host, incidents


def _is_given_up_once(node: _Node, host: _Host, incidents: SandboxIncidents) -> None:
    for _ in range(2 * MAX_FAILED_BEGINNINGS):
        host.supervisor._checkpoints.run_due()
        host.now[0] += max(CHECKPOINT_RETRY_DELAYS_S)
    assert _reported(incidents, _spec().sandbox_id) == [("checkpoint_failed", {})]
    assert node.checkpoints() == 0
    assert host.controller.checkpoints_due() == []
    assert not host.checkpoints.owed_unreadable(_spec().sandbox_id)


def test_a_checkpoint_that_ended_every_manager_is_an_incident(tmp_path) -> None:
    node = _Node(tmp_path)
    host, incidents = _manager_after_one_that_left_it(node)
    current = node.docker.items[_spec().container_name]
    owed = host.checkpoints.owed(_spec(), current)
    assert owed is not None
    host.checkpoints.owe(
        _spec(),
        current,
        owed.members,
        start_seq=owed.start_seq,
        recoveries=MAX_CHECKPOINT_RECOVERIES,
    )
    host.supervisor.reconcile()

    _is_given_up_once(node, host, incidents)


@pytest.mark.parametrize("fault", ["container", "record cannot be written"])
def test_a_checkpoint_that_never_begins_is_an_incident(tmp_path, monkeypatch, fault: str) -> None:
    node = _Node(tmp_path)
    host, incidents = _manager_after_one_that_left_it(node)
    host.supervisor.reconcile()
    if fault == "container":
        monkeypatch.setattr(node.docker, "inspect", lambda *_args, **_kwargs: None)
    else:
        monkeypatch.setattr(SandboxCheckpointStore, "owe", lambda *_args, **_kwargs: False)

    _is_given_up_once(node, host, incidents)


@pytest.mark.parametrize("since", ["before the manager started", "while it ran"])
def test_a_record_that_cannot_be_read_is_an_incident(tmp_path, since: str) -> None:
    """It says that a checkpoint is owed, and no longer of which run."""
    node = _Node(tmp_path)
    host, incidents = _manager_after_one_that_left_it(node)
    if since == "while it ran":
        host.supervisor.reconcile()
    host.checkpoints._owed_path(_spec().sandbox_id).write_bytes(b"{")
    if since != "while it ran":
        host.supervisor.reconcile()

    _is_given_up_once(node, host, incidents)


def test_the_sandbox_manager_reports_what_its_checkpoints_give_up(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_SANDBOX_ARCHIVE_STATE_DIR", str(tmp_path))
    node, incidents = _Node(tmp_path), _incidents()
    monkeypatch.setattr(
        node.docker,
        "backend",
        SimpleNamespace(docker_binary="docker", sandbox_namespace="pool-east"),
        raising=False,
    )
    controller, _store = sandbox_manager._archive_parts(
        cast("ChatSandboxManager", node.docker), token="host-secret", incidents=incidents
    )
    assert controller._owed is not None

    controller._owed.give_up(_spec(), "container-shared", "Error")

    assert _reported(incidents, _spec().sandbox_id) == [("checkpoint_failed", {})]
