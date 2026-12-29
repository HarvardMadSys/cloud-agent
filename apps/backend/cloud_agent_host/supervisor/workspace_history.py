"""When a group's workspace is saved, which saved state a run began with, and how one comes back.

A run asks for its restore point just before its prompt. The last run's end usually made it
already, in the background: that point counts as long as nothing used the workspace since. Only
the run that asks waits for a capture, and a run without a point goes ahead.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_setup.history_program import run_history
from cloud_agent_host.session_lifecycle import SessionBusy, SessionInTransition
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_host.supervisor.group_history import ToldRestores
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_host.supervisor.shared_session_state import FORK_TOKEN
from cloud_agent_host.supervisor.unresumed_writers import (
    finish_thaw,
    freeze_writers,
    thaw_writers,
    wait_for_capture,
)
from cloud_agent_host.workspace_history.guest_files import HistoryError
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.shared_protocol import RUNS_NOT_ENDED

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionDescriptor,
        SharedSessionState,
        _Group,
        _Member,
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: The program, as :func:`run_history` runs it.
Program = Callable[..., dict[str, Any]]

#: Seconds a capture may read the workspace. The first one reads every file.
CAPTURE_S = 5.0
FIRST_CAPTURE_S = 30.0
#: Seconds a run waits for whatever holds the workspace, or for another program of the history,
#: whose longest is a first capture.
WAIT_S = 50.0
#: Seconds a comparison may take, for which a run has to wait, and a restore until it replaces files.
COMPARE_S = 30.0
RESTORE_S = 120.0
#: Seconds a restore waits for the requests that were already using the workspace, a comparison
#: among them.
DRAIN_S = 50.0
#: The most room a history takes, and the part of the sandbox's own disk limit it may be.
MOST_BYTES = 512 * 1024 * 1024
DISK_SHARE = 4

#: The paths of each kind that a run's request for its point names of a restore.
_NAMED = 20

#: Why a run has no restore point (the ``files_before`` reasons of the wire).
OTHER_RUN = "other_run"
STOPPED = "stopped"
BUSY = "busy"


class WorkspaceHistory:
    """The restore points of every group's workspace."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        program: Program = run_history,
    ) -> None:
        self._state = state
        self._lifecycle = lifecycle
        self._program = program

    # --- captures ---

    def point_for_run(
        self,
        thread_id: str,
        token: str,
        *,
        changed: bool,
        most_points: int,
        asked_until: int = 0,
        unanswered: bool = False,
    ) -> dict[str, Any]:
        """The restore point the leased member's next prompt starts from, or why there is none.

        With ``unanswered``, for a restore the control plane still waits for, the program is asked
        in any case, and refuses every restore asked for up to ``asked_until`` from then on. The
        answer then has the last ``restores`` and the time that they cover, ``heard``
        (:class:`.workspace_history.ended.Heard`), as the program last said them. Whether the
        control plane had them before is for it to know.
        ``changed`` says that the run itself wrote to the workspace while it prepared.
        """
        point = self._point_for_run(
            thread_id,
            token,
            changed=changed,
            most_points=most_points,
            asked_until=asked_until,
            anew=unanswered,
        )
        if not unanswered:
            return point
        with self._state.lock:
            group, _member = self._state.leased_member(thread_id, token)
            told = group.history.restores(group.inspection.container_id)
            return {**point, "restores": told.restores, "heard": told.heard}

    def _point_for_run(
        self,
        thread_id: str,
        token: str,
        *,
        changed: bool,
        most_points: int,
        asked_until: int,
        anew: bool,
    ) -> dict[str, Any]:
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            history = group.history
            history.most_points = most_points
            if changed:
                history.use()
            try:
                self._state.wait_while_locked(
                    lambda: _in_use_locked(group), deadline=time.monotonic() + WAIT_S
                )
            except SessionBusy:
                return self._answer_locked(group, member, reason=BUSY)
            group, member = self._state.leased_member(thread_id, token)
            if _runs_beside(group, member):
                return self._answer_locked(group, member, reason=OTHER_RUN)
            container_id = group.inspection.container_id
            point = history.current(container_id)
            # What another run writes while it prepares is known only once it asks or ends.
            if point is not None and not anew and not _prepares_beside(group, member):
                return self._answer_locked(group, member, point=point)
            if time.monotonic() < history.retry_at:
                return self._answer_locked(group, member, reason=STOPPED)
            history.running = True
        reason = self._capture(group, container_id, most_points, asked_until)
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            # A terminal or a service may have written meanwhile: the point is still the best there
            # is of the moment the run began.
            if reason is not None:
                return self._answer_locked(group, member, reason=reason)
            if _runs_beside(group, member):
                # One that waited for this capture began first.
                return self._answer_locked(group, member, reason=OTHER_RUN)
            return self._answer_locked(group, member, point=history.point)

    def _answer_locked(
        self, group: _Group, member: _Member, *, point: str | None = None, reason: str | None = None
    ) -> dict[str, Any]:
        """Let the member's run begin: from here on it may change the workspace."""
        member.history_lease = member.lease_token
        group.history.use()
        return {"point": point, "reason": reason}

    def _capture(
        self, group: _Group, container_id: str, most_points: int, asked_until: int = 0
    ) -> str | None:
        """Make a point, with ``running`` set by the caller; why there is none."""
        history = group.history
        with self._state.lock:
            uses, generation = history.uses, group.life.generation
        began = time.monotonic()
        reason: str | None = None
        answer: dict[str, Any] = {}
        try:
            answer = self._program(
                self._state.manager,
                group.spec,
                "capture",
                seconds=CAPTURE_S if history.begun else FIRST_CAPTURE_S,
                expected_container_id=container_id,
                most_bytes=most_bytes(group.spec.disk_limit_mib),
                most_points=most_points,
                copied_at=history.copied_at,
                asked_until=asked_until,
            )
        except HistoryError as exc:
            reason = exc.code
            logger.warning(
                "workspace_history_missed: sandbox_id=%s reason=%s",
                group.spec.sandbox_id,
                exc.code,
                exc_info=exc.code == "failed",
                extra={"event": "workspace_history_missed", "reason": exc.code},
            )
        except SandboxError:
            reason = "failed"
            logger.warning(
                "workspace_history_missed: sandbox_id=%s", group.spec.sandbox_id, exc_info=True
            )
        finally:
            with self._state.lock:
                history.running = False
                if answer:
                    history.saved(answer["point"], uses, container_id)
                    history.told = (
                        container_id,
                        ToldRestores(answer["ended_restores"], answer["heard"]),
                    )
                elif group.life.generation == generation:
                    # A stop of the sandbox ends a capture, which says nothing about the next.
                    history.missed(time.monotonic())
                self._state.condition.notify_all()
        if answer:
            logger.info(
                "workspace_history_saved: sandbox_id=%s files=%s read=%s bytes=%s seconds=%.2f",
                group.spec.sandbox_id,
                answer["files"],
                answer["read"],
                answer["bytes"],
                time.monotonic() - began,
                extra={"event": "workspace_history_saved"},
            )
        return reason

    def after_run(self, thread_id: str) -> None:
        """Save the workspace for the next run, in the background, now that a run has ended.

        Once for each time a run asked for a point: after an admin turned them off, none asks.
        """
        with self._state.lock:
            group = self._state.members.get(thread_id)
            if group is None:
                return
            history = group.history
            container_id = group.inspection.container_id
            if (
                not history.most_points
                or history.running
                or time.monotonic() < history.retry_at
                or history.current(container_id) is not None
                or _runs_beside(group, None)
                # What it writes makes the point useless by the time the next run asks.
                or history.changing
                or not group.inspection.running
                or _in_use_locked(group) is not None
            ):
                return
            most_points, history.most_points = history.most_points, 0
            history.running = True

        def capture() -> None:
            with bind(thread_id=thread_id, sandbox_id=group.spec.sandbox_id):
                self._capture(group, container_id, most_points)

        worker = threading.Thread(target=capture, daemon=True, name="workspace-history")
        try:
            worker.start()
        except RuntimeError:
            # No thread to spare: the next run makes its own point.
            with self._state.lock:
                history.running = False
                self._state.condition.notify_all()

    def settle(
        self,
        settle: Callable[..., SharedSessionDescriptor],
        thread_id: str,
        *args: Any,
        **kwargs: Any,
    ) -> SharedSessionDescriptor:
        """End a run with ``settle``, then save the workspace for the next one."""
        descriptor = settle(thread_id, *args, **kwargs)
        self.after_run(thread_id)
        return descriptor

    # --- what the owner asks for ---

    def compare_with_point(self, thread_id: str, point: str) -> dict[str, Any]:
        """What a restore of ``point`` would change now.

        The caller keeps the group awake, which whoever takes the workspace waits for: so this
        waits only for another program, and is refused once the workspace is taken.
        """
        with self._state.lock:
            group, _member = self._state.member(thread_id)

            def busy() -> str | None:
                group.lifecycle.admit(Operation.MUTATION)
                return _program_runs(group)

            self._state.wait_while_locked(busy, deadline=time.monotonic() + WAIT_S)
            container_id = group.inspection.container_id
            group.history.running = True
        try:
            return self._program(
                self._state.manager,
                group.spec,
                "compare",
                seconds=COMPARE_S,
                expected_container_id=container_id,
                point=point,
            )
        finally:
            with self._state.lock:
                group.history.running = False
                self._state.condition.notify_all()

    def restore_point(
        self,
        thread_id: str,
        point: str,
        *,
        request_id: str,
        asked_at: int,
        start_seq: int | None = None,
    ) -> dict[str, Any]:
        """Make the workspace equal to ``point``, with every writer held off meanwhile.

        A repeated ``request_id`` answers with what the first one did. Raises ``not_started``
        when the sandbox failed before anything was done to its files. ``ended_restores``
        are the last ones before this one, and ``heard`` the time that they cover. Refused as
        ``outdated`` once a run or a restore asked for after ``asked_at`` came first.
        """
        with self._state.lock:
            group, _member = self._state.member(thread_id)
            last = group.history.last_restore
            if last is not None and last[0] == request_id:
                return {**last[1], "repeated": True}
        answer: dict[str, Any] = {}
        ended: list[_Member] = []
        with held_still(
            self._state,
            self._lifecycle,
            thread_id,
            start_seq=start_seq,
            before_stop=lambda group: ended.extend(self._end_lost_runs(group)),
        ) as held:
            group, container_id = held
            try:
                for member in ended:
                    self._reap_lost(group, member, only_look=True)
                    member.lost_runs_ended = True
                answer = self._program(
                    self._state.manager,
                    group.spec,
                    "restore",
                    seconds=RESTORE_S,
                    expected_container_id=container_id,
                    point=point,
                    id=request_id,
                    asked_at=asked_at,
                    copied_at=group.history.copied_at,
                )
            except SandboxError as exc:
                raise HistoryError("not_started", "the restore could not be run") from exc
            finally:
                with self._state.lock:
                    # The answer holds until the writers go on.
                    group.history.use()
                    if answer:
                        group.history.last_restore = (request_id, answer)
                        restores = [*answer["ended_restores"], _own(request_id, answer)]
                        group.history.told = (
                            container_id,
                            ToldRestores(restores, answer["heard"]),
                        )
                    if answer.get("now") is not None and not answer.get("repeated"):
                        group.history.saved(answer["now"], group.history.uses, container_id)
        return answer

    def _end_lost_runs(self, group: _Group) -> list[_Member]:
        """End what the lost runs of the group left running, their CLI included, or raise.

        The next start of a member's CLI ends such processes, and a lost member has none. They
        would go on writing into the restored files. The owner's open sign-ins stay. Returns the
        members it did this for: not those of which an earlier restore found nothing left.
        """
        with self._state.lock:
            members = [(m, m.context_status == "lost") for m in group.members.values()]
        # A freed slot may be another chat's by now.
        in_use = {member.resident_slot_id for member, lost in members if not lost}
        left = [
            member
            for member, lost in members
            if lost and not member.lost_runs_ended and member.resident_slot_id not in in_use
        ]
        for member in left:
            self._reap_lost(group, member)
        return left

    def _reap_lost(self, group: _Group, member: _Member, *, only_look: bool = False) -> None:
        manager = self._state.manager
        slot = member.resident_slot_id
        try:
            manager.reap_lost_member(
                group.spec,
                slot_id=slot,
                user_uid=MEMBER_UID_BASE + slot,
                user_gid=manager.backend.gid,
                login_dir=member_login_dir(slot, member.thread_id),
                only_look=only_look,
            )
        except SandboxError as exc:
            logger.warning(
                "sandbox_lost_run_not_ended: sandbox_id=%s slot=%d stopped=%s: %s",
                group.spec.sandbox_id,
                slot,
                only_look,
                exc,
            )
            raise


