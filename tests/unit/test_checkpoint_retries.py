"""A stop's checkpoint that a passing fault kept from being stored: tried again, within limits."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.unit.test_killed_manager_checkpoint import _START_SEQ, _Node
from tests.unit.test_superseded_archive_lifecycle import (
    _POLICY,
    _Host,
    _idle_stop_after_files,
    _spec,
)

from cloud_agent_host.archive.checkpoint_retries import (
    CHECKPOINT_RETRY_DELAYS_S,
    MAX_CHECKPOINT_RECOVERIES,
    checkpoint_fault_passes,
)
from cloud_agent_host.archive.sandbox_archive_presigned import (
    ArchiveSigningError,
    S3ArchiveError,
    S3ArchiveUnreachable,
)
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveDeadlineExceeded,
    SandboxArchiveUploadError,
)
from cloud_agent_host.archive.sandbox_archives import (
    CHECKPOINT_UPLOAD_RETRY_WINDOW_S,
    ArchiveNoSpace,
    CaptureSlotTimeout,
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveS3Uploader

#: Uploads one try makes, at most, before its sandbox waits.
_UPLOADS = 3
_FIRST_DELAY_S, _SECOND_DELAY_S = CHECKPOINT_RETRY_DELAYS_S


def _restarting() -> Exception:
    return ArchiveSigningError("the control plane could not be reached (HTTP 502)")


class _Outage:
    """Refuses the next ``left`` uploads of a checkpoint, and counts them all."""

    def __init__(self, node: _Node, monkeypatch: pytest.MonkeyPatch, *, left: int) -> None:
        self.left = left
        self.uploads = 0
        self._began = node.bucket.began
        monkeypatch.setattr(node.bucket, "began", self.began)

    def began(self, phase: str, retry: RunningRetry | None = None) -> None:
        if phase == "checkpoint":
            self.uploads += 1
            if self.left:
                self.left -= 1
                raise _restarting()
        self._began(phase, retry)


def _reconcile(host: _Host, *, after_s: float = 0.0) -> None:
    host.now[0] += after_s
    host.supervisor.reconcile()
    host.drain_recovery()


def _owed(node: _Node, host: _Host) -> Any:
    return host.checkpoints.owed(_spec(), node.docker.items[_spec().container_name])


def _failures(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        cast("Any", record).error_type
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_checkpoint_failed"
    ]


def test_a_short_fault_costs_a_stop_only_another_upload(tmp_path, monkeypatch, caplog) -> None:
    node = _Node(tmp_path)
    outage = _Outage(node, monkeypatch, left=_UPLOADS - 1)
    host = node.manager()

    _idle_stop_after_files(host, _spec())

    assert (node.checkpoints(), outage.uploads) == (1, _UPLOADS)
    assert _owed(node, host) is None
    assert _failures(caplog) == []


def test_a_longer_fault_leaves_the_checkpoint_to_the_same_manager(
    tmp_path, monkeypatch, caplog
) -> None:
    node = _Node(tmp_path)
    outage = _Outage(node, monkeypatch, left=_UPLOADS)
    host = node.manager()
    _idle_stop_after_files(host, _spec())
    assert (node.state(), node.checkpoints()) == ("uploaded", 0)

    _reconcile(host, after_s=_FIRST_DELAY_S - 1)
    assert outage.uploads == _UPLOADS
    _reconcile(host, after_s=1)

    assert node.checkpoints() == 1
    receipt = host.checkpoints.latest(_spec().sandbox_id)
    assert receipt is not None
    # What the control plane compares before it moves the chats to another host.
    assert receipt.start_seq == _START_SEQ
    assert [(member.thread_id, member.last_settled_job_id) for member in receipt.members] == [
        ("athr_peer", "ajob_peer"),
        ("athr_source", "ajob_source"),
    ]
    assert _failures(caplog) == []
    _reconcile(host, after_s=_SECOND_DELAY_S)
    assert (node.checkpoints(), outage.uploads) == (1, _UPLOADS + 1)
    assert node.images.images == {}


def test_a_fault_that_stays_ends_the_debt(tmp_path, monkeypatch, caplog) -> None:
    node = _Node(tmp_path)
    outage = _Outage(node, monkeypatch, left=10**6)
    host = node.manager()
    _idle_stop_after_files(host, _spec())
    for delay in (*CHECKPOINT_RETRY_DELAYS_S, *CHECKPOINT_RETRY_DELAYS_S):
        _reconcile(host, after_s=delay)

    assert outage.uploads == _UPLOADS * (1 + MAX_CHECKPOINT_RECOVERIES)
    assert _failures(caplog) == ["ArchiveSigningError"]
    assert _owed(node, host) is None
    node.restart()
    assert outage.uploads == _UPLOADS * (1 + MAX_CHECKPOINT_RECOVERIES)
    assert node.images.images == {}


def test_the_next_manager_takes_a_delayed_checkpoint_at_once(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)
    _Outage(node, monkeypatch, left=_UPLOADS)
    _idle_stop_after_files(node.manager(), _spec())

    node.restart()

    assert node.checkpoints() == 1


def test_a_manager_that_ends_leaves_a_delayed_checkpoint_to_the_next(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)
    _Outage(node, monkeypatch, left=_UPLOADS)
    host = node.manager()
    _idle_stop_after_files(host, _spec())
    host.controller.leave_checkpoints()

    _reconcile(host, after_s=_FIRST_DELAY_S)
    assert node.checkpoints() == 0
    owed = _owed(node, host)
    assert owed is not None and owed.recoveries == 0

    node.restart()
    assert node.checkpoints() == 1


def test_a_chat_opens_while_its_checkpoint_waits_and_owes_it_no_more(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)
    outage = _Outage(node, monkeypatch, left=_UPLOADS)
    host = node.manager()
    _idle_stop_after_files(host, _spec())

    host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ + 1)
    _reconcile(host, after_s=_FIRST_DELAY_S)

    assert node.docker.items[_spec().container_name].running
    assert (node.checkpoints(), outage.uploads) == (0, _UPLOADS)


class _SlowUploader:
    """Fails every upload of a checkpoint after ``upload_s`` seconds."""

    def __init__(self, now: list[float], *, upload_s: float) -> None:
        self.now = now
        self.upload_s = upload_s
        self.bodies: list[bytes] = []
        self.config = _POLICY

    def upload_checkpoint(self, *, body: Any, **_checkpoint: Any) -> None:
        self.bodies.append(body.read())
        self.now[0] += self.upload_s
        raise S3ArchiveUnreachable("the connection broke off")


@pytest.mark.parametrize(
    ("upload_s", "time_left_s", "uploads"),
    [
        (0.0, 720.0, 3),
        # The second upload begins within the window and is the last.
        (CHECKPOINT_UPLOAD_RETRY_WINDOW_S, 720.0, 2),
        (10.0, 10.5, 1),
    ],
)
def test_uploading_again_keeps_the_hosts_capture_slot_for_a_limited_time(
    upload_s: float, time_left_s: float, uploads: int
) -> None:
    now = [0.0]
    uploader = _SlowUploader(now, upload_s=upload_s)
    service = SandboxArchiveService(
        cast("Any", None),
        namespace="pool-east",
        uploader=cast("SandboxArchiveS3Uploader", uploader),
        capture_slots=CaptureGate(1),
        clock=lambda: now[0],
        sleep=lambda delay: now.__setitem__(0, now[0] + delay),
    )

    with pytest.raises(S3ArchiveUnreachable):
        service._store_checkpoint(body=io.BytesIO(b"image"), deadline=time_left_s)

    assert uploader.bodies == [b"image"] * uploads
    assert now[0] <= CHECKPOINT_UPLOAD_RETRY_WINDOW_S + 2 * upload_s


@pytest.mark.parametrize(
    ("error", "passes"),
    [
        (_restarting(), True),
        (ArchiveSigningError("restarting", status=503), True),
        (ArchiveSigningError("too many requests", status=429), True),
        (ArchiveSigningError("not this host's sandbox", status=403), False),
        (S3ArchiveError("the upload", 503, "SlowDown", ""), True),
        (S3ArchiveError("the completion", 200, "InternalError", ""), True),
        (S3ArchiveError("the completion", 409, "ConditionalRequestConflict", ""), True),
        (S3ArchiveError("the upload", 403, "AccessDenied", ""), False),
        (S3ArchiveUnreachable("the connection broke off"), True),
        (ArchiveNoSpace(1, free_bytes=1), True),
        (CaptureSlotTimeout("timed out"), True),
        (ArchiveExportTooLarge("too large"), False),
        (SandboxArchiveUploadError("does not match"), False),
        (SandboxArchiveDeadlineExceeded("no time left"), False),
        (SandboxError("docker commit failed"), False),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else str(value),
)
def test_which_faults_may_pass(error: Exception, passes: bool) -> None:
    assert checkpoint_fault_passes(error) is passes
