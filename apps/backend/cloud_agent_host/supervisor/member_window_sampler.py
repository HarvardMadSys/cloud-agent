"""Census running members' execution windows on their own clock, and park their checkpoints."""

from __future__ import annotations

import contextlib
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from cloud_agent_host.observe.parallel_window_census import take_censuses
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    import builtins

    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.drivers import DialectRuntime, HarnessTurn
    from cloud_agent_host.observe.guest_observer import (
        GuestObserverCursor,
    )
    from cloud_agent_host.observe.member_window_census import MemberWindow
    from cloud_agent_host.observe.parallel_window_census import DueCensus
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionState,
        _Group,
        _Member,
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How many windows build a checkpoint at once: each may read its guest's journal with an exec.
MAX_PARALLEL_CHECKPOINTS = 8


def _checkpoint_pool() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(
        max_workers=MAX_PARALLEL_CHECKPOINTS, thread_name_prefix="shared-member-window-checkpoint"
    )


class WindowSampler:
    """Sample member windows and build their running checkpoints."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager
        self._checkpoints = _checkpoint_pool()
        #: The windows that were open at the last tick.
        self._open: builtins.list[MemberWindow] = []

    @property
    def samples_nothing(self) -> bool:
        """Whether windows are open and the last census of each failed.

        A window without a baseline failed at its first and gets no other. A tick at which none is
        due says nothing new, and a sandbox that cannot be sampled beside one that can is no fault
        of the host.
        """
        taken = [
            window.census_taken if window.handle.baseline_taken else False for window in self._open
        ]
        known = [answer for answer in taken if answer is not None]
        return bool(known) and not any(known)

    def quiesce(self) -> None:
        """Finish the checkpoints under way; the thread that samples must have ended."""
        pool, self._checkpoints = self._checkpoints, _checkpoint_pool()
        pool.shutdown()

    def sample_open_windows(self) -> int:
        """Take one census for every member window that is due, then report due checkpoints.

        The clock is the sampler thread's, not the turn's event stream: a turn
        silent in one long tool call must still be measured and reported. A
        failed census is not retried, since a late one no longer describes its
        moment. The checkpoints are built on threads of their own: a guest that does not
        answer must not delay another's census. Returns how many windows were sampled.
        """
        now = time.monotonic()
        due: dict[str, builtins.list[DueCensus]] = {}
        opened: builtins.list[MemberWindow] = []
        asked: builtins.list[MemberWindow] = []
        with self._state.lock:
            for sandbox_id, group in self._state.groups.items():
                for member in group.members.values():
                    if (window := member.window) is None:
                        continue
                    opened.append(window)
                    if (census := window.census_due(now)) is not None:
                        asked.append(window)
                        due.setdefault(sandbox_id, []).append(
                            (window.handle, window.sampler, census)
                        )
        taken = take_censuses(list(due.values()))
        for window in asked:
            window.census_taken = window.handle.measurement_id in taken
        self._open = opened
        # After this tick's censuses, so a checkpoint folds them in.
        self._report_due_checkpoints()
        return len(asked)

    def take_reported_checkpoint(
        self, thread_id: str, turn: HarnessTurn[DialectRuntime]
    ) -> dict[str, Any] | None:
        """Take the newest checkpoint of ``turn``'s window not yet handed out, or None.

        Only the turn the window measures gets it: an abandoned turn's stalled
        stream, once it resumes, must not forward the next turn's checkpoint
        under its own attempt.
        """
        with self._state.lock:
            group = self._state.members.get(thread_id)
            member = group.members.get(thread_id) if group is not None else None
            if member is None or not member.lease_token or member.current_turn is not turn:
                return None
            window = member.window
            if window is None:
                return None
            pending = window.pending_checkpoint
            window.pending_checkpoint = None
            return pending

    def _report_due_checkpoints(self) -> None:
        """Start a checkpoint of every window whose interval has elapsed and that builds none."""
        with self._state.lock:
            members = [
                (group, member)
                for group in self._state.groups.values()
                for member in group.members.values()
            ]
        for group, member in members:
            with self._state.lock:
                window = member.window
                if window is None or window.checkpoint_running or member.lease_token is None:
                    continue
                if (report_seq := window.checkpoint_seq()) is None:
                    continue
                window.checkpoint_running = True
            self._checkpoints.submit(self._report_checkpoint, group, member, window, report_seq)

    def _report_checkpoint(
        self, group: _Group, member: _Member, window: MemberWindow, report_seq: int
    ) -> None:
        """Build one checkpoint of ``window`` unless its turn ended, then let the next one start."""
        try:
            with self._state.lock:
                if member.window is not window:
                    return  # The turn's end read the rest of the journal.
                spec, cursor = group.spec, member.observer_cursor
            with bind(sandbox_id=spec.sandbox_id):
                self._park_checkpoint(window, spec, cursor, report_seq)
        finally:
            with self._state.lock:
                window.checkpoint_running = False

    def _park_checkpoint(
        self,
        window: MemberWindow,
        spec: ChatSandboxSpec,
        cursor: GuestObserverCursor | None,
        report_seq: int,
    ) -> None:
        """Build one cumulative checkpoint of a running turn's window, and park it there."""
        try:
            duration_ms = window.duration_ms()
            # Without a cursor there is no journal fence to read from. A journal
            # that cannot be read is a gap the next checkpoint fills from the same
            # offset: the window's cursor keeps the journal from rotating.
            if cursor is not None:
                with contextlib.suppress(Exception):
                    window.consume_journal(self._manager.member_window_journal_delta, spec, cursor)
            snapshot = window.collecting_snapshot(report_seq, duration_ms=duration_ms)
            with self._state.lock:
                window.pending_checkpoint = snapshot
        except Exception:
            logger.warning(
                "member window checkpoint failed for %s",
                window.handle.measurement_id,
                extra={
                    "event": "shared_member_window_checkpoint_failed",
                    "measurement_id": window.handle.measurement_id,
                },
                exc_info=True,
            )