@contextlib.contextmanager
def held_still(
    state: SharedSessionState,
    lifecycle: GroupLifecycleController,
    thread_id: str,
    *,
    start_seq: int | None,
    forking: bool = False,
    before_stop: Callable[[_Group], None] | None = None,
) -> Iterator[tuple[_Group, str]]:
    """The member's group and its container, running, with nothing in it changing the workspace.

    Refused while a member runs a turn. Terminals and services stop meanwhile and go on afterwards.
    Raises ``not_started`` when they could not be stopped, before the caller did anything.
    With ``forking`` the caller is a fork that holds the group's ``fork_mutex``: the requests of
    other forks only wait for it, and are not waited for.
    ``before_stop`` runs when no run can start any more and nothing is stopped yet: a stopped
    process cannot clean up before it ends.
    """
    with state.lock:
        group, _member = state.member(thread_id)
    with state.admitting(group.spec.sandbox_id):
        finish_thaw(state, group)
        lifecycle.ensure_running(group, start_seq=start_seq)
        with state.lock:
            group, _member = state.member(thread_id)
            group.lifecycle.admit(Operation.MUTATION)
            if not group.inspection.running:
                raise SessionInTransition("the sandbox has just stopped")
            if any(
                member.lease_token is not None
                or member.current_turn is not None
                or member.lost_run_closes > 0
                for member in group.members.values()
            ):
                raise SessionBusy(RUNS_NOT_ENDED)
            state.join_run_locked(group, start_seq)
            hold = group.life.begin_exclusive_locked(ExclusiveHolder.HISTORY)
            group.idle_deadline = None
            container_id = group.inspection.container_id
            slots = [member.resident_slot_id for member in group.members.values()]
            try:
                state.wait_while_locked(
                    lambda: (
                        "the workspace is still in use"
                        if any(
                            not (forking and token.startswith(FORK_TOKEN))
                            for token in group.operation_tokens
                        )
                        else None
                    ),
                    deadline=time.monotonic() + DRAIN_S,
                )
            except BaseException:
                group.life.end_exclusive_locked(hold)
                state.arm_idle_if_quiescent(group)
                raise
    try:
        try:
            if before_stop is not None:
                # A program of the history runs as a member too.
                wait_for_capture(state, group)
                before_stop(group)
            manifest = freeze_writers(
                state, group, group.spec, slots=slots, expected_container_id=container_id
            )
        except SandboxError as exc:
            with state.lock:
                group.history.use()
            raise HistoryError("not_started", "the sandbox could not be held still") from exc
        try:
            yield group, container_id
        finally:
            thaw_writers(
                state,
                group,
                slots=slots,
                manifest=manifest,
                require_exact_census=False,
                expected_container_id=container_id,
            )
    finally:
        with state.lock:
            group.life.end_exclusive_locked(hold)
            state.arm_idle_if_quiescent(group)


