"""A Fork that gives the new chat a sandbox of its own, with a copy of the files."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.copying_manager import CopyingManager
from tests.support.supervisor_stand_ins import StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_setup.tree_copy import CopyTooSlow, DiskFull
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor import workspace_copy, workspace_history
from cloud_agent_host.supervisor.workspace_copy import CopyRequest, FilesNotCopied
from cloud_agent_host.workspace_history.guest_files import HistoryError
from cloud_agent_shared.shared_protocol import FORK_FILES_S

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.shared_session_supervisor import NativeSessionForkResult

_SOURCE, _PEER, _CHILD = "athr_source", "athr_peer", "athr_child"
_OWN = "asbx_child"
_POINT = "0123456789abcdef"


class _Host:
    """A host with two chats in one sandbox, and what forking the first one does there."""

    def __init__(self) -> None:
        self.manager = CopyingManager()
        self.did = self.manager.did
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.fails: dict[str, Exception] = {}
        self.forks: list[str] = []
        #: What happens while the first fork copies its session.
        self.before_first_fork: Callable[[], None] | None = None
        self.transports = StandInTransportFactory()
        self.supervisor = hooked_supervisor(
            self.manager,  # type: ignore[arg-type]
            transport_factory=self.transports,  # type: ignore[arg-type]
            native_forker=self._fork_session,
        )
        copies = self.supervisor._forks._copies
        copies._program = self._program
        copies._copy = self._copy
        self.supervisor.register_manifest(_spec(), _members())
        # A point was made at the end of the last run, as after every run.
        self.supervisor.state.groups["asbx_shared"].history.begun = True
        self.did.clear()

    def _fork_session(self, _spec: Any, _source: Any, operation_id: str, *_rest: Any) -> str:
        if self.before_first_fork is not None:
            meanwhile, self.before_first_fork = self.before_first_fork, None
            meanwhile()
        self.forks.append(operation_id)
        return f"native-of-{operation_id}"

    def _program(
        self, _manager: Any, spec: ChatSandboxSpec, command: str, **request: Any
    ) -> dict[str, Any]:
        self.did.append(f"{command} {spec.sandbox_id}")
        self.requests.append((command, request))
        if command in self.fails:
            raise self.fails[command]
        return {"point": "fedcba9876543210"} if command == "capture" else {"now": _POINT}

    def _copy(self, _manager: Any, **request: Any) -> None:
        assert request["source_id"] == f"container-{_spec().sandbox_id}"
        assert request["target_id"] == f"container-{_OWN}"
        assert request["may_be_missing"] is (request["source"] == "/uploads")
        self.did.append(f"copy {request['source']} to {request['target']}")
        if "copy" in self.fails:
            raise self.fails["copy"]

    def fork(self, operation_id: str = "fork", **copy: Any) -> NativeSessionForkResult:
        return self.supervisor.fork_native(
            _SOURCE,
            operation_id=operation_id,
            source_native_session_id="native-source",
            source_native_turn_no=1,
            target_thread_id=_CHILD,
            target_slot_id=2,
            source_launch=_launch(_SOURCE, native_session_id="native-source", slot=0),
            target_launch=_launch(_CHILD, native_session_id=None, slot=2),
            copy=CopyRequest(sandbox_id=_OWN, start_seq=1, **copy),
        )

    @property
    def groups(self) -> dict[str, list[str]]:
        groups = self.supervisor.state.groups
        return {name: sorted(group.members) for name, group in groups.items()}


_BOTH = {"asbx_shared": [_PEER, _SOURCE], _OWN: [_CHILD]}
_ONLY_THE_ORIGINAL = {"asbx_shared": [_PEER, _SOURCE]}


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> _Host:
    monkeypatch.setattr(workspace_copy, "free_scratch_bytes", lambda _folder: 2000)
    monkeypatch.setattr(workspace_history, "DRAIN_S", 0.2)
    return _Host()


def test_the_new_chat_runs_in_its_own_sandbox_with_the_files_of_the_point(host: _Host) -> None:
    host.manager.setup["asbx_shared"] = b"installed"

    result = host.fork(point=_POINT)

    assert host.groups == _BOTH
    assert host.did == [
        "start asbx_shared",
        "create asbx_child",
        "hold",
        "capture asbx_shared",
        "copy /workspace to /",
        "copy /agent-state to /",
        "copy /home/agent to /home",
        "copy /uploads to /",
        "copy /home/agent-member-2 to /home",
        "let go",
        "start asbx_child",
        "restore asbx_child",
        "branch agent/athr_source agent/athr_child as 11003",
    ]
    assert host.requests[0][1]["keep"] == _POINT, "its own capture must not drop it"
    assert host.requests[1][1]["point"] == _POINT
    assert host.requests[1][1]["copied_at"] is not None
    assert host.manager.setup[_OWN] == b"installed"
    assert result.sandbox_id == "asbx_shared"
    assert result.copy == workspace_copy.CopyReceipt(
        sandbox_id=_OWN,
        container_id=f"container-{_OWN}",
        container_name=ChatSandboxSpec.container_name_for(_CHILD, _OWN),
        files="point",
    )
    child = host.supervisor.status(_CHILD)
    assert (child.sandbox_id, child.native_session_id) == (_OWN, "native-of-fork")
    assert child.resident_state == "live"


def test_a_restarted_host_finds_the_new_chat_in_the_slot_it_was_given(host: _Host) -> None:
    host.fork()
    name = ChatSandboxSpec.container_name_for(_CHILD, _OWN)

    found = ChatSandboxSpec.from_labels(host.manager.items[name].labels)

    assert found.origin_slot_id == 2
    # Requests of the control plane do not say the slot, and mean the same sandbox.
    assert found == replace(found, origin_slot_id=0)


def test_without_a_point_the_files_stay_as_they_are(host: _Host) -> None:
    result = host.fork()

    assert result.copy is not None
    assert result.copy.files == "now"
    assert [command for command, _request in host.requests] == ["capture"]


def test_a_host_without_a_history_copies_without_saving(host: _Host) -> None:
    host.supervisor.state.groups["asbx_shared"].history.begun = False

    result = host.fork()

    assert result.copy is not None
    assert host.requests == []
    assert host.supervisor.state.groups[_OWN].history.copied_at is None


def test_a_restarted_host_saves_the_files_for_a_point_that_is_asked_for(host: _Host) -> None:
    """It has made no point itself yet, but the one asked for says that the sandbox has some."""
    host.supervisor.state.groups["asbx_shared"].history.begun = False

    host.fork(point=_POINT)

    assert [command for command, _request in host.requests] == ["capture", "restore"]
    assert host.requests[1][1]["copied_at"] is not None


def test_the_files_are_known_to_the_copy_after_the_run_before_was_saved(host: _Host) -> None:
    """The end of a run uses up the points that the run asked for."""
    group = host.supervisor.state.groups["asbx_shared"]
    group.history.begun, group.history.most_points = False, 20
    group.inspection = replace(group.inspection, running=True)
    saved = threading.Event()

    def capture(*_args: Any, **_request: Any) -> dict[str, Any]:
        saved.set()
        return {"point": _POINT, "files": 1, "read": 1, "bytes": 1, "ended_restores": []}

    host.supervisor._history._program = capture
    host.supervisor._history.after_run(_SOURCE)
    assert saved.wait(5)

    host.fork()

    assert [command for command, _request in host.requests] == ["capture"]
    assert host.supervisor.state.groups[_OWN].history.copied_at is not None


def test_a_fork_on_the_same_files_waits_for_the_copy_and_does_not_stop_it(host: _Host) -> None:
    group = host.supervisor.state.groups["asbx_shared"]
    waits: list[threading.Thread] = []
    made: list[str] = []

    def side_chat() -> None:
        peer = group.members[_PEER]
        result = host.supervisor.fork_native(
            _PEER,
            operation_id="side",
            source_native_session_id=str(peer.native_session_id),
            source_native_turn_no=1,
            target_thread_id="athr_side",
            target_slot_id=3,
            source_launch=_launch(_PEER, native_session_id=peer.native_session_id, slot=1),
            target_launch=_launch("athr_side", native_session_id=None, slot=3),
        )
        made.append(result.target_thread_id)

    def meanwhile() -> None:
        waits.append(threading.Thread(target=side_chat))
        waits[0].start()
        with host.supervisor.state.lock:
            host.supervisor.state.wait_while_locked(
                lambda: None if len(group.operation_tokens) == 2 else "no side chat yet",
                deadline=time.monotonic() + 5,
            )

    host.before_first_fork = meanwhile
    host.fork()
    waits[0].join(10)

    assert made == ["athr_side"]
    assert host.groups == {"asbx_shared": ["athr_peer", "athr_side", "athr_source"], _OWN: [_CHILD]}


@pytest.mark.parametrize("code", ["unknown_point", "damaged"])
def test_a_point_that_is_gone_leaves_the_files_as_they_are_now(host: _Host, code: str) -> None:
    host.fails["restore"] = HistoryError(code, "gone")

    result = host.fork(point=_POINT)

    assert result.copy is not None
    assert result.copy.files == "now"
    assert host.groups == _BOTH


def test_files_that_could_not_be_saved_are_copied_all_the_same(host: _Host) -> None:
    host.fails["capture"] = SandboxError("too slow")

    host.fork(point=_POINT)

    assert host.groups == _BOTH
    # Nothing vouches for the copy, so the restore reads every file.
    assert host.requests[1][1]["copied_at"] is None


@pytest.mark.parametrize(
    ("step", "failure"),
    [
        ("copy", SandboxError("Docker failed")),
        ("restore", HistoryError("failed", "broken")),
    ],
)
def test_a_copy_that_fails_leaves_the_original_as_it_was_and_nothing_else(
    host: _Host, step: str, failure: Exception
) -> None:
    host.fails[step] = failure

    with pytest.raises(SandboxError):
        host.fork(point=_POINT)

    assert host.groups == _ONLY_THE_ORIGINAL
    assert host.did[-1] == f"remove {_OWN}"
    assert "let go" in host.did
    assert not host.supervisor.owns(_CHILD)

    host.fails.clear()
    host.fork(point=_POINT)
    assert host.groups == _BOTH


def test_a_fork_leaves_no_second_copy_of_its_session(host: _Host) -> None:
    host.fork()

    factory: Any = host.supervisor._forks._transport_factory
    # The copy of the files is made by then, so the new sandbox has the session.
    assert factory.cleared == [("asbx_shared", "fork", _CHILD), (_OWN, "others", _CHILD)]


def test_a_fork_is_made_although_its_leftovers_stay(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_args: Any) -> None:
        raise SandboxError("Docker failed")

    for step in ("forget_fork", "remove_other_homes"):
        monkeypatch.setattr(host.supervisor._forks._transport_factory, step, fails)

    host.fork()

    assert host.groups == _BOTH


@pytest.mark.parametrize(
    ("step", "failure", "said"),
    [
        ("copy", DiskFull("cp: no space left on device"), "The disk is too full"),
        ("copy", CopyTooSlow("cp"), "took too long"),
        ("copy", SandboxError("write /x: no space left on device"), "The disk is too full"),
        ("restore", HistoryError("no_space", "x"), "The disk is too full"),
        ("restore", HistoryError("timed_out", "x"), "took too long"),
        ("restore", HistoryError("not_writable", "x", path="data/a"), "cannot be replaced"),
    ],
)
def test_the_owner_is_told_why_the_files_were_not_copied(
    host: _Host, step: str, failure: Exception, said: str
) -> None:
    host.fails[step] = failure

    with pytest.raises(FilesNotCopied, match=said) as told:
        host.fork(point=_POINT)

    assert "data/a" not in str(told.value) and "cp" not in str(told.value)
    assert host.groups == _ONLY_THE_ORIGINAL


def test_a_copy_ends_before_the_control_plane_stops_waiting(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.fork(point=_POINT)
    assert host.requests[1][1]["within"] <= FORK_FILES_S
    host.supervisor.end_fork("fork", source_thread_id=_SOURCE, target_thread_id=_CHILD)
    host.did.clear()

    # The copying has used the time up.
    monkeypatch.setattr(workspace_copy, "FORK_FILES_S", workspace_copy._CUT_SHORT_S)
    with pytest.raises(FilesNotCopied, match="took too long"):
        host.fork("later", point=_POINT)

    assert not any(step.startswith(("copy", "restore")) for step in host.did)
    assert host.groups == _ONLY_THE_ORIGINAL


def test_a_cli_that_does_not_open_leaves_no_sandbox(
    host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = host.transports.open

    def open_transport(spec: ChatSandboxSpec, launch: Any, **options: Any) -> Any:
        if spec.sandbox_id == _OWN:
            raise SandboxError("the CLI ended")
        return opened(spec, launch, **options)

    monkeypatch.setattr(host.transports, "open", open_transport)

    with pytest.raises(SandboxError, match="the CLI ended"):
        host.fork()

    assert host.groups == _ONLY_THE_ORIGINAL
    assert host.did[-1] == f"remove {_OWN}"


def test_a_copy_is_refused_while_another_chat_uses_the_files(host: _Host) -> None:
    host.supervisor.acquire(
        _spec(),
        thread_id=_PEER,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )

    with pytest.raises(SessionBusy):
        host.fork()

    assert host.groups == _ONLY_THE_ORIGINAL
    assert not any(step.startswith("copy") for step in host.did)


def test_a_full_disk_is_found_before_anything_is_copied(host: _Host) -> None:
    host.manager.size = "3000"

    with pytest.raises(FilesNotCopied, match="no room"):
        host.fork()

    assert host.did == ["start asbx_shared", f"create {_OWN}", f"remove {_OWN}"]


def test_files_that_a_checkpoint_brought_back_need_room_too(host: _Host) -> None:
    """They came in the container's image, so its own layer does not hold them."""
    counted = [{"SizeRw": 10, "SizeRootFs": 24_000}, {"SizeRw": 0, "SizeRootFs": 4_000}]

    def docker(argv: Any = (), **_options: Any) -> Any:
        assert argv[-2:] == ["container-asbx_shared", f"container-{_OWN}"]
        size = argv[argv.index("--format") + 1].strip("{.}")
        lines = [f"{container[size]}\n" for container in counted]
        return SimpleNamespace(returncode=0, stdout="".join(lines))

    host.manager.run = docker  # type: ignore[method-assign]

    with pytest.raises(FilesNotCopied, match="no room"):
        host.fork()


