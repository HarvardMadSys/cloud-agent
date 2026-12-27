"""A stop whose checkpoint is not stored, for its size or a full disk, is an incident."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.unit.test_archive_size_limits import _incidents, _reported
from tests.unit.test_killed_manager_checkpoint import _Node
from tests.unit.test_superseded_archive_lifecycle import _idle_stop_after_files, _spec

from cloud_agent_host.archive import sandbox_checkpoints
from cloud_agent_host.archive.checkpoint_retries import CHECKPOINT_RETRY_DELAYS_S
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace

if TYPE_CHECKING:
    from typing import Any

    from tests.unit.test_superseded_archive_lifecycle import _Host


def _stop(node: _Node, host: _Host | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Stop the sandbox cleanly; what the next heartbeat says about it."""
    host = host or node.manager()
    incidents = _incidents()
    host.controller._on_unarchived = incidents.observe_unarchived
    _idle_stop_after_files(host, _spec())
    assert node.state() == "uploaded"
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


def test_a_checkpoint_the_disk_has_no_room_for_is_an_incident(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise ArchiveNoSpace(17, free_bytes=17)

    host = node.manager()
    with monkeypatch.context() as patch:
        patch.setattr(sandbox_checkpoints, "_require_room", full)
        assert _stop(node, host) == [("checkpoint_no_space", {"limit": 17})]
    assert node.checkpoints() == 0

    # A later try reports nothing more, and its checkpoint ends the incident.
    incidents = _incidents()
    host.controller._on_unarchived = incidents.observe_unarchived
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    host.supervisor._checkpoints.run_due()
    assert (_reported(incidents, _spec().sandbox_id), node.checkpoints()) == ([], 1)


def test_a_stored_checkpoint_or_one_refused_for_another_reason_is_none(tmp_path) -> None:
    node = _Node(tmp_path)
    assert (_stop(node), node.checkpoints()) == ([], 1)

    refused = _Node(tmp_path / "refused")
    refused.bucket.refuses_checkpoints = True
    assert (_stop(refused), refused.checkpoints()) == ([], 0)
