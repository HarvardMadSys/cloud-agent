"""Census running members' execution windows on their own clock, and park their checkpoints."""

from __future__ import annotations

import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.observe.parallel_window_census import take_censuses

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
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


class WindowSampler:
    """Sample member windows and build their running checkpoints."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager

    def sample_open_windows(self) -> int:
        """Take one census for every member window that is due, then report due checkpoints.

        The clock is the sampler thread's, not the turn's event stream: a turn
        silent in one long tool call must still be measured and reported. A
        failed census is not retried, since a late one no longer describes its
        moment. Returns how many windows were sampled.
        """
        now = time.monotonic()
        due: dict[str, builtins.list[DueCensus]] = {}
        with self._state.lock:
            for sandbox_id, group in self._state.groups.items():
                for member in group.members.values():
                    if (window := member.window) is not None and (
                        census := window.census_due(now)
                    ) is not None:
                        due.setdefault(sandbox_id, []).append(
                            (window.handle, window.sampler, census)
                        )
        take_censuses(list(due.values()))
        # After this tick's censuses, so a checkpoint folds them in.
        self._report_due_checkpoints()
        return sum(len(censuses) for censuses in due.values())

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
        """Park a checkpoint on every window whose interval has elapsed."""
        with self._state.lock:
            due = [
                (member, window, group.spec, member.observer_cursor, report_seq)
                for group in self._state.groups.values()
                for member in group.members.values()
                if (window := member.window) is not None
                and member.lease_token is not None
                and (report_seq := window.checkpoint_seq()) is not None
            ]
        for member, window, spec, cursor, report_seq in due:
            with self._state.lock:
                if member.window is not window:
                    continue  # Its turn ended, and the final report reads the journal.
            self._report_checkpoint(window, spec, cursor, report_seq)

    def _report_checkpoint(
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
