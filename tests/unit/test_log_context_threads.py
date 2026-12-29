"""Which ids the host's own threads take along, and which they leave behind."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest
from tests.support.log_ids import ids_now

from cloud_agent_host.archive import (
    deletion_upload,
    sandbox_archive_ranges,
    sandbox_archive_s3,
    sandbox_deletion_backup,
)
from cloud_agent_host.bounded_output import OutputPump
from cloud_agent_host.container.chat_sandbox_writers import side_by_side
from cloud_agent_host.container.run_beside import run_beside
from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_host.launch.side_steps import SideSteps
from cloud_agent_host.member_setup import first_launch_warmup
from cloud_agent_host.network.chat_sandbox_network import ChatSandboxNetwork
from cloud_agent_host.observe import guest_observer_warmup
from cloud_agent_host.runtimes.acp.session import AcpSession
from cloud_agent_host.runtimes.claude.session import ClaudeCodeLiveSession
from cloud_agent_host.runtimes.pi.session import PiRpcSession
from cloud_agent_host.supervisor import workspace_history
from cloud_agent_host.supervisor.final_archive_worker import FinalArchiveWorker
from cloud_agent_host.supervisor.group_environment import GroupEnvironmentPreparation
from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
from cloud_agent_host.supervisor.shared_session_recovery import SharedSessionRecovery
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_host.terminal_session import _TerminalSession
from cloud_agent_shared.log_context import LogIds, bind

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_WAIT_S = 10.0
_TURN = LogIds(job_id="ajob_1", attempt_id=3, thread_id="athr_1", sandbox_id="asbx_1")
_CHAT = LogIds(thread_id="athr_1", sandbox_id="asbx_1")
_SANDBOX = LogIds(sandbox_id="asbx_1")
_SPEC: Any = SimpleNamespace(
    sandbox_id="asbx_1", thread_id="athr_origin", container_name="c", generation=1
)


class _Seen:
    """The ids that lines on other threads than the test's get. Called where one could be logged."""

    def __init__(self) -> None:
        self.ids: list[dict[str, Any]] = []
        self._called = threading.Event()
        self._thread = threading.current_thread()

    def __call__(self, *_args: object, **_kwargs: object) -> None:
        if threading.current_thread() is not self._thread:
            self.ids.append(ids_now())
            self._called.set()

    def wait(self) -> list[dict[str, Any]]:
        assert self._called.wait(_WAIT_S), "nothing ran on another thread"
        return self.ids


@pytest.fixture
def seen() -> _Seen:
    return _Seen()


def _beside(seen: _Seen) -> None:
    run_beside(seen, lambda: None, name="beside")


def _side_step(seen: _Seen) -> None:
    with SideSteps() as steps:
        steps.start(seen)


def _writers(seen: _Seen) -> None:
    together = threading.Barrier(2)

    def call() -> None:
        together.wait(_WAIT_S)
        seen()

    assert side_by_side([call, call]) == [None, None]


def _network(seen: _Seen) -> None:
    network: Any = SimpleNamespace(_ensure_group_network=seen)
    with ChatSandboxNetwork.prepared_beside(network, _SPEC):
        pass


def _shutdown_stop(seen: _Seen) -> None:
    controller: Any = SimpleNamespace(
        stop_if_idle=seen, _shutdown_finals=SimpleNamespace(append=None)
    )
    assert GroupLifecycleController._stop_at_once(controller, [("athr_1", 1)]) == []


def _lease_fence(seen: _Seen) -> None:
    class Lock:
        def __enter__(self) -> None:
            seen()

        def __exit__(self, *_exc: object) -> None:
            """Hold nothing."""

    over: Any = SimpleNamespace(wait=lambda _seconds: False)
    GroupEnvironmentPreparation._start_lease_fence(
        SimpleNamespace(_state=SimpleNamespace(lock=Lock())),  # type: ignore[arg-type]
        SimpleNamespace(life=SimpleNamespace(generation=2)),  # type: ignore[arg-type]
        SimpleNamespace(lease_token=None),  # type: ignore[arg-type]
        generation=1,
        activation_owner=None,
        cancelled=threading.Event(),
        monitor_stop=over,
    ).join(_WAIT_S)


