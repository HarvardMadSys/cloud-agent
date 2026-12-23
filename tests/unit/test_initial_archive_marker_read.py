"""The pre-prompt capture reads the initial marker while it freezes the writers.

The read saves one exec's time only by running beside the freeze. What must still hold: nothing is
captured before both have ended, a read that failed is treated as the capture failing, and a marker
the read did not see is never written over.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import (
    ArchiveController,
    SharedSupervisor,
    deliver_archive_policy,
)
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_agent_sandbox_manager import _identity
from tests.unit.test_sandbox_initial_uploads import _fake_s3, _policy
from tests.unit.test_shared_session_supervisor import _members, _spec

from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_OTHER = b"another capture's marker"


class _Guest(StandInManager):
    """Records when each step ends, and keeps a marker as the guest's write program does."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0
        #: Called inside the freeze, and inside each marker read with its number.
        self.during_freeze: Callable[[], object] = lambda: None
        self.during_read: Callable[[int], object] = lambda _number: None

    def freeze_shared_writers(self, *args: Any, **kwargs: Any) -> str:
        self.during_freeze()
        return super().freeze_shared_writers(*args, **kwargs)

    def read_initial_archive_marker(self, *args: Any, **kwargs: Any) -> bytes | None:
        self.reads += 1
        marker = super().read_initial_archive_marker(*args, **kwargs)
        self.during_read(self.reads)
        self.events.append(("read",))
        return marker

    def export_archive(self, _spec: Any, path: str, destination: Any, **_kwargs: Any) -> int:
        self.events.append(("export", path))
        return destination.write(b"workspace")

    def write_initial_archive_marker(self, _spec: Any, payload: bytes, **_kwargs: Any) -> None:
        self.events.append(("write",))
        if self.initial_archive_marker not in (None, payload):
            raise SandboxError("a different marker already exists")
        self.initial_archive_marker = payload

    def steps(self) -> list[str]:
        return [event[0] for event in self.events if isinstance(event, tuple)]


class _Chat:
    """One leased new chat over ``guest``."""

    def __init__(self, guest: _Guest) -> None:
        self.guest = guest
        self.supervisor = hooked_supervisor(
            guest, prepare_final=lambda *_args: None, stopped=lambda *_args: None
        )
        self.token = self.supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:1",
            activation_generation=1,
            has_settled_context=True,
            manifest=_members(),
        ).token

    def capture(self, capture: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
        def record(*args: Any) -> dict[str, Any]:
            self.guest.events.append(("capture", args[-1]))
            return {"enabled": True, "stored": True}

        return self.supervisor.capture_initial_archive(
            "athr_source", self.token, capture=capture or record
        )

    @property
    def barrier_is_up(self) -> bool:
        return self.supervisor.state.members["athr_source"].life.exclusive is not None


def test_the_marker_is_read_beside_the_freeze_and_handed_to_the_capture() -> None:
    """Each waits here for the other, which one after another never ends."""
    guest = _Guest()
    guest.initial_archive_marker = _OTHER
    together = threading.Barrier(2, timeout=10)
    guest.during_freeze = together.wait
    guest.during_read = lambda _number: together.wait()

    _Chat(guest).capture()

    assert sorted(guest.steps()[:2]) == ["freeze", "read"]
    assert guest.steps()[2:] == ["capture", "thaw"]
    assert ("capture", _OTHER) in guest.events
    assert guest.reads == 1


@pytest.mark.parametrize("slow", ["freeze", "read"])
def test_nothing_is_captured_before_both_have_ended(slow: str) -> None:
    guest = _Guest()
    fast = "read" if slow == "freeze" else "freeze"

    def outlast_the_other() -> None:
        deadline = time.monotonic() + 10
        while fast not in guest.steps() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)

    if slow == "freeze":
        guest.during_freeze = outlast_the_other
    else:
        guest.during_read = lambda _number: outlast_the_other()

    _Chat(guest).capture()

    assert guest.steps() == [fast, slow, "capture", "thaw"]


def test_a_failed_freeze_is_raised_once_the_read_has_ended() -> None:
    guest = _Guest()

    def refuse() -> None:
        raise SandboxError("writer freeze failed")

    guest.during_freeze = refuse
    guest.during_read = lambda _number: time.sleep(0.1)
    chat = _Chat(guest)

    with pytest.raises(SandboxError, match="writer freeze failed"):
        chat.capture()

    assert guest.steps() == ["read"]
    assert not chat.barrier_is_up


def _fail_reads(guest: _Guest, *numbers: int) -> None:
    def during(number: int) -> None:
        if number in numbers:
            raise SandboxError(f"read {number} failed")

    guest.during_read = during


