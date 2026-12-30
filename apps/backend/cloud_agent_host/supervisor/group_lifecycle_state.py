"""A shared sandbox group's lifecycle state, and the only transitions that change it.

Every method ends in ``_locked``: the caller holds ``SharedSessionState.lock``, whose condition
the state notifies when a transition another caller may wait for ends. Admission stays with
``GroupLifecycle.admit``. Nothing outside this module assigns these fields.

A precondition that does not hold is logged as ``group_lifecycle_violation`` and the transition
goes on. Tests switch on strict checks (``_Checks.strict``): a violated precondition then
raises, and every transition asserts that its caller holds the lock and that the invariants
hold once it is done.
"""

from __future__ import annotations

import functools
import logging
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Concatenate, Final, Literal, ParamSpec, TypeVar

from cloud_agent_host.session_lifecycle import StaleStartFence

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_host.supervisor.shared_session_state import _LifecycleCheck

logger = logging.getLogger("cloud_agent_host.supervisor.group_lifecycle")


class _Checks:
    """Whether violations raise and every transition is checked, for tests."""

    strict = False


class LifecycleInvariantError(AssertionError):
    """A transition left an invariant broken (strict checks only)."""


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _transition(
    method: Callable[Concatenate[GroupLifecycleState, _P], _R],
) -> Callable[Concatenate[GroupLifecycleState, _P], _R]:
    """Under strict checks, require the lock before ``method`` and the invariants after it."""

    @functools.wraps(method)
    def checked(self: GroupLifecycleState, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        if not _Checks.strict:
            return method(self, *args, **kwargs)
        try:
            # Raises unless this thread holds the condition's lock; wakes no one.
            self.condition.notify(0)
        except RuntimeError:
            raise AssertionError(f"{method.__name__} ran without the state lock") from None
        result = method(self, *args, **kwargs)
        if broken := self.check_invariants():
            raise LifecycleInvariantError(f"{method.__name__} broke {', '.join(broken)}")
        return result

    return checked


class StopHolder(Enum):
    """Who holds a group's stop. Admission treats every holder as the same ``STOPPING``."""

    #: ``stop_if_idle``, under its own lifecycle check.
    STOP = "stop"
    #: Reconciliation's retry, finalization or blocked stop, under its own check.
    FINALIZE = "finalize"
    #: ``stop_all_for_shutdown``'s final archive retry.
    SHUTDOWN_RETRY = "shutdown"
    #: An administrator's archive request, from its begin until its commit or abort.
    ARCHIVE_HOLD = "archive_hold"


class ExclusiveHolder(Enum):
    """Who holds a group's exclusive workspace (the wire's ``snapshotting``)."""

    #: An environment preparation, or the resume of what an earlier freeze left stopped.
    ENVIRONMENT = "environment"
    INITIAL_ARCHIVE = "initial_archive"
    #: A restore of the workspace to an earlier state.
    HISTORY = "history"


class StartOutcome(Enum):
    """How a start ended, which decides the group's ``last_start_failed`` record."""

    COMPLETED = "completed"
    FAILED = "failed"
    #: Refused before Docker was asked (a stale start fence): nothing failed.
    REFUSED = "refused"


#: The kind of the one start hold.
START: Final = "start"

HoldKind = StopHolder | ExclusiveHolder | Literal["start"]


@dataclass(frozen=True, eq=False)
class Hold:
    """One operation in progress; only the caller that began it may end it."""

    kind: HoldKind
    #: The archive request, for :attr:`StopHolder.ARCHIVE_HOLD` only.
    request_id: str | None = None


@dataclass(frozen=True)
class FinalArchive:
    """The final archive a stop still owes."""

    members: tuple[SharedMemberManifest, ...]
    blocked: bool = False


@dataclass(frozen=True)
class OrphanFinalization:
    """An orphaned group's final archive is still to be finished."""

    marker_unreadable: bool = False


@dataclass(frozen=True)
class RunLabel:
    """The control plane's start fences of the run the group is in.

    ``start_seq`` is the highest fence of the requests this run admitted; ``unfenced`` says one
    without a fence joined it, so its checkpoint covers nothing. No request under a fence at or
    below ``sealed_seq``, the highest label of a run that ended, may start the group again.
    """

    start_seq: int | None = None
    unfenced: bool = False
    sealed_seq: int | None = None

    @property
    def checkpoint_seq(self) -> int | None:
        """The label of this run's checkpoint, or ``None`` when it covers nothing."""
        return None if self.unfenced else self.start_seq


#: The names the wire, the logs and the deletion diagnostics know the state by.
FLAG_NAMES: Final = (
    "container_lost",
    "snapshotting",
    "starting",
    "stopping",
    "initial_archive_preservation_pending",
    "stop_archive_pending",
    "stop_archive_blocked",
    "orphan_finalization_pending",
    "orphan_marker_unreadable",
    "start_archive_completion_pending",
)


@dataclass(eq=False)
class GroupLifecycleState:
    """One group's lifecycle. Read it anywhere under the lock; change it only here."""

    #: The condition of the lock every transition runs under.
    condition: threading.Condition = field(repr=False)
    start: Hold | None = None
    stop: Hold | None = None
    exclusive: Hold | None = None
    check: _LifecycleCheck | None = field(default=None, repr=False)
    #: A retry of the last stop's checkpoint that runs now. It refuses no operation: a start
    #: abandons it and goes on.
    checkpoint_retry: RunningRetry | None = field(default=None, repr=False)
    #: A failed initial archive could not rule out its durable preparation marker, and the
    #: container is not yet stopped. Only an accepted STOPPED inspection releases it.
    initial_preservation: bool = False
    last_start_failed: bool = False
    #: Set once and never cleared: a lost group never runs again.
    container_lost: bool = False
    final_archive: FinalArchive | None = None
    orphan: OrphanFinalization | None = None
    #: A proven start's marker completion failed and is retried before admission.
    start_completion_pending: bool = False
    run: RunLabel = field(default_factory=RunLabel)
    #: Advanced by every transition that supersedes an observation made without the lock.
    generation: int = 0
    #: What the next release of the exclusive workspace calls.
    _at_release: dict[str, Callable[[], None]] = field(default_factory=dict, repr=False)

    @property
    def archive_request_id(self) -> str | None:
        """The archive request holding the group's stop, if one does."""
        stop = self.stop
        if stop is not None and stop.kind is StopHolder.ARCHIVE_HOLD:
            return stop.request_id
        return None

    @property
    def final_archive_pending(self) -> bool:
        """Whether a final archive upload is owed."""
        return self.final_archive is not None

    @property
    def final_archive_blocked(self) -> bool:
        """Whether the owed final archive is blocked."""
        return self.final_archive is not None and self.final_archive.blocked

    @property
    def orphan_marker_unreadable(self) -> bool:
        """Whether the orphan's final archive marker could not be read."""
        return self.orphan is not None and self.orphan.marker_unreadable

    @property
    def final_archive_members(self) -> tuple[SharedMemberManifest, ...] | None:
        """The membership an owed final archive is for, if one is owed."""
        return None if self.final_archive is None else self.final_archive.members

    def flags(self) -> dict[str, bool]:
        """The state under the names in :data:`FLAG_NAMES`, in that order."""
        return {
            "container_lost": self.container_lost,
            "snapshotting": self.exclusive is not None,
            "starting": self.start is not None,
            "stopping": self.stop is not None,
            "initial_archive_preservation_pending": self.initial_preservation,
            "stop_archive_pending": self.final_archive_pending,
            "stop_archive_blocked": self.final_archive_blocked,
            "orphan_finalization_pending": self.orphan is not None,
            "orphan_marker_unreadable": self.orphan_marker_unreadable,
            "start_archive_completion_pending": self.start_completion_pending,
        }

    def combination(self) -> tuple[str, ...]:
        """The operations in progress with their holders, then the records and barriers."""
        parts: list[str] = []
        if self.start is not None:
            parts.append("start")
        if self.stop is not None:
            parts.append(f"stop:{_kind(self.stop)}")
        if self.exclusive is not None:
            parts.append(f"exclusive:{_kind(self.exclusive)}")
        if self.check is not None:
            parts.append("check")
        for name, held in (
            ("start_failed", self.last_start_failed),
            ("container_lost", self.container_lost),
            ("initial_preservation", self.initial_preservation),
            ("final_archive", self.final_archive_pending),
            ("final_archive_blocked", self.final_archive_blocked),
            ("orphan", self.orphan is not None),
            ("orphan_marker_unreadable", self.orphan_marker_unreadable),
            ("start_completion", self.start_completion_pending),
        ):
            if held:
                parts.append(name)
        return tuple(parts)

    def check_invariants(self) -> list[str]:
        """The invariants that this state breaks, by name."""
        broken: list[str] = []
        if self.start is not None and self.stop is not None:
            broken.append("U1")
        exclusive = self.exclusive
        if self.initial_preservation and (
            exclusive is None or exclusive.kind is not ExclusiveHolder.INITIAL_ARCHIVE
        ):
            # I5: a preserved initial archive still holds the exclusive workspace.
            broken.append("I5")
        stop = self.stop
        under_check = (StopHolder.STOP, StopHolder.FINALIZE)
        if stop is not None and stop.kind in under_check and self.check is None:
            # A stop or a reconciliation ends its stop before its check.
            broken.append("stop_under_check")
        return broken

    def _expect(self, holds: bool, violation: str) -> bool:
        """Whether a precondition holds; a violation is logged and the caller goes on."""
        if holds:
            return True
        if _Checks.strict:
            raise AssertionError(f"group lifecycle: {violation}")
        logger.warning(
            "group_lifecycle_violation: %s (combination %s)",
            violation,
            render_combination(self.combination()),
            extra={
                "event": "group_lifecycle_violation",
                "violation": violation,
                "combination": render_combination(self.combination()),
            },
        )
        return False

    def _holding_any(self) -> bool:
        return self.start is not None or self.stop is not None or self.check is not None

    @_transition
    def begin_start_locked(self) -> Hold:
        """Mark a start in progress; the caller waited out ``START_WAIT`` and admitted ``START``."""
        self._expect(self.start is None, "a start began while another was in progress")
        self._expect(self.stop is None, "a start began while the group was stopping")
        self.abandon_checkpoint_retry_locked()
        hold = Hold(START)
        self.start = hold
        return hold

    @_transition
    def end_start_locked(self, hold: Hold, outcome: StartOutcome) -> None:
        """End the caller's start, recording whether it failed unless it was refused."""
        self._expect(self.start is hold, "a start ended that is not the one in progress")
        if outcome is not StartOutcome.REFUSED:
            self.last_start_failed = outcome is StartOutcome.FAILED
        self.start = None
        self.condition.notify_all()

    @_transition
    def begin_checkpoint_retry_locked(self, retry: RunningRetry) -> None:
        """Name the ``retry`` that takes the last stop's checkpoint while nothing uses the group."""
        self._expect(self.checkpoint_retry is None, "a checkpoint retry began during another")
        self._expect(
            not self._holding_any() and self.exclusive is None,
            "a checkpoint retry began during a lifecycle operation",
        )
        self.checkpoint_retry = retry

    @_transition
    def abandon_checkpoint_retry_locked(self) -> None:
        """Tell a running checkpoint retry to stop; the caller need not wait for it."""
        if self.checkpoint_retry is not None:
            self.checkpoint_retry.abandon()

    @_transition
    def end_checkpoint_retry_locked(self, retry: RunningRetry) -> None:
        """Record that ``retry`` has ended, whether it stored the checkpoint or not."""
        self._expect(self.checkpoint_retry is retry, "a checkpoint retry ended that did not run")
        self.checkpoint_retry = None
        self.condition.notify_all()

    @_transition
    def begin_run_locked(self, start_seq: int | None) -> None:
        """Label the run a stopped group is about to start with its request's fence.

        A request under a fence at or below the ended run's label was counted in that label
        without its work being in the checkpoint, so it is refused; the control plane fences
        again.
        """
        self._expect(self.start is not None, "a run began outside a start")
        run = self.run
        sealed = run.sealed_seq
        if run.start_seq is not None and (sealed is None or run.start_seq > sealed):
            sealed = run.start_seq
            self.run = run = replace(run, sealed_seq=sealed)
        if start_seq is not None and sealed is not None and start_seq <= sealed:
            raise StaleStartFence("this request's start fence predates the group's last stop")
        self.run = replace(run, start_seq=start_seq, unfenced=start_seq is None)

    @_transition
    def join_run_locked(self, start_seq: int | None) -> None:
        """Count a request the caller admitted with ``JOIN_RUN`` in the run's label.

        A fence at or below the sealed one is not counted: a request fenced before the
        checkpoint a run was found with must not label the run as if it were covered.
        """
        run = self.run
        if start_seq is None:
            self.run = replace(run, unfenced=True)
        elif run.sealed_seq is not None and start_seq <= run.sealed_seq:
            logger.warning(
                "sandbox_run_join_below_sealed_checkpoint: start_seq=%s sealed_seq=%s "
                "run_start_seq=%s",
                start_seq,
                run.sealed_seq,
                run.start_seq,
                extra={
                    "event": "sandbox_run_join_below_sealed_checkpoint",
                    "start_seq": start_seq,
                    "sealed_seq": run.sealed_seq,
                    "run_start_seq": run.start_seq,
                },
            )
        elif run.start_seq is None or start_seq > run.start_seq:
            self.run = replace(run, start_seq=start_seq)

    @_transition
    def owe_start_completion_locked(self) -> None:
        """Record that the proven start's marker completion is still owed."""
        self._expect(self.start is not None, "a start completion was owed outside a start")
        self.start_completion_pending = True

    @_transition
    def settle_start_completion_locked(self) -> None:
        """Record that the start's marker completion finished."""
        self.start_completion_pending = False

    @_transition
    def begin_stop_locked(self, kind: StopHolder, *, check: _LifecycleCheck | None = None) -> Hold:
        """Mark the group stopping for ``kind``, under the caller's ``check`` if it holds one."""
        self._expect(self.stop is None, f"a {kind.value} stop began while the group was stopping")
        self._expect(self.start is None, f"a {kind.value} stop began while a start was in progress")
        if kind is StopHolder.SHUTDOWN_RETRY:
            self._expect(self.check is None, "a shutdown retry stop began under a lifecycle check")
        if kind in (StopHolder.STOP, StopHolder.FINALIZE):
            self._expect(
                check is not None and self.check is check,
                f"a {kind.value} stop began outside its lifecycle check",
            )
        hold = Hold(kind)
        self.stop = hold
        return hold

    @_transition
    def end_stop_locked(self, hold: Hold | None) -> None:
        """End the caller's stop; ``None`` is a caller that may not have taken one."""
        self._expect(self.stop is hold, "a stop ended that is not the one in progress")
        self.stop = None
        self.condition.notify_all()

    @_transition
    def hold_archive_locked(self, request_id: str) -> bool:
        """Hold the group's stop for ``request_id``; whether it was not held for it already."""
        held = self.stop
        if (
            held is not None
            and held.kind is StopHolder.ARCHIVE_HOLD
            and held.request_id == request_id
        ):
            return False
        self._expect(held is None, "an archive request held a group that was stopping")
        self._expect(self.start is None, "an archive request held a group that was starting")
        self.stop = Hold(StopHolder.ARCHIVE_HOLD, request_id)
        return True

    @_transition
    def release_archive_locked(self, request_id: str) -> None:
        """Release the stop ``request_id`` holds, and supersede what was observed under it."""
        self._expect(
            self.archive_request_id == request_id,
            "an archive request released a stop it does not hold",
        )
        self.stop = None
        self.generation += 1
        self.condition.notify_all()

    @_transition
    def begin_exclusive_locked(self, kind: ExclusiveHolder) -> Hold:
        """Take the exclusive workspace; the caller admitted ``MUTATION``."""
        self._expect(
            self.exclusive is None, f"{kind.value} took the exclusive workspace while it was held"
        )
        hold = Hold(kind)
        self.exclusive = hold
        return hold

    @_transition
    def end_exclusive_locked(self, hold: Hold) -> None:
        """Release the caller's exclusive workspace; a preserved one ends by a stop instead."""
        self._expect(
            self.exclusive is hold, "an exclusive workspace ended that is not the held one"
        )
        self._expect(
            not self.initial_preservation,
            "an exclusive workspace ended while the initial archive's writers are preserved",
        )
        self._release_exclusive()

    @_transition
    def at_release_locked(self, name: str, call: Callable[[], None]) -> None:
        """Have one ``call`` of each ``name`` made when the exclusive workspace held now is released.

        It runs under the lock, in whichever thread releases, and may neither wait nor raise.
        """
        self._expect(
            self.exclusive is not None, "a release was waited for, but nothing holds the workspace"
        )
        self._at_release.setdefault(name, call)

    def _release_exclusive(self) -> None:
        self.exclusive = None
        self.condition.notify_all()
        calls, self._at_release = self._at_release, {}
        for call in calls.values():
            call()

    @_transition
    def expect_exclusive_locked(self, hold: Hold) -> None:
        """Check that the caller still holds the exclusive workspace; one that lost it regains it."""
        held = self._expect(
            self.exclusive is hold,
            "an exclusive workspace was rechecked by a caller not holding it",
        )
        if not held and self.exclusive is None:
            self.exclusive = hold

    @_transition
    def preserve_initial_locked(self, hold: Hold) -> None:
        """Keep the initial archive's frozen writers until an accepted STOPPED inspection."""
        self._expect(
            hold is not None
            and self.exclusive is hold
            and hold.kind is ExclusiveHolder.INITIAL_ARCHIVE,
            "an initial archive preserved its writers without holding the exclusive workspace",
        )
        self.initial_preservation = True

    @_transition
    def release_initial_locked(self, hold: Hold) -> None:
        """Release the initial archive's preservation and its exclusive workspace."""
        self._expect(
            self.exclusive is hold,
            "an initial archive released an exclusive workspace it does not hold",
        )
        self.initial_preservation = False
        self._release_exclusive()

    @_transition
    def accepted_stopped_locked(self) -> None:
        """An accepted inspection says the container stopped: release a preserved initial archive.

        Another holder's exclusive workspace is never released here.
        """
        if not self.initial_preservation:
            return
        exclusive = self.exclusive
        held = self._expect(
            exclusive is not None and exclusive.kind is ExclusiveHolder.INITIAL_ARCHIVE,
            "an initial archive was preserved without its exclusive workspace",
        )
        self.initial_preservation = False
        if held:
            self._release_exclusive()
        self.condition.notify_all()

    @_transition
    def advance_generation_locked(self) -> int:
        """Supersede every observation made without the lock; the new generation."""
        self.generation += 1
        return self.generation

    @_transition
    def begin_check_locked(self, check: _LifecycleCheck) -> None:
        """Reserve the group for ``check``; the caller admitted ``LIFECYCLE_CHECK``."""
        self._expect(self.check is None, "a lifecycle check began while another held the group")
        self.check = check

    @_transition
    def end_check_locked(self, check: _LifecycleCheck) -> bool:
        """Release ``check`` if it still holds the group; whether it did."""
        if self.check is not check:
            return False
        stop = self.stop
        self._expect(
            stop is None or stop.kind not in (StopHolder.STOP, StopHolder.FINALIZE),
            "a lifecycle check ended while the stop it holds was in progress",
        )
        self.check = None
        self.generation += 1
        self.condition.notify_all()
        return True

    @_transition
    def mark_lost_locked(self) -> None:
        """Record that the group's container identity was lost, for good."""
        if not self.container_lost:
            self.generation += 1
        self.container_lost = True

    @_transition
    def owe_final_locked(
        self, members: tuple[SharedMemberManifest, ...], *, blocked: bool = False
    ) -> None:
        """Record the final archive a stop owes for ``members``, blocked or as it was."""
        self._expect(self._holding_any(), "a final archive was owed outside a lifecycle operation")
        self.final_archive = FinalArchive(members, blocked or self.final_archive_blocked)

    @_transition
    def refresh_final_members_locked(self, members: tuple[SharedMemberManifest, ...]) -> None:
        """Replace the membership an owed final archive is for."""
        owed = self.final_archive
        if self._expect(
            owed is not None, "final archive members were refreshed with no final archive owed"
        ):
            assert owed is not None
            self.final_archive = replace(owed, members=members)

    @_transition
    def owe_orphan_locked(self, *, marker_unreadable: bool | None = None) -> None:
        """Record that an orphan's final archive is to be finished.

        ``marker_unreadable`` ``None`` keeps what was recorded of its marker.
        """
        self._expect(
            self.check is not None or self.stop is not None,
            "an orphan finalization was owed outside a check or a stop",
        )
        if marker_unreadable is None:
            marker_unreadable = self.orphan_marker_unreadable
        self.orphan = OrphanFinalization(marker_unreadable)

    @_transition
    def marker_read_locked(self) -> None:
        """Record that the orphan's marker was read; the finalization stays owed."""
        if self.orphan is not None:
            self.orphan = OrphanFinalization(marker_unreadable=False)

    @_transition
    def settle_orphan_locked(self) -> None:
        """Record that the orphan owes no finalization."""
        self.orphan = None

    @_transition
    def settle_archive_locked(self) -> None:
        """Clear every archive barrier: the stop's lifecycle is complete."""
        self._expect(self._holding_any(), "archive barriers settled outside a lifecycle operation")
        self.final_archive = None
        self.orphan = None
        self.start_completion_pending = False


def _kind(hold: Hold) -> str:
    return hold.kind if isinstance(hold.kind, str) else hold.kind.value


def render_combination(combination: tuple[str, ...]) -> str:
    """A combination as one log value: its parts joined by ``+``, or ``idle``."""
    return "+".join(combination) or "idle"