def _sent_parts(seen: _Seen) -> None:
    def stopped() -> bool:
        seen()
        return True

    checksums = deletion_upload.archive_checksums([b"body"], 4)[1]
    request: Any = SimpleNamespace(expires_in=60)
    assert (
        deletion_upload.send_parts(
            [b"body"], {1: request}, checksums, 4, deadline=time.monotonic() + 60, stopped=stopped
        )
        == {}
    )


def _uploaded_parts(seen: _Seen) -> None:
    def send(*_args: object, number: int, **_kwargs: object) -> dict[str, object]:
        seen()
        return {"PartNumber": number}

    uploader: Any = SimpleNamespace(
        config=SimpleNamespace(multipart_part_bytes=2),
        _check_deadline=lambda _deadline: None,
        _send_part=send,
    )
    source: Any = SimpleNamespace(read=bytes, require_end=lambda _size: None)
    parts = sandbox_archive_s3.SandboxArchiveS3Uploader._upload_parts(
        uploader,
        None,  # type: ignore[arg-type]
        key="key",
        upload_id="upload",
        source=source,
        checksums=["a", "b"],
        size=4,
        deadline=None,
    )
    assert parts == [{"PartNumber": 1}, {"PartNumber": 2}]


def _downloaded_ranges(seen: _Seen, tmp_path: Path) -> None:
    body = b"the archive"

    def get_range(**_asked: object) -> dict[str, Any]:
        seen()
        raise sandbox_archive_ranges.RangeMismatch("not this object")

    with (tmp_path / "ranges").open("wb") as output, pytest.raises(Exception, match="not this"):
        sandbox_archive_ranges.download_ranges(
            get_range,
            fd=output.fileno(),
            size=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            pinned=True,
            check_deadline=lambda: None,
            what="archive",
        )


def _deletion_digest(seen: _Seen, tmp_path: Path) -> None:
    def digest(*_args: object) -> tuple[str, int]:
        seen()
        return "digest", 0

    manager = SimpleNamespace(export_stopped_archive=lambda *_args, **_kwargs: {})
    service: Any = SimpleNamespace(
        _digest=digest,
        _go_on_exporting=lambda *_args: None,
        _max_bytes=0,
        _supervisor=SimpleNamespace(backend=lambda _thread_id: SimpleNamespace(manager=manager)),
    )
    identity: Any = SimpleNamespace(
        thread_id="athr_1", expected_container_id="container", request_id="request"
    )
    sandbox_deletion_backup.SandboxDeletionBackupService._export(
        service, identity, _SPEC, tmp_path / "rootfs"
    )


