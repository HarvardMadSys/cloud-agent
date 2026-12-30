"""The first manager without lifecycle archives, on containers as the release before it left them.

That release wrote a marker into each container it stopped, and kept the container's bridge until
the final archive of the stop was stored. COMPAT(remove-after=2027-01-31): no host has such a
container once every one runs a release without these archives.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_superseded_archive_lifecycle import (
    _BRIDGE,
    _NAMESPACE,
    _POLICY,
    _Bucket,
    _client,
    _deliver_policy,
    _Docker,
    _Host,
    _host,
    _http,
    _release_pass,
    _spec,
)

from cloud_agent_host.container.chat_sandbox import ChatSandboxStatus

if TYPE_CHECKING:
    from pathlib import Path

_CONTAINER = "container-shared"
_STARTED_AT = "2026-11-30T00:00:00Z"


def _marker(state: str) -> bytes:
    """``final-archive-v1.json`` as the earlier release wrote it."""
    marker = {
        "namespace_sha256": hashlib.sha256(_NAMESPACE.encode()).hexdigest(),
        "sandbox_id": _spec().sandbox_id,
        "generation": _spec().generation,
        "container_id": _CONTAINER,
        "policy": _POLICY.as_dict(),
        "state": state,
    }
    return (json.dumps(marker, sort_keys=True, separators=(",", ":")) + "\n").encode()


@dataclass(frozen=True)
class _Left:
    """A container of the earlier release, with the bridge it kept."""

    marker: bytes
    running: bool = False
    #: Whether that manager had recorded which run a checkpoint is owed of.
    recorded: bool = True


_LEFT = {
    "pending": _Left(_marker("pending")),
    "blocked": _Left(_marker("skipped")),
    "unreadable": _Left(b"\x00 not a marker", recorded=False),
    "unreadable and running": _Left(b"\x00 not a marker", running=True),
}


class _LeftDocker(_Docker):
    """Docker with that container, whose marker nobody may read, write or remove."""

    def __init__(self, left: _Left) -> None:
        super().__init__()
        self.marker = left.marker
        name = _spec().container_name
        self.items[name] = replace(
            self._inspection(_spec(), running=left.running),
            status=ChatSandboxStatus.RUNNING if left.running else ChatSandboxStatus.STOPPED,
            networks=(_BRIDGE,),
            started_at=_STARTED_AT,
        )

    @property
    def markers(self) -> Any:
        pytest.fail("the marker of an earlier release was used")

    @markers.setter
    def markers(self, _value: object) -> None:
        """The stand-in this extends serves its own markers."""


def _owe(tmp_path: Path) -> None:
    """The record beside the container, as the earlier release wrote it before its stop."""
    name = hashlib.sha256(_spec().sandbox_id.encode()).hexdigest()
    path = tmp_path / "archives" / "checkpoints" / f"{name}.owed.json"
    path.parent.mkdir(parents=True)
    member = {
        "thread_id": "athr_source",
        "native_session_id": "native-source",
        "last_settled_job_id": "ajob_source",
        "context_status": "live",
    }
    record = {
        "sandbox_id": _spec().sandbox_id,
        "generation": _spec().generation,
        "container_id": _CONTAINER,
        "started_at": _STARTED_AT,
        "start_seq": 7,
        "members": [member],
        "recoveries": 0,
    }
    path.write_text(json.dumps(record))


def _updated(tmp_path: Path, left: _Left) -> tuple[_LeftDocker, _Bucket, _Host]:
    if left.recorded:
        _owe(tmp_path)
    docker, bucket = _LeftDocker(left), _Bucket()
    return docker, bucket, _host(tmp_path, docker, bucket)


@pytest.mark.asyncio
@pytest.mark.parametrize("then", ["started", "deleted"])
@pytest.mark.parametrize("case", list(_LEFT))
async def test_a_container_of_the_earlier_release_can_be_started_and_deleted(
    tmp_path: Path, case: str, then: str
) -> None:
    left = _LEFT[case]
    docker, bucket, host = _updated(tmp_path, left)
    name = _spec().container_name
    try:
        async with _http(host) as http:
            # As the runner does first: with the policy the manager starts and looks for containers.
            await _deliver_policy(http)

            assert docker.items[name].running is False
            assert docker.items[name].networks == ()
            [row] = host.supervisor.list()
            assert (row.lifecycle_pending, row.group_busy) == (False, False)
            host.drain_recovery()
            # What was on record is taken, and nothing else is stored.
            assert len(bucket.checkpoints()) == len(bucket.objects) == int(left.recorded)
            receipt = host.checkpoints.latest(_spec().sandbox_id)
            assert (receipt.start_seq if receipt else None) == (7 if left.recorded else None)

            if then == "started":
                token, opened = host.supervisor.operation_opened(_spec().thread_id, start_seq=8)
                assert opened.running
                host.supervisor.operation_closed(_spec().thread_id, token)
            else:
                assert (await _release_pass(_client(http)))["deleted"] is True
                assert (docker.removals, docker.items) == (1, {})
    finally:
        host.close()


@pytest.mark.asyncio
async def test_a_chat_does_not_wait_for_the_checkpoint_the_earlier_release_left(
    tmp_path: Path,
) -> None:
    docker, bucket, host = _updated(tmp_path, _LEFT["pending"])
    host.supervisor._checkpoints.run_due = lambda: None  # type: ignore[method-assign]
    try:
        async with _http(host) as http:
            await _deliver_policy(http)
            host.supervisor.operation_opened(_spec().thread_id, start_seq=8)
        assert docker.items[_spec().container_name].running
        assert bucket.objects == {}
    finally:
        host.close()