def _own(request_id: str, answer: dict[str, Any]) -> dict[str, Any]:
    """The restore of this ``answer``, as the program lists those that ended."""
    changes = {
        what: {"count": answer[what]["count"], "paths": answer[what]["paths"][:_NAMED]}
        for what in ("returns", "changes", "goes", "left_alone")
    }
    return {
        "id": request_id,
        "before": answer["before"],
        **changes,
        "unequal": answer["unequal"][:_NAMED],
    }


def _in_use_locked(group: _Group) -> str | None:
    """What a program of the history has to wait for, if anything."""
    return _program_runs(group) or group.lifecycle.busy_reason(Operation.MUTATION)


def _program_runs(group: _Group) -> str | None:
    return "the workspace is being saved" if group.history.running else None


def _prepares_beside(group: _Group, member: _Member) -> bool:
    """Whether another member holds a lease, and may write to the workspace while it prepares."""
    return any(
        peer is not member and peer.lease_token is not None for peer in group.members.values()
    )


def _runs_beside(group: _Group, member: _Member | None) -> bool:
    """Whether another member's run may be changing the workspace now."""
    return any(
        peer is not member
        and (
            peer.current_turn is not None
            or (peer.lease_token is not None and peer.history_lease == peer.lease_token)
        )
        for peer in group.members.values()
    )


def most_bytes(disk_limit_mib: int) -> int:
    """The room a history may take; a sandbox without a limit of its own has none to share."""
    if disk_limit_mib <= 0:
        return MOST_BYTES
    return min(MOST_BYTES, disk_limit_mib * 1024 * 1024 // DISK_SHARE)
