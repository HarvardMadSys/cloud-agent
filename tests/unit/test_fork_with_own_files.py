"""A Fork that gives the new chat a sandbox of its own, with a copy of the files."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor import workspace_copy, workspace_history
from cloud_agent_host.supervisor.workspace_copy import CopyRequest
from cloud_agent_host.workspace_history.guest_files import HistoryError

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_supervisor import NativeSessionForkResult

_SOURCE, _PEER, _CHILD = "athr_source", "athr_peer", "athr_child"
_OWN = "asbx_child"
_POINT = "0123456789abcdef"


class _Manager(StandInManager):
    """A host's containers, each with its own id, and what was done to them in order."""

    def __init__(self) -> None:
        super().__init__()
        self.did: list[str] = []
        self.setup: dict[str, bytes] = {}
        self.size = "1000"
        self.branch_fails = False

    def _inspection(self, spec: ChatSandboxSpec, *, running: bool = False) -> Any:  # type: ignore[override]
        made = super()._inspection(spec, running=running)
        return replace(made, container_id=f"container-{spec.sandbox_id}")

    def create(self, spec: ChatSandboxSpec, **options: Any) -> Any:
        self.did.append(f"create {spec.sandbox_id}")
        return super().create(spec, **options)

    def start(self, spec: ChatSandboxSpec, **options: Any) -> Any:
        if not self.items[spec.container_name].running:
            self.did.append(f"start {spec.sandbox_id}")
        return super().start(spec, **options)

    def freeze_shared_writers(self, spec: ChatSandboxSpec, **options: Any) -> str:
        self.did.append("hold")
        return super().freeze_shared_writers(spec, **options)

    def thaw_shared_writers(self, spec: ChatSandboxSpec, **options: Any) -> None:
        self.did.append("let go")
        super().thaw_shared_writers(spec, **options)

    def run(self, argv: Any = (), *_args: Any, **_kwargs: Any) -> Any:
        if "--size" in argv:
            return SimpleNamespace(returncode=0, stdout=f"{self.size}\n")
        return super().run()

    def forget(self, _spec: ChatSandboxSpec) -> None:
        """This stand-in keeps no proofs."""

    def remove_unfinished(self, thread_id: str, sandbox_id: str) -> None:
        name = ChatSandboxSpec.container_name_for(thread_id, sandbox_id)
        if self.items.pop(name, None) is not None:
            self.did.append(f"remove {sandbox_id}")

    def read_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        assert self.items[spec.container_name].container_id == expected_container_id
        return self.setup.get(spec.sandbox_id)

    def write_environment_setup_marker(
        self, spec: ChatSandboxSpec, marker: bytes, *, expected_container_id: str
    ) -> None:
        assert self.items[spec.container_name].container_id == expected_container_id
        self.setup[spec.sandbox_id] = marker

    def exec_capture(self, _spec: Any, argv: list[str], **options: Any) -> Any:
        self.did.append(f"branch {argv[-2]} {argv[-1]} as {options['user_uid']}")
        return subprocess.CompletedProcess(argv, int(self.branch_fails), b"", b"broken")


class _Host:
    """A host with two chats in one sandbox, and what forking the first one does there."""

    def __init__(self) -> None:
        self.manager = _Manager()
        self.did = self.manager.did
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.fails: dict[str, Exception] = {}
        self.forks: list[str] = []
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
        self.did.clear()

    def _fork_session(self, _spec: Any, _source: Any, operation_id: str, *_rest: Any) -> str:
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
        assert request["keep_owner"]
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
    monkeypatch.setattr(workspace_copy, "free_scratch_bytes", lambda: 2000)
    monkeypatch.setattr(workspace_history, "DRAIN_S", 0.2)
    return _Host()


def test_the_new_chat_runs_in_its_own_sandbox_with_the_files_of_the_point(host: _Host) -> None:
    host.manager.setup["asbx_shared"] = b"installed"

    result = host.fork(point=_POINT, most_points=20)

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
    result = host.fork(most_points=20)

    assert result.copy is not None
    assert result.copy.files == "now"
    assert [command for command, _request in host.requests] == ["capture"]


def test_a_host_without_a_history_copies_without_saving(host: _Host) -> None:
    result = host.fork()

    assert result.copy is not None
    assert host.requests == []
    assert host.supervisor.state.groups[_OWN].history.copied_at is None


def test_a_point_that_is_gone_leaves_the_files_as_they_are_now(host: _Host) -> None:
    host.fails["restore"] = HistoryError("unknown_point", "gone")

    result = host.fork(point=_POINT, most_points=20)

    assert result.copy is not None
    assert result.copy.files == "now"
    assert host.groups == _BOTH


def test_files_that_could_not_be_saved_are_copied_all_the_same(host: _Host) -> None:
    host.fails["capture"] = SandboxError("too slow")

    host.fork(point=_POINT, most_points=20)

    assert host.groups == _BOTH
    # Nothing vouches for the copy, so the restore reads every file.
    assert host.requests[1][1]["copied_at"] is None


@pytest.mark.parametrize(
    ("step", "failure"),
    [
        ("copy", SandboxError("the disk is full")),
        ("restore", HistoryError("failed", "broken")),
    ],
)
def test_a_copy_that_fails_leaves_the_original_as_it_was_and_nothing_else(
    host: _Host, step: str, failure: Exception
) -> None:
    host.fails[step] = failure

    with pytest.raises(SandboxError):
        host.fork(point=_POINT, most_points=20)

    assert host.groups == _ONLY_THE_ORIGINAL
    assert host.did[-1] == f"remove {_OWN}"
    assert "let go" in host.did
    assert not host.supervisor.owns(_CHILD)

    host.fails.clear()
    host.fork(point=_POINT, most_points=20)
    assert host.groups == _BOTH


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

    with pytest.raises(SandboxError, match="no room"):
        host.fork()

    assert host.did == ["start asbx_shared"]


def test_a_repository_that_is_broken_does_not_fail_the_fork(host: _Host) -> None:
    host.manager.branch_fails = True

    assert host.fork().copy is not None


def test_a_request_whose_answer_was_lost_gets_the_same_sandbox_again(host: _Host) -> None:
    first = host.fork(point=_POINT, most_points=20)
    host.did.clear()

    assert host.fork(point=_POINT, most_points=20).copy == first.copy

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

    assert host.supervisor.end_fork("fork", target_thread_id=_CHILD, copy_sandbox_id=_OWN)

    assert host.groups == _ONLY_THE_ORIGINAL
    assert host.did[-1] == f"remove {_OWN}"
    with pytest.raises(SessionLeaseLost, match="has ended"):
        host.fork()
    # Asked again, as after an answer that was lost.
    assert host.supervisor.end_fork("fork", target_thread_id=_CHILD, copy_sandbox_id=_OWN)
