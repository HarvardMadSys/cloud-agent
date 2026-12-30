"""Fork a settled member's native session into a new chat that is live before it returns.

The new chat joins the source's sandbox, or gets one of its own with a copy of the files.

Only the source member's turn lock is held while its process is prepared and
forked: sibling turns and terminals continue meanwhile. A copy of the files does
hold the whole sandbox still (:mod:`.workspace_copy`).
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxSpec,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DialectRuntime
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.resident.resident_transport import ResidentTransport, ResidentTransportFactory
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.shared_session_state import (
    FORK_TOKEN,
    SharedSessionState,
    _Group,
    _Member,
)
from cloud_agent_shared.fork_prompt import ForkPrompt
from cloud_agent_shared.interrupted_runs import NumberedTurns

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.member_sessions import MemberSessions
    from cloud_agent_host.supervisor.workspace_copy import (
        CopyReceipt,
        CopyRequest,
        WorkspaceCopies,
    )


logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


@contextlib.contextmanager
def _spared(spec: ChatSandboxSpec) -> Iterator[None]:
    """Log a failure to remove leftovers: they cost room, and the Fork is as good with them."""
    try:
        yield
    except Exception:
        logger.warning(
            "fork_leftover_kept: sandbox_id=%s",
            spec.sandbox_id,
            exc_info=True,
            extra={"event": "fork_leftover_kept"},
        )


@dataclass(frozen=True)
class NativeSessionForkResult:
    """A prompt-free native child already backed by a live resident process."""

    operation_id: str
    sandbox_id: str
    sandbox_generation: int
    container_id: str
    runtime_id: str
    runtime_version: str | None
    source_thread_id: str
    source_native_session_id: str
    target_thread_id: str
    target_native_session_id: str
    target_resident_slot_id: int
    source_process_generation: int
    source_residency_generation: int
    target_process_generation: int
    target_residency_generation: int
    resident_state: Literal["live"] = "live"
    #: The new chat's own sandbox; it shares the source's without one.
    copy: CopyReceipt | None = None


NativeForker = Callable[
    [
        ChatSandboxSpec,
        ResidentTransport[DialectRuntime],
        str,
        ResidentLaunch,
        int,
        NumberedTurns | None,
        ForkPrompt | None,
    ],
    str,
]


class ForkService:
    """Run native session forks inside one group."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        sessions: MemberSessions,
        transport_factory: ResidentTransportFactory,
        native_forker: NativeForker,
        copies: WorkspaceCopies,
    ) -> None:
        self._state = state
        self._lifecycle = lifecycle
        self._sessions = sessions
        self._transport_factory = transport_factory
        self._native_forker = native_forker
        self._copies = copies
        #: Forks the control plane has ended: a request of one that arrives late starts nothing.
        self._ended: set[str] = set()

    def fork_native(
        self,
        source_thread_id: str,
        *,
        operation_id: str,
        source_native_session_id: str,
        source_native_turn_no: int,
        target_thread_id: str,
        target_slot_id: int,
        source_launch: ResidentLaunch,
        target_launch: ResidentLaunch,
        start_seq: int | None = None,
        numbered: NumberedTurns | None = None,
        prompt: ForkPrompt | None = None,
        copy: CopyRequest | None = None,
    ) -> NativeSessionForkResult:
        """Fork immediately, then prove the child live before returning.

        ``start_seq`` is the fence the control plane took for the Fork, and
        ``numbered`` the numbers of the source's turns, if it sent them, and
        ``prompt`` the turn's own. With ``copy`` the
        child gets a sandbox of its own.
        """
        with self._state.lock:
            group, source = self._state.member(source_thread_id)
        self._lifecycle.recover_start_archive_completion(group)
        with self._state.lock:
            self._require_source_locked(group, source, "before fork admission")
            if operation_id in self._ended:
                raise SessionLeaseLost("this native session fork has ended")
            group.lifecycle.admit(Operation.MUTATION)
            activity_token = self._activity_token(operation_id)
            if activity_token in group.operation_tokens:
                raise SessionBusy("native session fork is already running")
            group.operation_tokens[activity_token] = source_thread_id
            group.idle_deadline = None
            mutex = group.fork_mutex
        try:
            with mutex:
                if not source.turn_lock.acquire(blocking=False):
                    raise SessionBusy("source chat is busy")
                try:
                    return self._fork_native_locked_source(
                        group,
                        source,
                        start_seq=start_seq,
                        operation_id=operation_id,
                        source_native_session_id=source_native_session_id,
                        source_native_turn_no=source_native_turn_no,
                        numbered=numbered,
                        prompt=prompt,
                        target_thread_id=target_thread_id,
                        target_slot_id=target_slot_id,
                        source_launch=source_launch,
                        target_launch=target_launch,
                        copy=copy,
                    )
                finally:
                    source.turn_lock.release()
        finally:
            with self._state.lock:
                group.operation_tokens.pop(activity_token, None)
                self._state.arm_idle_if_quiescent(group)

    def end(self, operation_id: str, *, source_thread_id: str, target_thread_id: str) -> bool:
        """End a Fork that has failed: from now on no request of it runs here.

        Its child, which an earlier request may have made without its answer arriving, is closed
        and gives its slot back, or goes with the sandbox made for it. Returns False, and changes
        nothing, while a request of the Fork still runs, or a turn of the child.
        """
        activity_token = self._activity_token(operation_id)
        with self._state.lock:
            if any(
                activity_token in group.operation_tokens for group in self._state.groups.values()
            ):
                return False
            group = self._state.members.get(target_thread_id)
            child = None if group is None else group.members.get(target_thread_id)
            if child is not None and (child.lease_token or child.current_turn is not None):
                return False
            self._ended.add(operation_id)
            own = group if group is not None and group.spec.thread_id == target_thread_id else None
            if group is not None and own is None:
                group.members.pop(target_thread_id, None)
                self._state.members.pop(target_thread_id, None)
        if own is not None:
            self._copies.remove(target_thread_id, own.spec.sandbox_id)
        elif child is not None and child.transport is not None:
            with contextlib.suppress(Exception):
                child.transport.close()
        with self._state.lock:
            source = self._state.members.get(source_thread_id)
        # Another Fork of the group may be copying the files: then the leftovers stay.
        if (
            source is not None
            and source.inspection.running
            and source.fork_mutex.acquire(blocking=False)
        ):
            try:
                with _spared(source.spec):
                    self._transport_factory.forget_fork(source.spec, operation_id, target_thread_id)
            finally:
                source.fork_mutex.release()
        return True

    def _open_child(self, group: _Group, child: _Member, launch: ResidentLaunch) -> None:
        """Prove an existing child live."""
        if not child.turn_lock.acquire(blocking=False):
            raise SessionBusy("existing fork target is busy")
        try:
            launch = replace(launch, native_session_id=child.native_session_id)
            self._sessions.ensure_transport(group, child, launch)
        finally:
            child.turn_lock.release()

    def _in_own_sandbox(
        self,
        group: _Group,
        source: _Member,
        child_launch: ResidentLaunch,
        copy: CopyRequest,
        *,
        operation_id: str,
        start_seq: int | None,
    ) -> NativeSessionForkResult:
        """Give the session just forked a sandbox of its own, and prove it live there."""
        chat = SharedMemberManifest(
            thread_id=child_launch.thread_id,
            native_session_id=child_launch.native_session_id,
            context_status="restored",
            residency_generation=child_launch.residency_generation,
            resident_slot_id=child_launch.slot_id,
        )
        receipt = self._copies.make(
            group,
            source.thread_id,
            chat,
            copy,
            start_seq=start_seq,
        )
        with _spared(group.spec):
            self._transport_factory.forget_fork(group.spec, operation_id, chat.thread_id)
        try:
            with self._state.lock:
                own, child = self._state.member(chat.thread_id)
            with _spared(own.spec):
                self._transport_factory.remove_other_homes(own.spec, chat.thread_id)
            self._open_child(own, child, child_launch)
            with self._state.lock:
                self._require_source_locked(group, source, "during fork")
                child.context_status = "live"
                own.copy = receipt
                self._state.arm_idle_if_quiescent(own)
                return self._result(operation_id, group, source, child, receipt)
        except BaseException:
            self._copies.remove(chat.thread_id, copy.sandbox_id)
            raise

    @staticmethod
    def _activity_token(operation_id: str) -> str:
        """What a group's operation tokens hold while a request of the Fork runs."""
        return f"{FORK_TOKEN}{operation_id}"

    def _require_source_locked(self, group: _Group, source: _Member, when: str) -> None:
        if not self._state.holds_locked(group, source):
            raise SessionLeaseLost(f"source membership changed {when}")

    @staticmethod
    def _result(
        operation_id: str,
        group: _Group,
        source: _Member,
        target: _Member,
        copy: CopyReceipt | None = None,
    ) -> NativeSessionForkResult:
        return NativeSessionForkResult(
            operation_id=operation_id,
            sandbox_id=group.spec.sandbox_id,
            sandbox_generation=group.spec.generation,
            container_id=group.inspection.container_id,
            runtime_id=group.spec.runtime_id,
            runtime_version=group.spec.runtime_version,
            source_thread_id=source.thread_id,
            source_native_session_id=str(source.native_session_id),
            target_thread_id=target.thread_id,
            target_native_session_id=str(target.native_session_id),
            target_resident_slot_id=target.resident_slot_id,
            source_process_generation=source.process_generation,
            source_residency_generation=source.residency_generation,
            target_process_generation=target.process_generation,
            target_residency_generation=target.residency_generation,
            copy=copy,
        )

    def _fork_native_locked_source(  # noqa: C901, PLR0912, PLR0915 complexity baseline, #771
        self,
        group: _Group,
        source: _Member,
        *,
        start_seq: int | None,
        operation_id: str,
        source_native_session_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None,
        prompt: ForkPrompt | None,
        target_thread_id: str,
        target_slot_id: int,
        source_launch: ResidentLaunch,
        target_launch: ResidentLaunch,
        copy: CopyRequest | None,
    ) -> NativeSessionForkResult:
        """Run one fork while only the source member's turn lock is held."""
        if source_launch.plugins != target_launch.plugins:
            raise SandboxError("native fork cannot change plugins")
        # Docker start and CLI initialization can block for seconds, so neither
        # holds the supervisor-wide metadata lock.
        self._lifecycle.ensure_running(group, start_seq=start_seq)
        source_launch = replace(source_launch, only_forks=True)
        stale_transport: ResidentTransport[DialectRuntime] | None = None
        with self._state.lock:
            group.lifecycle.admit(Operation.MUTATION)
            self._state.join_run_locked(group, start_seq)
            fork_lifecycle_generation = group.life.generation
            self._require_source_locked(group, source, "before fork")
            if source.lease_token is not None or source.current_turn is not None:
                raise SessionBusy("source chat must be settled before native fork")
            if source.native_session_id != source_native_session_id:
                raise SessionLeaseLost("source native session changed before fork")
            if source_launch.native_session_id != source_native_session_id:
                raise SandboxError("source launch names a different native session")
            if source_launch.slot_id != source.resident_slot_id:
                raise SandboxError("source launch names a different resident slot")
            needs_restart = (
                source.transport is None
                or not source.transport.alive
                or source.residency_generation != source_launch.residency_generation
                or source.transport.launch.plugins != source_launch.plugins
            )
            if needs_restart:
                stale_transport = source.transport
                source.transport = None
                source.resident_state = "restarting"
            group.idle_deadline = None

        if stale_transport is not None:
            with contextlib.suppress(Exception):
                stale_transport.close()
        if needs_restart:
            self._sessions.ensure_transport(group, source, source_launch)

        with self._state.lock:
            if source.transport is None or not source.transport.alive:
                raise SandboxError("source native transport is not live")
            existing_target: _Member | None = None
            if copy is None and target_thread_id in self._state.members:
                target_group, target = self._state.member(target_thread_id)
                if target_group is not group or target.native_session_id is None:
                    raise SandboxError("fork target identity is already occupied")
                if target.resident_slot_id != target_slot_id:
                    raise SandboxError("existing fork target owns a different resident slot")
                existing_target = target
            if not 0 <= target_slot_id < group.spec.resident_slot_capacity:
                raise SessionBusy("target resident slot is outside sandbox capacity")
            used_slots = {member.resident_slot_id for member in group.members.values()}
            if existing_target is None and target_slot_id in used_slots:
                raise SessionBusy("target resident slot is already occupied")
            source_transport = source.transport
        target_launch = replace(target_launch, thread_id=target_thread_id, slot_id=target_slot_id)
        if copy is not None:
            made = self._copies.made(target_thread_id, copy.sandbox_id)
            if made is not None:
                # An earlier request of this Fork made it, and its answer was lost.
                child = made.members[target_thread_id]
                self._open_child(made, child, target_launch)
                with self._state.lock:
                    return self._result(operation_id, group, source, child, made.copy)
        if existing_target is not None:
            child_launch = replace(
                target_launch, native_session_id=existing_target.native_session_id
            )
            self._open_child(group, existing_target, child_launch)
            with self._state.lock:
                return self._result(operation_id, group, source, existing_target)

        target_native_id = self._native_forker(
            group.spec,
            source_transport,
            operation_id,
            replace(target_launch, native_session_id=None),
            source_native_turn_no,
            numbered,
            prompt,
        )
        # Some HTTP-backed CLIs persist the child, then close the server that
        # handled the fork request; the source must stay resident too.
        if not source_transport.alive:
            with self._state.lock:
                self._require_source_locked(group, source, "after native fork")
                if source.transport is not source_transport:
                    raise SessionLeaseLost("source transport changed after native fork")
                source.transport = None
                source.resident_state = "restarting"
            with contextlib.suppress(Exception):
                source_transport.close()
            self._sessions.ensure_transport(group, source, source_launch)
        child_launch = replace(target_launch, native_session_id=target_native_id)
        if copy is not None:
            return self._in_own_sandbox(
                group, source, child_launch, copy, operation_id=operation_id, start_seq=start_seq
            )
        child = _Member(
            thread_id=target_thread_id,
            native_session_id=target_native_id,
            context_status="live",
            resident_state="starting",
            resident_slot_id=target_slot_id,
            residency_generation=target_launch.residency_generation,
            process_generation=1,
        )
        child.cli_container = self._state.container_now(group)
        child.transport = self._transport_factory.open(group.spec, child_launch)
        child.resident_state = "live"

        with self._state.lock:
            # A child refused here has run no turn, so it leaves no commands to end.
            if group.life.stop is not None or group.life.generation != fork_lifecycle_generation:
                child.transport.close_cli()
                raise SessionLeaseLost("shared sandbox lifecycle changed during native fork")
            if target_thread_id in self._state.members:
                child.transport.close_cli()
                raise SandboxError("fork target raced with another membership")
            group.members[target_thread_id] = child
            self._state.members[target_thread_id] = group
            return self._result(operation_id, group, source, child)
