"""Stopping idle sandboxes early when the server's memory runs short.

An idle sandbox keeps its memory until its idle timeout, and nothing counts it as work. Without
this, enough of them leave no room for the next chat to start. A stopped one keeps its files and
its session and starts again with the next message.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type
from cloud_agent_host.memory_room import (
    NEW_SANDBOX_BYTES,
    RECLAIM_BYTES,
    RECLAIMED_BYTES,
    MemoryProbe,
    MemoryRoom,
)
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.group_lifecycle_controller import (
        GroupLifecycleController,
        StoppedFinal,
    )
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionDescriptor,
        SharedSessionState,
        _Group,
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How long a stopped sandbox has to give its memory back before the next one is stopped.
MEMORY_RETURN_S = 5.0
#: How much more than before counts as that memory. A guest's comes back in one piece.
MEMORY_RETURN_BYTES = 256 * 1024 * 1024
_POLL_S = 0.1
#: How long a start may go on stopping idle sandboxes, or wait for another that does.
START_WAIT_S = 20.0


class MemoryRelief:
    """Stops one idle sandbox after another while the server's memory is short."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        probe: MemoryProbe | None,
        hand_off: Callable[[StoppedFinal], None],
    ) -> None:
        self._state = state
        self._lifecycle = lifecycle
        self._probe = probe
        self._hand_off = hand_off
        #: One stop at a time: two would both answer the same reading.
        self._one = threading.Lock()
        #: The pool the sweep stops sandboxes for, once it has begun.
        self._short: MemoryRoom | None = None

    def sweep(
        self, hand_off: Callable[[StoppedFinal], None] | None
    ) -> SharedSessionDescriptor | None:
        """Stop at most one sandbox; the time to the next sweep lets its memory come back."""
        if self._probe is None or not self._one.acquire(blocking=False):
            return None
        try:
            room = self._probe.short(RECLAIM_BYTES, before=self._short, until=RECLAIMED_BYTES)
            self._short = room
            return None if room is None else self._stop_longest_idle(room, hand_off)
        finally:
            self._one.release()

    def before_start(self) -> None:
        """Make room for a sandbox about to start, as far as idle ones can. Never raises."""
        if self._probe is None or self._probe.short(NEW_SANDBOX_BYTES) is None:
            return
        until = time.monotonic() + START_WAIT_S
        if not self._one.acquire(timeout=START_WAIT_S):
            return
        try:
            while (room := self._probe.short(RECLAIM_BYTES)) is not None:
                if time.monotonic() >= until:
                    return
                if self._stop_longest_idle(room, self._hand_off) is None:
                    return
                self._wait_for_memory(self._probe, room)
        finally:
            self._one.release()

    @staticmethod
    def _wait_for_memory(probe: MemoryProbe, before: MemoryRoom) -> None:
        until = time.monotonic() + MEMORY_RETURN_S
        while (
            (room := probe.short(RECLAIM_BYTES)) is not None
            and room.name == before.name
            and room.available < before.available + MEMORY_RETURN_BYTES
            and time.monotonic() < until
        ):
            time.sleep(_POLL_S)

    def _stop_longest_idle(
        self, room: MemoryRoom, hand_off: Callable[[StoppedFinal], None] | None
    ) -> SharedSessionDescriptor | None:
        """Stop the sandbox that has been idle longest; one that refuses or fails is passed over."""
        for deadline, thread_id, generation in self._candidates():
            try:
                stopped = self._lifecycle.stop_if_idle(
                    thread_id, generation=generation, idle_deadline=deadline, hand_off=hand_off
                )
            except (SessionBusy, SessionLeaseLost):
                continue
            except Exception as exc:
                logger.error(
                    "idle shared sandbox could not be stopped for its memory",
                    extra={
                        "event": "shared_chat_memory_stop_failed",
                        "thread_id": thread_id,
                        "generation": generation,
                        "error_type": _safe_error_type(exc),
                    },
                )
                continue
            logger.info(
                "idle shared sandbox stopped early: the server is short of memory",
                extra={
                    "event": "shared_chat_stopped_for_memory",
                    "thread_id": thread_id,
                    "generation": generation,
                    "pool": room.name,
                    "available_mib": room.available_mib,
                },
            )
            return stopped
        return None

    def _candidates(self) -> list[tuple[float, str, int]]:
        """The idle groups, longest idle first, without those with a command in the background.

        Such a command outlives its turn, so only the idle timeout ends it. An open terminal, and
        with it an open sign-in, keeps its group from being idle.
        """
        with self._state.lock:
            return sorted(
                (group.idle_deadline, next(iter(group.members)), group.spec.generation)
                for group in self._state.groups.values()
                if group.inspection.running
                and group.idle_deadline is not None
                and group.lifecycle.is_quiescent()
                and not _left_commands(group)
            )


def _left_commands(group: _Group) -> bool:
    """Whether a turn left a command in the background that may still run."""
    return any(thread_id in group.history.changing for thread_id in group.members)
