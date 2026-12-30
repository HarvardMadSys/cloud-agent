"""A stop at which a chat's own history could not be flushed, and the stops after it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.unit.test_shared_session_supervisor import _members
from tests.unit.test_superseded_archive_lifecycle import (
    _POLICY,
    _Bucket,
    _client,
    _deliver_policy,
    _Host,
    _host,
    _http,
    _idle_after_files,
    _release_pass,
    _spec,
    _stopped_docker,
)

if TYPE_CHECKING:
    from pathlib import Path


def _transport(host: _Host, *, flushes: bool) -> None:
    """Give the chat a CLI, whose close either flushes its history or fails."""

    def close() -> None:
        if not flushes:
            raise RuntimeError("the CLI did not end")

    member = host.supervisor.state.members["athr_source"].members["athr_source"]
    member.transport = SimpleNamespace(alive=True, close=close)
    member.resident_state = "live"


def test_a_failed_flush_costs_one_checkpoint_and_no_later_one(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    spec, bucket = _spec(), _Bucket()
    docker = _stopped_docker(spec)
    host = _host(tmp_path, docker, bucket)
    host.controller.apply(_POLICY.as_dict())
    name = spec.container_name
    try:
        _idle_after_files(host, spec)
        host.supervisor._runs.record_changed()
        ran = docker.items[name]
        assert host.checkpoints.owed(spec, ran) is not None
        _transport(host, flushes=False)

        host.supervisor.sweep()

        assert "sandbox_native_history_flush_failed" in [
            getattr(record, "event", None) for record in caplog.records
        ]
        assert (docker.items[name].running, docker.items[name].networks) == (False, ())
        # The run is owed nothing, also when its own record is written late or a manager restarts.
        host.controller.record_run(spec, ran, tuple(_members()), start_seq=7)
        host.supervisor.reconcile()
        host.drain_recovery()
        assert host.checkpoints.owed(spec, docker.items[name]) is None
        assert bucket.objects == {}

        # The chat goes on where it was, and its next stop takes a checkpoint.
        token, opened = host.supervisor.operation_opened(spec.thread_id, start_seq=8)
        assert opened.running
        _transport(host, flushes=True)
        host.supervisor.operation_closed(spec.thread_id, token)
        host.now[0] += 61
        host.supervisor.sweep()

        assert len(bucket.checkpoints()) == len(bucket.objects) == 1
        receipt = host.checkpoints.latest(spec.sandbox_id)
        assert receipt is not None and receipt.start_seq == 8
    finally:
        host.close()


@pytest.mark.asyncio
async def test_a_group_can_be_deleted_after_a_failed_flush(tmp_path: Path) -> None:
    spec, bucket = _spec(), _Bucket()
    docker = _stopped_docker(spec)
    host = _host(tmp_path, docker, bucket)
    try:
        async with _http(host) as http:
            await _deliver_policy(http)
            _idle_after_files(host, spec)
            _transport(host, flushes=False)
            host.supervisor.sweep()
            assert (await _release_pass(_client(http)))["deleted"] is True
        assert (docker.removals, bucket.objects) == (1, {})
    finally:
        host.close()