def test_a_repository_that_is_broken_does_not_fail_the_fork(host: _Host) -> None:
    host.manager.branch_fails = True

    assert host.fork().copy is not None


def test_a_request_whose_answer_was_lost_gets_the_same_sandbox_again(host: _Host) -> None:
    first = host.fork(point=_POINT)
    host.did.clear()

    assert host.fork(point=_POINT).copy == first.copy

    assert host.did == []
    assert host.forks == ["fork"]


def test_a_sandbox_left_by_a_host_that_stopped_half_way_is_made_anew(host: _Host) -> None:
    host.fork()
    # A restarted host finds the container, and cannot tell whether its copy was complete.
    host.supervisor.state.groups[_OWN].copy = None
    host.did.clear()

    host.fork()

    assert host.did[:2] == [f"remove {_OWN}", f"create {_OWN}"]
    assert host.groups == _BOTH


def test_the_end_of_a_failed_fork_removes_its_sandbox(host: _Host) -> None:
    host.fork()

    assert host.supervisor.end_fork("fork", source_thread_id=_SOURCE, target_thread_id=_CHILD)

    assert host.groups == _ONLY_THE_ORIGINAL
    assert host.did[-1] == f"remove {_OWN}"
    with pytest.raises(SessionLeaseLost, match="has ended"):
        host.fork()
    # Asked again, as after an answer that was lost.
    assert host.supervisor.end_fork("fork", source_thread_id=_SOURCE, target_thread_id=_CHILD)
