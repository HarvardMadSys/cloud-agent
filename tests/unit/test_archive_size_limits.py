"""A workspace too large to archive never keeps its chat from going on."""

from __future__ import annotations

import errno
import io
import json
import logging
import os
import tempfile
import time
from types import SimpleNamespace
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

from cloud_agent_host import sandbox_manager
from cloud_agent_host.archive import sandbox_archives
from cloud_agent_host.archive.final_space_waits import NO_SPACE_RETRY_GROWTH_BYTES
from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_archives import (
    SCRATCH_DISK_RESERVE_BYTES,
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.sandbox_incidents import SandboxIncidents
from cloud_agent_host.session_lifecycle import SessionBusy, conflict_refusal
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy
from cloud_agent_shared.sandbox_incidents import (
    KINDS_SHOWN_IN_NEXT_TURN,
    KINDS_SHOWN_TO_USER,
    SandboxIncident,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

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
    manager: Any,
    uploader: Callable[[SandboxArchivePolicy], Any],
    *,
    clock: Callable[[], float] = time.monotonic,
    incidents: SandboxIncidents | None = None,
) -> SandboxArchiveController:
    def service(config: SandboxArchivePolicy) -> SandboxArchiveService:
        return SandboxArchiveService(
            cast("ChatSandboxManager", manager),
            namespace=_NAMESPACE,
            uploader=cast("SandboxArchiveS3Uploader", uploader(config)),
            capture_slots=CaptureGate(1),
            retry_delay_s=0,
            clock=clock,
        )

    controller = SandboxArchiveController(
        manager,
        namespace=_NAMESPACE,
        service_factory=service,
        on_unarchived=None if incidents is None else incidents.observe_unarchived,
        clock=clock,
    )
    controller.start()
    return controller


def _host(
    docker: _Docker, bucket: _Bucket, **options: Any
) -> tuple[SharedChatSessionSupervisor, SandboxArchiveController]:
    controller = _controller(docker, bucket.uploader, **options)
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


def _incidents(clock: Callable[[], float] = lambda: 1_000.0) -> SandboxIncidents:
    return SandboxIncidents(read_journals=lambda *_args: None, clock=clock)


def _reported(incidents: SandboxIncidents, sandbox_id: str) -> list[tuple[str, dict[str, Any]]]:
    """What the next heartbeat carries, in rows the control plane accepts."""
    rows = incidents.outbox.pending(sandbox_id)
    assert all(SandboxIncident.model_validate(row).is_valid() for row in rows)
    assert {row["scope"] for row in rows} <= {"sandbox"}
    return [(row["kind"], row["details"]) for row in rows]


def _assert_reported(
    incidents: SandboxIncidents, sandbox_id: str, kind: str = "archive_too_large"
) -> None:
    assert _reported(incidents, sandbox_id) == [(kind, {"limit": _LIMIT})]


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
    docker, bucket, incidents = _running(_TOO_LARGE[size]), _Bucket(), _incidents()
    supervisor, controller = _host(docker, bucket, incidents=incidents)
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
    _assert_reported(incidents, _spec().sandbox_id)

    # Nothing is owed: the workspace is not exported again.
    exported = list(docker.exports)
    supervisor.reconcile()
    assert docker.exports == exported

    # A deletion is admitted, the owner can open the workspace, and a turn can start it.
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


@pytest.mark.parametrize(
    "free",
    [
        pytest.param(0, id="no-room"),
        pytest.param(SCRATCH_DISK_RESERVE_BYTES + 1024, id="too-little-room"),
    ],
)
def test_a_final_the_disk_has_no_room_for_is_stored_once_there_is_space(
    monkeypatch: pytest.MonkeyPatch, free: int
) -> None:
    """The workspace is an ordinary one: only the disk was full."""
    disk = SimpleNamespace(free=free)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    docker, bucket, incidents = _running(os.urandom(_LIMIT // 2)), _Bucket(), _incidents()
    supervisor, controller = _host(docker, bucket, incidents=incidents)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)
    supervisor.reconcile()
    assert _state(docker) == "pending"
    room = max(0, free - SCRATCH_DISK_RESERVE_BYTES) // 2
    assert _reported(incidents, _spec().sandbox_id) == [("archive_no_space", {"limit": room})]

    disk.free = 100 * SCRATCH_DISK_RESERVE_BYTES
    supervisor.reconcile()

    assert _state(docker) == "uploaded"
    assert len(bucket.keys("final")) == 1
    _start_again(supervisor)


def _full_scratch(monkeypatch: pytest.MonkeyPatch, prefix: str, number: int) -> None:
    """The disk fills up while the scratch file ``prefix`` is written, whatever was free before."""
    real = tempfile.TemporaryFile

    class Full(io.BytesIO):
        def write(self, _chunk: Any, /) -> int:
            raise OSError(number, os.strerror(number))

    def opened(*args: Any, **kwargs: Any) -> Any:
        return Full() if kwargs.get("prefix") == prefix else real(*args, **kwargs)

    monkeypatch.setattr(tempfile, "TemporaryFile", opened)


def _docker_finds_no_space(*_args: Any, **_kwargs: Any) -> int:
    raise SandboxError("chat sandbox archive export failed") from OSError(errno.ENOSPC, "full")


@pytest.mark.parametrize("how", ["measured", "spooling", "quota", "bundling", "docker"])
def test_builds_a_full_disk_has_no_room_for_are_spaced_out(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, how: str
) -> None:
    """A build fills the disk to its reserve while it runs, and other recoveries wait for it."""
    time_now = SimpleNamespace(s=0)
    docker, incidents = _running(os.urandom(_LIMIT // 2)), _incidents(lambda: float(time_now.s))
    # A quota, or what others write meanwhile, can end a build that had enough space at its start.
    disk = SimpleNamespace(free=100 * SCRATCH_DISK_RESERVE_BYTES)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    if how == "measured":
        disk.free = SCRATCH_DISK_RESERVE_BYTES + 1024
    elif how == "docker":
        monkeypatch.setattr(docker, "export_archive", _docker_finds_no_space)
    else:
        prefix = "sandbox-final-archive-" if how == "bundling" else "sandbox-archive-"
        _full_scratch(monkeypatch, prefix, errno.EDQUOT if how == "quota" else errno.ENOSPC)
    build = SandboxArchiveService.queue_final
    built_at: list[int] = []

    def building(service: SandboxArchiveService, *args: Any) -> Any:
        built_at.append(time_now.s)
        return build(service, *args)

    monkeypatch.setattr(SandboxArchiveService, "queue_final", building)
    supervisor, controller = _host(docker, _Bucket(), incidents=incidents, clock=lambda: time_now.s)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())
    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)

    # The control plane lists the host's sandboxes, which retries, much more often.
    for time_now.s in range(30, 3_990, 30):
        supervisor.reconcile()

    assert built_at == [0, 60, 360, 960, 1_560, 2_160, 2_760, 3_360, 3_960]
    # One row for the first, and then at most one an hour.
    assert [kind for kind, _details in _reported(incidents, _spec().sandbox_id)] == [
        "archive_no_space"
    ] * 2
    assert _state(docker) == "pending"
    # One line for each build, and none for a listing that builds nothing.
    logged = [record.event for record in caplog.records if record.levelno >= logging.WARNING]
    assert logged == ["sandbox_archive_no_space"] * len(built_at)


def test_no_archive_is_tried_again_while_a_try_that_takes_long_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    time_now = SimpleNamespace(s=0)
    docker = _running(os.urandom(_LIMIT // 2))
    container_id = docker.items[_spec().container_name].container_id
    monkeypatch.setattr(
        sandbox_archives.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0)
    )
    build = SandboxArchiveService.queue_final
    built_at: list[int] = []

    def building(service: SandboxArchiveService, *args: Any) -> Any:
        built_at.append(time_now.s)
        if len(built_at) > 1:
            time_now.s += 700
            assert controller.finals_waiting_for_space({container_id}) == {container_id}
        return build(service, *args)

    monkeypatch.setattr(SandboxArchiveService, "queue_final", building)
    supervisor, controller = _host(docker, _Bucket(), clock=lambda: time_now.s)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())
    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)

    while time_now.s < 5_000:
        time_now.s += 30
        supervisor.reconcile()

    # 5 minutes after the first of these has ended, and then 10 after each.
    assert built_at == [0, 60, 1_060, 2_360, 3_660, 4_960]


def test_an_idle_stop_logs_a_full_disk_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    disk = SimpleNamespace(free=0)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    docker = _running(os.urandom(_LIMIT // 2))
    supervisor, controller = _host(docker, _Bucket())
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())
    supervisor.state.groups[_spec().sandbox_id].idle_deadline = 0.0

    supervisor.sweep()

    assert _state(docker) == "pending"
    logged = [record.event for record in caplog.records if record.levelno >= logging.WARNING]
    assert logged == ["sandbox_archive_no_space"]


@pytest.mark.parametrize("asked_by", ["stop", "shutdown"])
def test_a_stop_that_is_asked_for_does_not_wait_for_the_next_try(
    monkeypatch: pytest.MonkeyPatch, asked_by: str
) -> None:
    disk = SimpleNamespace(free=0)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    docker, bucket = _running(os.urandom(_LIMIT // 2)), _Bucket()
    supervisor, controller = _host(docker, bucket, clock=lambda: 0.0)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())
    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)

    # Enough for this workspace, and not enough more for the next try to come before its time.
    disk.free = SCRATCH_DISK_RESERVE_BYTES + NO_SPACE_RETRY_GROWTH_BYTES // 2
    supervisor.reconcile()
    assert _state(docker) == "pending"
    if asked_by == "stop":
        supervisor.stop_if_idle("athr_source", generation=1)
    else:
        supervisor.stop_all_for_shutdown()

    assert _state(docker) == "uploaded"
    assert len(bucket.keys("final")) == 1
    container_id = docker.items[_spec().container_name].container_id
    assert controller.finals_waiting_for_space({container_id}) == frozenset()


@pytest.mark.parametrize("restarted", [False, True])
def test_a_refused_start_says_that_the_disk_is_full(
    monkeypatch: pytest.MonkeyPatch, restarted: bool
) -> None:
    disk = SimpleNamespace(free=0)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    docker, bucket = _running(os.urandom(_LIMIT // 2)), _Bucket()
    time_now = SimpleNamespace(s=0)
    supervisor, controller = _host(docker, bucket, clock=lambda: time_now.s)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())
    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)
    if restarted:
        supervisor, controller = _host(docker, bucket, clock=lambda: time_now.s)
        controller.apply(_policy())
        supervisor.start()

    with pytest.raises(SessionBusy) as refused:
        _start_again(supervisor)
    assert conflict_refusal(refused.value).code == "disk_full"

    disk.free = 100 * SCRATCH_DISK_RESERVE_BYTES
    time_now.s = 60
    supervisor.reconcile()
    _start_again(supervisor)


@pytest.mark.parametrize("prepared", [False, True])
def test_a_first_prompt_the_disk_has_no_room_for_fails_and_is_reported(
    monkeypatch: pytest.MonkeyPatch, prepared: bool
) -> None:
    checkout, incidents = _Checkout(b"workspace"), _incidents()
    controller = _controller(
        checkout,
        lambda config: _Uploader(config, outcomes=[RuntimeError("lost")] * 3),
        incidents=incidents,
    )
    controller.apply(_policy())
    if prepared:
        # An earlier try marked its archive and could not store it, so this one builds it again.
        with pytest.raises(SandboxError, match="could not be stored"):
            checkout.capture(controller)
        assert checkout.marker is not None
    monkeypatch.setattr(
        sandbox_archives.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0)
    )

    with pytest.raises(SandboxError, match="too little free space"):
        checkout.capture(controller)

    assert _reported(incidents, _baseline_spec().sandbox_id) == [("archive_no_space", {"limit": 0})]


class _SlowDocker(_Docker):
    """Docker whose first ``slow`` exports of a workspace use up all the time they may take."""

    def __init__(self, workspace: bytes, *, slow: int) -> None:
        super().__init__()
        self.workspace = workspace
        self.items[_spec().container_name] = self._inspection(_spec(), running=True)
        self.slow = slow
        self.now = 0.0

    def export_archive(self, spec, path, destination, *, deadline: float, **kwargs: Any) -> int:
        written = super().export_archive(spec, path, destination, deadline=deadline, **kwargs)
        if path == "/workspace" and self.slow:
            self.slow -= 1
            self.now = deadline
        return written


def _stop_slowly(docker: _SlowDocker, bucket: _Bucket) -> list[str]:
    """Stop the group, then reconcile it in a new process each time; the marker's states."""
    states = []
    for attempt in range(4):
        supervisor, controller = _host(docker, bucket, clock=lambda: docker.now)
        controller.apply(_policy())
        if attempt == 0:
            supervisor.register_manifest(_spec(), _members())
            with pytest.raises(SandboxError, match=r"timed out|not built"):
                supervisor.stop_if_idle("athr_source", generation=1)
        else:
            supervisor.reconcile()
        states.append(_state(docker))
    return states


@pytest.mark.parametrize(
    ("workspace", "slow", "states"),
    [
        pytest.param(
            _COMPRESSIBLE, 9, ["pending", "pending", "skipped", "skipped"], id="large-every-time"
        ),
        pytest.param(
            _COMPRESSIBLE, 2, ["pending", "pending", "uploaded", "uploaded"], id="large-twice"
        ),
        pytest.param(bytes(_LIMIT), 9, ["pending"] * 4, id="within-the-limit-every-time"),
    ],
)
def test_a_final_that_runs_out_of_time_is_skipped_only_if_large_and_after_three_builds(
    workspace: bytes, slow: int, states: list[str]
) -> None:
    """The count is in the marker: each build here is another process's."""
    docker, bucket = _SlowDocker(workspace, slow=slow), _Bucket()

    assert _stop_slowly(docker, bucket) == states
    assert len(bucket.keys("final")) == states.count("uploaded") // 2


def test_a_first_prompt_does_not_wait_for_a_large_workspace_to_be_built_again() -> None:
    now = 0.0

    class Slow(_Checkout):
        def export_archive(self, *args: Any, deadline: float | None = None, **kwargs: Any) -> int:
            nonlocal now
            written = super().export_archive(*args, deadline=deadline, **kwargs)
            assert deadline is not None
            now = deadline
            return written

    checkout = Slow(_COMPRESSIBLE)
    controller = _controller(checkout, _Uploader, clock=lambda: now)
    controller.apply(_policy())

    assert checkout.capture(controller) == {"enabled": True, "stored": False, "upload": "skipped"}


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
            marker_payload=self.marker,
        )


