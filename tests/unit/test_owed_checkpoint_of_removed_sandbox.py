"""What a host still owes of a sandbox whose container it removed."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from tests.unit.test_shared_session_supervisor import _members
from tests.unit.test_superseded_archive_lifecycle import (
    _Bucket,
    _Docker,
    _host,
    _spec,
    _stopped_docker,
)

from cloud_agent_shared.sandbox_restore import CheckpointRestore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_CONTAINER = "container-shared"


class _RestoringDocker(_Docker):
    """Docker that can put a restored container in the place of an older one."""

    def remove_superseded(self, spec, *, keep_checkpoint=None) -> bool:
        return self.items.pop(spec.container_name, None) is not None

    def create(self, spec, *, image=None, checkpoint_id=None, facts=None, observer=None):
        return super().create(spec, facts=facts, observer=observer)


def _delete(supervisor: SharedChatSessionSupervisor) -> None:
    supervisor.register_manifest(_spec(), _members(), expected_container_id=_CONTAINER)
    supervisor.begin_archive(
        _spec().thread_id,
        request_id="delete-1",
        generation=_spec().generation,
        container_id=_CONTAINER,
    )
    supervisor.commit_archive(_spec(), request_id="delete-1", container_id=_CONTAINER)


def _delete_absent(supervisor: SharedChatSessionSupervisor) -> None:
    assert supervisor.admin_deletion_target_absent(
        _spec().thread_id,
        sandbox_id=_spec().sandbox_id,
        container_id=_CONTAINER,
        on_absent=lambda _container_name: None,
    )


def _restore_newer(supervisor: SharedChatSessionSupervisor) -> None:
    supervisor.register_manifest(
        replace(_spec(), generation=_spec().generation + 1),
        _members(),
        restore=CheckpointRestore(
            checkpoint_id="c" * 32,
            object_key="cloud-agent/sandbox/v2/checkpoint.oci.tar",
            sha256="d" * 64,
            size_bytes=1,
            base_image=f"registry.example.com/sandbox@sha256:{'e' * 64}",
            format_version=1,
        ),
    )


@pytest.mark.parametrize(
    ("remove", "present"),
    [
        pytest.param(_delete, True, id="deleted"),
        pytest.param(_delete_absent, False, id="deleted-once-absent"),
        pytest.param(_restore_newer, True, id="replaced-by-a-restore"),
    ],
)
def test_an_owed_checkpoint_goes_with_its_sandboxs_container(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    remove: Callable[[SharedChatSessionSupervisor], None],
    present: bool,
) -> None:
    """The control plane signs no upload for a sandbox that this host no longer holds."""
    docker = _RestoringDocker()
    stopped = _stopped_docker(_spec()).items[_spec().container_name]
    stopped = replace(stopped, started_at="2026-12-01T00:00:00Z")
    if present:
        docker.items[_spec().container_name] = stopped
    # Without a policy no checkpoint is taken.
    host = _host(tmp_path, docker, _Bucket())
    monkeypatch.setattr(host.controller, "restore_checkpoint", lambda *_args: "checkpoint-image")
    other = replace(_spec(), sandbox_id="asbx_other")
    for spec in (_spec(), other):
        assert host.checkpoints.owe(spec, stopped, (), start_seq=7)
    try:
        remove(host.supervisor)
    finally:
        host.close()

    assert host.checkpoints.owed(_spec(), stopped) is None
    assert not host.checkpoints.owed_unreadable(_spec().sandbox_id)
    assert host.checkpoints.owed(other, stopped) is not None
