"""Stopping idle sandboxes early when the server's memory runs short.

An idle sandbox keeps its memory until its idle timeout, and nothing counts it as work. Without
this, enough of them leave no room for the next chat to start. A stopped one keeps its files and
its session and starts again with the next message.
"""

from __future__ import annotations

import logging
import math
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
from cloud_agent_host.supervisor.group_history import SERVICES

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
#: How long a start may go on stopping idle sandboxes, or wait for another that does, and how
#: much of that a stop needs to begin: as long as Docker lets a container end by itself.
START_WAIT_S = 20.0
STOP_S = 10.0
#: The sweep leaves a sandbox alone that was used this recently: its owner may read the answer.
RECENT_S = 120.0
#: After a stop that returned no memory something else holds it, and the next idle sandbox would
#: be stopped for nothing. The sweep then waits this long, and a start this long.
FRUITLESS_SWEEP_S = 600.0
FRUITLESS_START_S = 60.0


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
        #: The pool as it was before the sweep's last stop, until it is read again.
        self._before: MemoryRoom | None = None
        #: When a stop last returned no memory.
        self._fruitless_at = -math.inf

    def sweep(
        self, hand_off: Callable[[StoppedFinal], None] | None
    ) -> SharedSessionDescriptor | None:
        """Stop at most one sandbox; the time to the next sweep lets its memory come back."""
        if self._probe is None or not self._one.acquire(blocking=False):
            return None
        try:
            room = self._probe.short(RECLAIM_BYTES, before=self._short, until=RECLAIMED_BYTES)
            self._short = room
            before, self._before = self._before, None
            if before is not None and not _returned(self._probe, before):
                self._note_fruitless()
            if room is None or self._waits(FRUITLESS_SWEEP_S):
                return None
            stopped = self._stop_longest_idle(room, hand_off, idle_for=RECENT_S)
            self._before = None if stopped is None else room
            return stopped
        finally:
            self._one.release()

    def before_start(self, wait_until: float | None) -> None:
        """Make room for a sandbox about to start, as far as idle ones can. Never raises.

        No stop begins that could outlast ``wait_until``, the start's own deadline.
        """
        if self._probe is None or self._probe.short(NEW_SANDBOX_BYTES) is None:
            return
        until = time.monotonic() + START_WAIT_S
        if wait_until is not None:
            until = min(until, wait_until)
        if not self._one.acquire(timeout=max(0.0, until - STOP_S - time.monotonic())):
            return
        try:
            before, self._before = self._before, None
            if before is not None:
                self._wait_for_memory(self._probe, before, until)
            while (room := self._probe.short(RECLAIM_BYTES)) is not None:
                if time.monotonic() + STOP_S > until or self._waits(FRUITLESS_START_S):
                    return
                if self._stop_longest_idle(room, self._hand_off) is None:
                    return
                self._wait_for_memory(self._probe, room, until)
        finally:
            self._one.release()

    def _wait_for_memory(self, probe: MemoryProbe, before: MemoryRoom, until: float) -> None:
        """Give a stopped sandbox time to return its memory, and note if it returned none."""
        judged = time.monotonic() + MEMORY_RETURN_S
        while not _returned(probe, before):
            now = time.monotonic()
            if now >= judged:
                self._note_fruitless()
                return
            if now >= until:
                return
            time.sleep(_POLL_S)

    def _waits(self, seconds: float) -> bool:
        return self._state.clock() < self._fruitless_at + seconds

    def _note_fruitless(self) -> None:
        self._fruitless_at = self._state.clock()
        logger.info(
            "stopping an idle shared sandbox returned no memory",
            extra={"event": "shared_chat_memory_not_returned"},
        )

    def _stop_longest_idle(
        self,
        room: MemoryRoom,
        hand_off: Callable[[StoppedFinal], None] | None,
        *,
        idle_for: float = 0.0,
    ) -> SharedSessionDescriptor | None:
        """Stop the sandbox that has been idle longest; one that refuses or fails is passed over."""
        for deadline, thread_id, generation in self._candidates(idle_for):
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

    def _candidates(self, idle_for: float = 0.0) -> list[tuple[float, str, int]]:
        """The groups idle for that long, longest idle first, those with services last.

        A start script's services start again with the sandbox. A command that a turn left in the
        background does not, so only the idle timeout ends it. An open terminal, and with it an
        open sign-in, keeps its group from being idle.
        """
        with self._state.lock:
            idle_since = self._state.clock() - idle_for
            found = sorted(
                (SERVICES in group.history.changing, group.idle_since, group.spec.sandbox_id, group)
                for group in self._state.groups.values()
                if group.inspection.running
                and group.idle_deadline is not None
                and group.idle_since <= idle_since
                and group.lifecycle.is_quiescent()
                and not self._state.is_admitting_locked(group)
                and not group.history.running
                and not _left_commands(group)
            )
            return [
                (group.idle_deadline or 0.0, next(iter(group.members)), group.spec.generation)
                for *_, group in found
            ]


def _left_commands(group: _Group) -> bool:
    """Whether a turn left a command in the background that may still run."""
    return any(thread_id in group.history.changing for thread_id in group.members)


def _returned(probe: MemoryProbe, before: MemoryRoom) -> bool:
    """Whether the pool has clearly more left than ``before``. One not read now is not judged."""
    now = next((room for room in probe.rooms() if room.name == before.name), None)
    return now is None or now.available >= before.available + MEMORY_RETURN_BYTES
