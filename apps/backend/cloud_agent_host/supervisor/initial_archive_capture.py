"""Capture the pre-prompt workspace of one fresh activation, every other writer excluded.

A failed capture whose immutable initial object may exist fail-stops the group
through the lifecycle controller and keeps the writers frozen.
"""

from __future__ import annotations

import functools
import logging
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.archive_failure_diagnostics import (
    _archive_failure_diagnostic,
    _record_archive_failure_diagnostics,
    _safe_error_type,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxSpec,
    RetainedChatLost,
)
from cloud_agent_host.container.chat_sandbox_writers import side_by_side
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_host.supervisor.shared_session_state import Fence
from cloud_agent_host.supervisor.unresumed_writers import freeze_writers, thaw_writers

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.group_lifecycle_state import Hold
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group, _Member

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


#: The pre-prompt archive's bound on waiting for a concurrent bridge check or
#: workspace request (the chat page reads the workspace while a chat prepares)
#: before it reports the group busy.
INITIAL_ARCHIVE_WAIT_S = 30.0


class InitialArchiveCapture:
    """Capture one activation's pre-prompt workspace archive."""

    def __init__(self, state: SharedSessionState, *, lifecycle: GroupLifecycleController) -> None:
        self._state = state
        self._manager = state.manager
        self._lifecycle = lifecycle
        self.initial_archive_wait_s = INITIAL_ARCHIVE_WAIT_S

    def _require_initial_archive_admission(
        self,
        group: _Group,
        member: _Member,
        *,
        expected_spec: ChatSandboxSpec | None,
        expected_container_id: str | None,
        own_barrier: Hold | None = None,
    ) -> None:
        """Check, under the lock, everything the pre-prompt archive must exclude.

        ``own_barrier`` is this capture's own snapshot barrier, once raised.
        """
        if own_barrier is not None:
            group.lifecycle.admit_as(own_barrier, Operation.MUTATION)
        else:
            group.lifecycle.admit(Operation.MUTATION)
        if expected_spec is not None and group.spec != expected_spec:
            raise SandboxError("shared sandbox immutable identity/configuration changed")
        if expected_container_id is not None and group.inspection.container_id != (
            expected_container_id
        ):
            raise RetainedChatLost("shared sandbox container identity changed")
        if group.life.container_lost:
            raise RetainedChatLost("shared sandbox container identity was lost")
        if member.current_turn is not None or member.transport is not None:
            raise SessionBusy("initial archive must precede resident process creation")
        if any(
            peer is not member and (peer.lease_token is not None or peer.current_turn is not None)
            for peer in group.members.values()
        ):
            raise SessionBusy("a sibling member is active during initial archive capture")

    def _freeze_and_read_marker(
        self, group: _Group, spec: ChatSandboxSpec, *, slots: list[int], expected_container_id: str
    ) -> tuple[str, bytes | BaseException | None]:
        """Freeze the workspace's writers and, meanwhile, read the initial archive's marker.

        The caller holds the exclusive barrier: only a capture under it writes that marker, and no
        workspace writer can, frozen or not. The freeze stops none of guest root's processes, which
        the read is one of. Both have ended when this returns or raises. A failed freeze is raised;
        a failed read is returned, so that the caller keeps the manifest to resume the writers with.
        """
        calls: list[Callable[[], Any]] = [
            functools.partial(
                freeze_writers,
                self._state,
                group,
                spec,
                slots=slots,
                expected_container_id=expected_container_id,
            ),
            functools.partial(
                self._manager.markers.read_initial_archive_marker,
                spec,
                expected_container_id=expected_container_id,
            ),
        ]
        manifest, marker = side_by_side(calls)
        if isinstance(manifest, BaseException):
            raise manifest
        return manifest, marker

    def capture_initial_archive(  # noqa: C901, PLR0912, PLR0915 complexity baseline, #771
        self,
        thread_id: str,
        token: str,
        *,
        expected_spec: ChatSandboxSpec | None = None,
        expected_container_id: str | None = None,
        capture: Callable[
            [
                RetainedChatBackend,
                ChatSandboxSpec,
                tuple[SharedMemberManifest, ...],
                bytes | None,
            ],
            dict[str, Any],
        ],
        unneeded: Callable[[], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        """Capture the pre-prompt workspace owned by one fresh activation.

        The runner has finished checkout and setup under the addressed lease, but
        has not created a resident CLI process or admitted its prompt. Every other
        writer is excluded, and setup descendants are frozen while Docker copies.
        ``capture``'s last argument is the initial archive's marker as this container held it before
        the capture, or ``None``. ``unneeded`` is asked first: what it answers, unless ``None``, is
        the result, with no writer stopped and no marker read.
        """
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            deadline = time.monotonic() + self.initial_archive_wait_s
            # A workspace read revalidates the bridge under a temporary start fence.
            self._state.wait_while_locked(
                lambda: group.lifecycle.busy_reason(Operation.INITIAL_ARCHIVE_WAIT),
                deadline=deadline,
            )
            group, member = self._state.leased_member(thread_id, token)
            self._require_initial_archive_admission(
                group,
                member,
                expected_spec=expected_spec,
                expected_container_id=expected_container_id,
            )
            # The barrier refuses new workspace requests; those already running
            # get the same bounded time to finish.
            barrier = group.life.begin_exclusive_locked(ExclusiveHolder.INITIAL_ARCHIVE)
            group.idle_deadline = None
            try:
                # A request admitted before the barrier may still begin its
                # bridge revalidation under it, so that start is waited out too.
                self._state.wait_while_locked(
                    lambda: group.lifecycle.busy_reason(Operation.INITIAL_ARCHIVE_DRAIN),
                    deadline=deadline,
                )
                leased_group, leased_member = self._state.leased_member(thread_id, token)
                if leased_group is not group or leased_member is not member:
                    raise SessionLeaseLost("shared membership changed before initial archive")
                self._require_initial_archive_admission(
                    group,
                    member,
                    expected_spec=expected_spec,
                    expected_container_id=expected_container_id,
                    own_barrier=barrier,
                )
            except BaseException:
                group.life.end_exclusive_locked(barrier)
                self._state.arm_idle_if_quiescent(group)
                raise
            fence = Fence.of(group, member)
            authoritative_spec = group.spec
            authoritative_members = self._state.archive_members_locked(group)
            expected_container_id = group.inspection.container_id
            activation_generation = member.activation_generation
            slots = [peer.resident_slot_id for peer in group.members.values()]
        try:
            current = self._manager.inspect(group.spec.container_name)
            if current is None:
                raise RetainedChatLost("shared sandbox container is missing")
            if not current.running:
                raise SandboxError("initial archive requires the prepared running sandbox")
            if current.container_id != expected_container_id:
                raise RetainedChatLost("shared sandbox container identity changed")
            with self._state.lock:
                if group.inspection == fence.inspection:
                    group.inspection = current
        except BaseException:
            with self._state.lock:
                group.life.end_exclusive_locked(barrier)
                self._state.arm_idle_if_quiescent(group)
            raise

        manifest: str | None = None
        capture_error: BaseException | None = None
        result: dict[str, Any] | None = None
        try:
            result = None if unneeded is None else unneeded()
            if result is None:
                manifest, marker = self._freeze_and_read_marker(
                    group,
                    authoritative_spec,
                    slots=slots,
                    expected_container_id=expected_container_id,
                )
                if isinstance(marker, BaseException):
                    raise marker
                result = capture(
                    RetainedChatBackend(self._manager, group.spec),
                    authoritative_spec,
                    authoritative_members,
                    marker,
                )
        except BaseException as exc:
            capture_error = exc
        preserve_frozen_writers = False
        release_snapshot_barrier = True
        marker_read_error: BaseException | None = None
        preservation_error: BaseException | None = None
        preservation_inspection_error: BaseException | None = None
        if capture_error is not None and manifest is not None:
            try:
                initial_marker = self._manager.markers.read_initial_archive_marker(
                    authoritative_spec,
                    expected_container_id=expected_container_id,
                )
            except BaseException as exc:
                # An unreadable marker cannot prove that the immutable initial
                # object was not prepared, so the frozen bytes are kept.
                marker_read_error = exc
                preserve_frozen_writers = True
            else:
                preserve_frozen_writers = initial_marker is not None
            if preserve_frozen_writers:
                with self._state.lock:
                    group.life.preserve_initial_locked(barrier)
                try:
                    stopped = self._lifecycle.stop_if_idle(
                        thread_id,
                        generation=authoritative_spec.generation,
                        activation_generation=activation_generation,
                        reason="orphaned_attempt",
                    )
                except BaseException as exc:
                    preservation_error = exc
                    # Another stop may already own the group: wait for its
                    # stable result instead of sampling a pre-stop state and
                    # orphaning the snapshot fence. Every stop path notifies.
                    with self._state.condition:
                        while group.life.stop is not None:
                            self._state.condition.wait(timeout=0.5)
                    try:
                        current = self._state.require_current_inspection(group)
                    except BaseException as inspection_exc:
                        preservation_inspection_error = inspection_exc
                        release_snapshot_barrier = False
                    else:
                        # While it runs, keep this barrier: a new writer would
                        # destroy the only bytes that can reconcile the initial object.
                        release_snapshot_barrier = not current.running
                else:
                    release_snapshot_barrier = not stopped.running
        thaw_error: BaseException | None = None
        identity_error: BaseException | None = None
        if manifest is not None and not preserve_frozen_writers:
            identity_error = self._identity_error(group)
            try:
                thaw_writers(
                    self._state,
                    group,
                    slots=slots,
                    manifest=manifest,
                    expected_container_id=expected_container_id,
                )
            except BaseException as exc:
                thaw_error = exc
            after = self._identity_error(group)
            identity_error = identity_error or after
        with self._state.lock:
            lease_is_current = (
                self._state.fenced_locked(fence)
                and group.life.stop is None
                and member.lease_token == token
            )
            # An exact stop can land after the inspection above: honour it.
            release_snapshot_barrier = release_snapshot_barrier or not group.inspection.running
            # That stop released this preservation and its barrier together and
            # kept the frozen bytes. The barrier may now be another caller's.
            released_by_stop = group.life.exclusive is not barrier
            if released_by_stop:
                # This capture's own fail-stop releasing it is expected; log another's.
                if preserve_frozen_writers and preservation_error is not None:
                    logger.info(
                        "sandbox_initial_archive_preservation_released_by_stop: "
                        "sandbox_id=%s generation=%s",
                        authoritative_spec.sandbox_id,
                        authoritative_spec.generation,
                        extra={
                            "event": "sandbox_initial_archive_preservation_released_by_stop",
                            "sandbox_id": authoritative_spec.sandbox_id,
                            "generation": authoritative_spec.generation,
                            "container_running": group.inspection.running,
                        },
                    )
                self._state.arm_idle_if_quiescent(group)
            elif release_snapshot_barrier:
                group.life.release_initial_locked(barrier)
                self._state.arm_idle_if_quiescent(group)
        if preservation_error is not None:
            assert capture_error is not None
            _record_archive_failure_diagnostics(
                preservation_error,
                initial=capture_error,
                fail_stop_final=preservation_error,
            )
            preservation_error.add_note(
                "initial archive capture failed before fail-stop preservation: "
                f"{_archive_failure_diagnostic('initial', capture_error).render()}"
            )
            if marker_read_error is not None:
                preservation_error.add_note(
                    "the initial archive marker could not be read, so its presence "
                    "was treated as uncertain; error type: "
                    f"{_safe_error_type(marker_read_error)}"
                )
            if released_by_stop:
                preservation_error.add_note(
                    "a concurrent exact stop kept the frozen bytes and released the "
                    "snapshot admission barrier"
                )
            elif preservation_inspection_error is not None:
                preservation_error.add_note(
                    "the exact container state could not be confirmed after fail-stop; "
                    "the snapshot admission barrier remains set; error type: "
                    f"{_safe_error_type(preservation_inspection_error)}"
                )
            elif not release_snapshot_barrier:
                preservation_error.add_note(
                    "fail-stop did not stop the exact container; the snapshot "
                    "admission barrier remains set"
                )
            raise preservation_error from capture_error
        if thaw_error is not None:
            raise thaw_error
        if identity_error is not None:
            raise identity_error
        if capture_error is not None:
            _record_archive_failure_diagnostics(capture_error, initial=capture_error)
            if marker_read_error is not None:
                capture_error.add_note(
                    "the initial archive marker could not be read; the exact sandbox "
                    "was fail-stopped while its writers remained frozen"
                )
            raise capture_error
        assert result is not None
        if not lease_is_current:
            raise SessionLeaseLost("shared sandbox lifecycle changed during initial archive")
        return result

    def _identity_error(self, group: _Group) -> BaseException | None:
        try:
            self._state.require_current_inspection(group)
        except BaseException as exc:
            return exc
        return None
