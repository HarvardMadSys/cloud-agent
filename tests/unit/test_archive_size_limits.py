"""A workspace too large to archive never keeps its chat from going on."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.unit.test_sandbox_archives import (
    _CONTAINER_ID,
    _Manager,
    _spec as _baseline_spec,
    _Uploader,
)
from tests.unit.test_shared_session_supervisor import _members
from tests.unit.test_superseded_archive_lifecycle import (
    _BRIDGE,
    _NAMESPACE,
    _Bucket,
    _Docker,
    _spec,
)

from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_archives import SandboxArchiveService
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveS3Uploader
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager

_LIMIT = 64 * 1024
#: Zeros compress to almost nothing, random bytes not at all.
_COMPRESSIBLE = bytes(3 * _LIMIT)
_TOO_LARGE = {
    "uncompressed": bytes(4 * _LIMIT + 1),
    "compressed": os.urandom(2 * _LIMIT),
}


def _policy(revision: int = 1, *, limit: int = _LIMIT) -> dict[str, Any]:
    return SandboxArchivePolicy(
        enabled=True,
        region="us-east-1",
        kms_key_arn="arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789abc",
        expected_bucket_owner="123456789012",
        max_archive_bytes=limit,
        multipart_threshold_bytes=1024,
        checkpoints_enabled=False,
        revision=revision,
    ).as_dict()


def _controller(
    manager: Any, uploader: Callable[[SandboxArchivePolicy], Any]
) -> SandboxArchiveController:
    def service(config: SandboxArchivePolicy) -> SandboxArchiveService:
        return SandboxArchiveService(
            cast("ChatSandboxManager", manager),
            namespace=_NAMESPACE,
            uploader=cast("SandboxArchiveS3Uploader", uploader(config)),
            capture_slots=CaptureGate(1),
            retry_delay_s=0,
        )

    controller = SandboxArchiveController(manager, namespace=_NAMESPACE, service_factory=service)
    controller.start()
    return controller


def _host(
    docker: _Docker, bucket: _Bucket
) -> tuple[SharedChatSessionSupervisor, SandboxArchiveController]:
    controller = _controller(docker, bucket.uploader)
    supervisor = SharedChatSessionSupervisor(
        cast("ChatSandboxManager", docker), archive_policy=ControllerArchivePolicy(controller)
    )
    return supervisor, controller


def _running(workspace: bytes) -> _Docker:
    docker = _Docker()
    docker.workspace = workspace
    docker.items[_spec().container_name] = docker._inspection(_spec(), running=True)
    return docker


def _state(docker: _Docker) -> str:
    assert docker.marker is not None
    return json.loads(docker.marker)["state"]


def _start_again(supervisor: SharedChatSessionSupervisor) -> None:
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )
    assert lease.token


def test_a_workspace_over_the_limit_only_before_compression_is_archived() -> None:
    docker, bucket = _running(_COMPRESSIBLE), _Bucket()
    supervisor, controller = _host(docker, bucket)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    supervisor.stop_if_idle("athr_source", generation=1)

    [key] = bucket.keys("final")
    assert len(bucket.objects[key]) < _LIMIT
    assert _state(docker) == "uploaded"
    _start_again(supervisor)


@pytest.mark.parametrize("size", _TOO_LARGE)
def test_a_workspace_too_large_to_archive_is_skipped_and_its_chat_goes_on(
    size: str, caplog: pytest.LogCaptureFixture
) -> None:
    docker, bucket = _running(_TOO_LARGE[size]), _Bucket()
    supervisor, controller = _host(docker, bucket)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    supervisor.stop_if_idle("athr_source", generation=1)

    assert _state(docker) == "skipped"
    assert bucket.objects == {}
    assert docker.items[_spec().container_name].networks == ()
    [skipped] = [
        record.__dict__
        for record in caplog.records
        if record.__dict__.get("event") == "sandbox_final_archive_skipped"
    ]
    assert "too large to archive" in skipped["message"]
    assert skipped["sandbox_id"] == _spec().sandbox_id
    assert (skipped["reason"], skipped["max_archive_bytes"]) == ("too_large", _LIMIT)

    # Nothing is owed: the workspace is not exported again.
    exported = list(docker.exports)
    supervisor.reconcile()
    assert docker.exports == exported

    # An administrator can delete the sandbox, the owner can open it, and a turn can start it.
    supervisor.begin_archive(
        "athr_source", request_id="req-1", generation=1, container_id="container-shared"
    )
    supervisor.abort_archive(_spec(), request_id="req-1", container_id="container-shared")
    token, _descriptor = supervisor.operation_opened("athr_source", start_seq=7)
    supervisor.operation_closed("athr_source", token)
    _start_again(supervisor)


@pytest.mark.parametrize(
    ("workspace", "state"),
    [
        pytest.param(_COMPRESSIBLE, "uploaded", id="fits-once-compressed"),
        pytest.param(_TOO_LARGE["uncompressed"], "skipped", id="too-large"),
    ],
)
def test_a_final_an_earlier_process_left_pending_ends_at_the_next_start(
    workspace: bytes, state: str
) -> None:
    """The marker pins the policy it was written under, whatever the limit is now."""
    docker, bucket = _running(workspace), _Bucket()
    earlier = _controller(docker, bucket.uploader)
    earlier.apply(_policy())
    earlier.prepare_final(_spec(), docker.items[_spec().container_name])
    docker.stop(_spec(), release_networks=False)
    earlier.close()
    assert _state(docker) == "pending"
    assert docker.items[_spec().container_name].networks == (_BRIDGE,)

    supervisor, controller = _host(docker, bucket)
    controller.apply(_policy(2, limit=16 * _LIMIT))
    supervisor.reconcile()

    assert _state(docker) == state
    supervisor.register_manifest(_spec(), _members())
    _start_again(supervisor)


class _Checkout(_Manager):
    """A prepared new chat whose workspace tar is ``workspace``."""

    def __init__(self, workspace: bytes) -> None:
        super().__init__(_baseline_spec(), running=True)
        self.payloads["/workspace"] = workspace

    def capture(self, controller: SandboxArchiveController) -> dict[str, object]:
        return controller.capture_initial(
            RetainedChatBackend(cast("ChatSandboxManager", self), _baseline_spec()),
            expected_container_id=_CONTAINER_ID,
            preparation_id="ajob_initial",
            base_sha="b" * 40,
        )


@pytest.mark.parametrize("size", _TOO_LARGE)
def test_a_new_chat_too_large_to_archive_takes_its_first_prompt_without_one(
    size: str, caplog: pytest.LogCaptureFixture
) -> None:
    checkout, uploaders = _Checkout(_TOO_LARGE[size]), []

    def uploader(config: SandboxArchivePolicy) -> _Uploader:
        uploaders.append(_Uploader(config))
        return uploaders[-1]

    controller = _controller(checkout, uploader)
    controller.apply(_policy())

    assert checkout.capture(controller) == {"enabled": True, "stored": False, "upload": "skipped"}

    assert checkout.marker is None
    assert [each.calls for each in uploaders] == [[]]
    [skipped] = [
        record.__dict__
        for record in caplog.records
        if record.__dict__.get("event") == "sandbox_initial_archive_skipped"
    ]
    assert (skipped["reason"], skipped["max_archive_bytes"]) == ("too_large", _LIMIT)


def test_a_marked_workspace_that_outgrew_the_limit_is_not_taken_for_a_skipped_one() -> None:
    """Its marker says an archive was prepared, so only that archive's bytes may answer."""
    checkout = _Checkout(_COMPRESSIBLE)
    controller = _controller(
        checkout, lambda config: _Uploader(config, outcomes=[RuntimeError("lost")] * 3)
    )
    controller.apply(_policy())
    with pytest.raises(Exception, match="could not be stored"):
        checkout.capture(controller)
    assert checkout.marker is not None

    checkout.payloads["/workspace"] = _TOO_LARGE["uncompressed"]
    with pytest.raises(ArchiveExportTooLarge):
        checkout.capture(controller)