@pytest.mark.parametrize(
    "work",
    [
        _beside,
        _side_step,
        _writers,
        _network,
        _shutdown_stop,
        _lease_fence,
        _sent_parts,
        _uploaded_parts,
        _downloaded_ranges,
        _deletion_digest,
    ],
)
def test_a_thread_that_ends_before_its_caller_takes_the_ids_along(
    seen: _Seen, tmp_path: Path, work: Callable[..., None]
) -> None:
    arguments = (seen, tmp_path) if work in (_downloaded_ranges, _deletion_digest) else (seen,)
    with bind(**_TURN):
        work(*arguments)
    work(*arguments)
    with_ids, without = seen.ids[: len(seen.ids) // 2], seen.ids[len(seen.ids) // 2 :]
    assert with_ids
    assert with_ids == [_TURN] * len(with_ids)
    assert without == [{}] * len(with_ids)


def _reading(seen: _Seen) -> Iterator[str]:
    seen()
    yield from ()


def _context(ids: LogIds) -> Any:
    return SimpleNamespace(log_ids=ids)


def _pump(seen: _Seen) -> None:
    OutputPump(_reading(seen), name="output", log_ids=_CHAT)


def _claude_output(seen: _Seen) -> None:
    session: Any = SimpleNamespace(
        _pushed_back=[],
        _lines=_reading(seen),
        _stdout_ended=False,
        _stdout=None,
        _context=_context(_CHAT),
    )
    assert ClaudeCodeLiveSession.next_line(session, _WAIT_S) is None


def _claude_idle(seen: _Seen) -> None:
    turn = SimpleNamespace(
        _saw_result=True,
        _saw_api_retry=False,
        _background=SimpleNamespace(unanswered=False),
        _stopped_tasks=False,
    )
    session: Any = SimpleNamespace(
        _live_turn=turn,
        retire_after_turn=False,
        _claude_tasks=SimpleNamespace(running=True),
        _context=_context(_CHAT),
        _read_idle=seen,
    )
    session._run_idle = lambda over: ClaudeCodeLiveSession._run_idle(session, over)
    ClaudeCodeLiveSession.turn_finished(session)


def _acp_output(seen: _Seen) -> None:
    session: Any = SimpleNamespace(
        _output=None, _lines=_reading(seen), _between_turns=None, _context=_context(_CHAT)
    )
    AcpSession._read_shared(session)


def _pi_output(seen: _Seen) -> None:
    class Opened(Exception):
        """Enough of the session is open."""

    def command(*_args: object) -> None:
        raise Opened

    session: Any = SimpleNamespace(
        _process=object(),
        _lines=_reading(seen),
        _pumped_lines=lambda _pump: iter(()),
        _command=command,
        _context=_context(_CHAT),
    )
    with pytest.raises(Opened):
        PiRpcSession._initialize_protocol(session)


def _terminal(seen: _Seen) -> None:
    process: Any = SimpleNamespace(shell="sh", chunks=lambda: _reading(seen), wait=lambda: 0)
    _TerminalSession(
        terminal_id="term_1", process=process, rows=2, cols=2, now=0.0, log_ids=_CHAT
    ).start()


def _workspace_history(seen: _Seen) -> None:
    group = SimpleNamespace(
        history=SimpleNamespace(
            most_points=1, running=False, retry_at=0.0, changing=False, current=lambda _id: None
        ),
        inspection=SimpleNamespace(container_id="container", running=True),
        spec=_SPEC,
    )
    histories: Any = SimpleNamespace(
        _state=SimpleNamespace(lock=contextlib.nullcontext(), members={"athr_1": group}),
        _capture=seen,
    )
    nothing_runs = {"_in_use_locked": lambda _group: None, "_runs_beside": lambda *_args: False}
    with mock.patch.multiple(workspace_history, **nothing_runs):
        workspace_history.WorkspaceHistory.after_run(histories, "athr_1")


def _first_launch(seen: _Seen) -> None:
    manager: Any = SimpleNamespace(
        backend=SimpleNamespace(runtime=KATA_RUNTIME),
        exact=SimpleNamespace(proven=SimpleNamespace(get=seen)),
    )
    assert first_launch_warmup.warm_first_launch(manager, _SPEC, "container") is not None


def _guest_observer(seen: _Seen) -> None:
    manager: Any = SimpleNamespace(
        backend=SimpleNamespace(runtime=KATA_RUNTIME),
        _guest_observers=SimpleNamespace(container=seen),
    )
    assert guest_observer_warmup.warm_guest_observer(manager, _SPEC, "container") is not None


_CHECK: Any = SimpleNamespace(spec=_SPEC)


def _final_archive(seen: _Seen) -> None:
    supervisor: Any = SimpleNamespace(_lifecycle=SimpleNamespace(finish_stopped_final=seen))
    finish = functools.partial(SharedChatSessionSupervisor._finish_final, supervisor)
    FinalArchiveWorker(finish).hand_off(SimpleNamespace(check=_CHECK))  # type: ignore[arg-type]


def _recovery(seen: _Seen) -> None:
    state: Any = SimpleNamespace(
        lock=contextlib.nullcontext(), end_lifecycle_check_locked=lambda _check: None
    )
    recovery = SharedSessionRecovery(state, seen)  # type: ignore[arg-type]
    recovery.reconcile(
        _CHECK,
        None,  # type: ignore[arg-type]
        discovered=False,
        read_marker=False,
        background=True,
    )


@pytest.mark.parametrize(
    ("work", "lasting"),
    [
        (_pump, _CHAT),
        (_claude_output, _CHAT),
        (_claude_idle, _CHAT),
        (_acp_output, _CHAT),
        (_pi_output, _CHAT),
        (_terminal, _CHAT),
        (_workspace_history, _CHAT),
        # What they work on is the sandbox, which several conversations can share.
        (_first_launch, _SANDBOX),
        (_guest_observer, _SANDBOX),
        (_final_archive, _SANDBOX),
        (_recovery, _SANDBOX),
    ],
)
def test_a_thread_that_outlives_its_caller_keeps_only_what_lasts(
    seen: _Seen, work: Callable[[_Seen], None], lasting: LogIds
) -> None:
    with bind(**_TURN):
        work(seen)
    assert seen.wait() == [lasting]