def test_a_failed_read_captures_nothing_and_resumes_the_writers_of_an_unmarked_sandbox() -> None:
    guest = _Guest()
    _fail_reads(guest, 1)
    chat = _Chat(guest)

    with pytest.raises(SandboxError, match="read 1 failed"):
        chat.capture()

    # The second read proves that no initial object was prepared.
    assert guest.steps() == ["freeze", "read", "thaw"]
    assert guest.stop_count == 0
    assert not chat.barrier_is_up


@pytest.mark.parametrize("marker", [None, _OTHER], ids=["unreadable", "marked"])
def test_a_failed_read_keeps_the_writers_frozen_unless_no_marker_is_proved(
    marker: bytes | None,
) -> None:
    guest = _Guest()
    guest.initial_archive_marker = marker
    _fail_reads(guest, *((1, 2) if marker is None else (1,)))
    chat = _Chat(guest)

    with pytest.raises(SandboxError, match="read 1 failed"):
        chat.capture()

    assert "capture" not in guest.steps()
    assert "thaw" not in guest.steps()
    assert guest.stop_count > 0
    assert chat.supervisor.status("athr_source").running is False


def test_a_host_out_of_threads_freezes_then_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    guest = _Guest()
    chat = _Chat(guest)

    def refuse(_thread: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    chat.capture()

    assert guest.steps() == ["freeze", "read", "capture", "thaw"]


def _controller(
    guest: _Guest, monkeypatch: pytest.MonkeyPatch, state_dir: Path
) -> SandboxArchiveController:
    _fake_s3(monkeypatch)
    controller = SandboxArchiveController(
        guest,  # type: ignore[arg-type]
        namespace="test",
        initial_upload_dir=state_dir,
    )
    controller.start()
    controller.apply(_policy())
    return controller


def _stored_by(controller: SandboxArchiveController) -> Callable[..., dict[str, Any]]:
    """The capture the archive route runs."""

    def capture(backend: Any, _spec: Any, _members: Any, marker: bytes | None) -> dict[str, Any]:
        return controller.capture_initial(
            backend,
            expected_container_id="container-shared",
            preparation_id="ajob_initial",
            base_sha="b" * 40,
            marker_payload=marker,
        )

    return capture


def test_a_capture_reads_once_and_marks_the_sandbox_before_its_writers_resume(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    guest = _Guest()
    controller = _controller(guest, monkeypatch, tmp_path)
    try:
        receipt = _Chat(guest).capture(_stored_by(controller))
    finally:
        controller.close()

    assert receipt["upload"] == "pending"
    assert sorted(guest.steps()[:2]) == ["freeze", "read"]
    assert guest.steps()[2:] == ["export", "write", "thaw"]
    assert guest.initial_archive_marker is not None


def test_a_marker_the_read_did_not_see_is_kept_and_its_writers_stay_frozen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nothing writes one under the barrier. If something did, the write itself still refuses."""
    guest = _Guest()
    chat = _Chat(guest)
    export = guest.export_archive

    def marked_meanwhile(*args: Any, **kwargs: Any) -> int:
        guest.initial_archive_marker = _OTHER
        return export(*args, **kwargs)

    guest.export_archive = marked_meanwhile  # type: ignore[method-assign]
    controller = _controller(guest, monkeypatch, tmp_path)
    try:
        with pytest.raises(SandboxError, match="a different marker already exists"):
            chat.capture(_stored_by(controller))
    finally:
        controller.close()

    assert guest.initial_archive_marker == _OTHER
    assert "thaw" not in guest.steps()
    assert chat.supervisor.status("athr_source").running is False


class _RecordingArchive(ArchiveController):
    def __init__(self) -> None:
        super().__init__([])
        self.markers: list[bytes | None] = []

    def capture_initial(self, _backend: Any, **kwargs: Any) -> dict[str, object]:
        self.markers.append(kwargs["marker_payload"])
        return {"enabled": True, "stored": True}

    probe_initial = capture_initial


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["archive-initial", "archive-initial/status"])
async def test_the_routes_hand_the_marker_over(path: str) -> None:
    archive = _RecordingArchive()
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    supervisor.capture_initial_archive = (  # type: ignore[attr-defined]
        lambda *_args, capture, **_kwargs: capture(None, None, (), _OTHER)
    )
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    body = {**_identity(), "token": "lease-token", "preparation_id": "ajob_initial"}
    if path == "archive-initial":
        body["base_sha"] = "a" * 40
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        await deliver_archive_policy(client, "sandbox-manager-secret")
        response = await client.post(
            f"/shared-sandboxes/athr_source/{path}",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json=body,
        )

    assert response.status_code == 200
    assert archive.markers == [_OTHER]