@pytest.mark.parametrize("size", _TOO_LARGE)
def test_a_new_chat_too_large_to_archive_takes_its_first_prompt_without_one(
    size: str, caplog: pytest.LogCaptureFixture
) -> None:
    checkout, uploaders, incidents = _Checkout(_TOO_LARGE[size]), [], _incidents()

    def uploader(config: SandboxArchivePolicy) -> _Uploader:
        uploaders.append(_Uploader(config))
        return uploaders[-1]

    controller = _controller(checkout, uploader, incidents=incidents)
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
    # Its sandbox goes on running, so its owner is told of no loss.
    _assert_reported(incidents, _baseline_spec().sandbox_id, "initial_archive_too_large")
    assert "initial_archive_too_large" not in KINDS_SHOWN_IN_NEXT_TURN | KINDS_SHOWN_TO_USER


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


def test_the_sandbox_manager_reports_what_its_archives_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_SANDBOX_ARCHIVE_STATE_DIR", str(tmp_path))
    docker, incidents = _running(_TOO_LARGE["uncompressed"]), _incidents()
    monkeypatch.setattr(
        docker,
        "backend",
        SimpleNamespace(docker_binary="docker", sandbox_namespace=_NAMESPACE),
        raising=False,
    )
    controller, _store = sandbox_manager._archive_parts(
        cast("ChatSandboxManager", docker), token="host-secret", incidents=incidents
    )
    controller.start()
    try:
        controller.apply(_policy())
        controller.prepare_final(_spec(), docker.items[_spec().container_name])
        stopped = docker.stop(_spec(), release_networks=False)
        controller.queue_final(_spec(), stopped, ())
    finally:
        controller.close()

    _assert_reported(incidents, _spec().sandbox_id)
