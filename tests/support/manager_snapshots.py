"""A Sandbox Manager app whose snapshot work is a stand-in, and what a runner asks of it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tests.support.manager_wire import TOKEN
from tests.support.sandbox_manager_stand_ins import ArchiveController, SharedSupervisor

from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import ChatSandboxStatus
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.environment.environment_run import environment_run_spec
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy

if TYPE_CHECKING:
    import pytest
    from fastapi import FastAPI

OWNER = "a" * 64
SAVED = "b" * 32
#: A snapshot whose stored object this host cannot delete.
KEPT = "c" * 32
LOCAL = "d" * 32

#: A receipt as ``SandboxCheckpointCapture.capture_environment`` builds it.
RECEIPT = {
    "snapshot_id": SAVED,
    "object_key": f"cloud-agent/sandbox/env/v1/{OWNER}/{SAVED}.oci.tar",
    "version_id": None,
    "sha256": "e" * 64,
    "size_bytes": 7_000_000_000,
    "new_layer_bytes": 45,
    "base_image": f"registry.example/sandbox@sha256:{'f' * 64}",
    "durations_ms": {"commit": 7, "upload": 9},
}

CAPTURE = {
    "run_id": "run-1",
    "lease_generation": 3,
    "container_id": "container-1",
    "sandbox_image_digest": None,
    "owner": OWNER,
    "snapshot_id": SAVED,
}

DELETIONS = [
    {"snapshot_id": SAVED, "owner": OWNER, "object_key": "key-1", "version_id": "version-1"},
    {"snapshot_id": KEPT, "owner": OWNER, "object_key": "key-2", "version_id": None},
    {"snapshot_id": LOCAL, "owner": OWNER, "object_key": None, "version_id": None},
]


class SnapshotController(ArchiveController):
    """An archive controller whose snapshot work succeeds until it is given a ``failure``."""

    def __init__(self) -> None:
        super().__init__([])
        self.failure: Exception | None = None
        self.captures = 0
        self.dropped: list[str] = []

    def _work(self) -> None:
        if self.failure is not None:
            raise self.failure

    def capture_environment_snapshot(self, _spec, _inspection, *, owner, snapshot_id):
        self._work()
        self.captures += 1
        return dict(RECEIPT)

    def environment_snapshot_images(self) -> list[str]:
        self._work()
        return [SAVED, LOCAL]

    def remove_environment_snapshot_image(self, _owner: str, snapshot_id: str) -> None:
        self.dropped.append(snapshot_id)

    def delete_environment_snapshot(self, *, owner, snapshot_id, key, version_id) -> None:
        if snapshot_id == KEPT:
            raise SandboxError("the bucket refused")


def snapshot_manager(
    controller: SnapshotController,
    monkeypatch: pytest.MonkeyPatch,
    *,
    supervisor: type[SharedSupervisor] = SharedSupervisor,
) -> FastAPI:
    """The app of a manager with ``controller``, which holds the stopped container of ``run-1``."""
    spec = environment_run_spec("run-1", 3, None)

    def inspect(_manager: ChatSandboxManager, name: str, **_: Any) -> ChatSandboxInspection:
        return ChatSandboxInspection(
            container_id="container-1",
            name=name,
            status=ChatSandboxStatus.STOPPED,
            running=False,
            image="img",
            labels=spec.docker_labels(),
            mounts=(),
            networks=(),
        )

    monkeypatch.setattr(ChatSandboxManager, "inspect", inspect)
    return create_app(
        backend=ContainerBackend(image="img"),
        token=TOKEN,
        shared_session_supervisor=supervisor(  # type: ignore[arg-type]
            archive_policy=ControllerArchivePolicy(controller)  # type: ignore[arg-type]
        ),
        sandbox_archive_controller=controller,  # type: ignore[arg-type]
    )
