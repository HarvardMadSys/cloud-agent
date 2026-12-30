"""Stopping idle sandboxes early when the server's memory runs short.

An idle sandbox keeps its memory until its idle timeout, and nothing counts it as work. Without
this, enough of them leave no room for the next chat to start. A stopped one keeps its files and
its session and starts again with the next message.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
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
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.group_lifecycle_controller import (
        GroupLifecycleController,
        HandedOffStop,
    )
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionDescriptor,
        SharedSessionState,
        _Group,
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How long a stopped sandbox has to give its memory back before the next one is stopped.
MEMORY_RETURN_S = 5.0
#: How much more than before counts as that memory. An idle agent's CLI alone holds more.
MEMORY_RETURN_BYTES = 64 * 1024 * 1024
_POLL_S = 0.1
#: How long a start may go on stopping idle sandboxes, or wait for another that does.
START_WAIT_S = 20.0
#: How long a sandbox has to end by itself. Only then does Docker kill it, which most stops never
#: come to. It bounds no stop: one that Docker does not answer takes as long as its request may.
STOP_GRACE_S = 10.0
#: The sweep leaves a sandbox alone that was used this recently: its owner may read the answer.
RECENT_S = 120.0
#: After this many stops in a row that returned no memory, something else holds it, and the next
#: idle sandbox would be stopped for nothing. Stops for that pool then pause this long, twice as
#: long after each further one, up to a limit that is lower for a start that needs the room.
FRUITLESS_STOPS = 2
FRUITLESS_PAUSE_S = 30.0
MAX_SWEEP_PAUSE_S = 600.0
MAX_START_PAUSE_S = 60.0
#: A pool that has lost this much since then is asked again before the pause ends.
FELL_FURTHER_BYTES = 256 * 1024 * 1024


@dataclass
class _Fruitless:
    """The stops in a row that returned no memory to one pool."""

    stops: int
    #: When the last one was, and what the pool had left then.
    at: float
    available: int

    def pauses(self, room: MemoryRoom, now: float, limit: float) -> bool:
        """Whether no further sandbox is stopped for ``room`` yet."""
        if self.stops < FRUITLESS_STOPS or room.available < self.available - FELL_FURTHER_BYTES:
            return False
        pause = FRUITLESS_PAUSE_S * 2 ** min(self.stops - FRUITLESS_STOPS, 10)
        return now < self.at + min(pause, limit)


class MemoryRelief:
    """Stops one idle sandbox after another while the server's memory is short."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        probe: MemoryProbe | None,
        hand_off: Callable[[HandedOffStop], None],
    ) -> None:
        self._state = state
        self._lifecycle = lifecycle
        self._probe = probe
        self._hand_off = hand_off
        #: One stop at a time: two would both answer the same reading.
        self._one = threading.Lock()
        #: The pool the sweep stops sandboxes for, once it has begun.
        self._short: MemoryRoom | None = None
        #: By the pool's name; one whose last stop returned memory is not in it.
        self._fruitless: dict[str, _Fruitless] = {}

    def sweep(
        self, hand_off: Callable[[HandedOffStop], None] | None
    ) -> SharedSessionDescriptor | None:
        """Stop at most one sandbox, and give its memory time to come back."""
        if self._probe is None or not self._one.acquire(blocking=False):
            return None
        try:
            room = self._probe.short(RECLAIM_BYTES, before=self._short, until=RECLAIMED_BYTES)
            self._short = room
            if room is None:
                self._fruitless.clear()  # the next shortage may have another cause
                return None
            if self._pauses(room, MAX_SWEEP_PAUSE_S):
                return None
            stopped = self._stop_longest_idle(room, hand_off, idle_for=RECENT_S)
            if stopped is not None:
                self._judge(self._probe, room)
            return stopped
        finally:
            self._one.release()

    def before_start(self, wait_until: float | None) -> None:
        """Make room for a sandbox about to start, as far as idle ones can. Never raises.

        ``wait_until`` is the start's own deadline. One stop is made however near that is: without
        room the start would fail.
        """
        if self._probe is None or self._probe.short(NEW_SANDBOX_BYTES) is None:
            return
        now = time.monotonic()
        until = now + START_WAIT_S
        if wait_until is not None:
            until = max(now + STOP_GRACE_S, min(until, wait_until))
        if not self._one.acquire(timeout=until - now):
            return
        try:
            while (room := self._probe.short(RECLAIM_BYTES)) is not None:
                if self._pauses(room, MAX_START_PAUSE_S):
                    return
                if self._stop_longest_idle(room, self._hand_off) is None:
                    return
                self._judge(self._probe, room)
                if time.monotonic() + STOP_GRACE_S > until:
                    return
        finally:
            self._one.release()

    def _judge(self, probe: MemoryProbe, before: MemoryRoom) -> None:
        """Wait for a stopped sandbox's memory, and note whether any came back.

        Done right after the stop, before another sandbox takes what came back.
        """
        until = time.monotonic() + MEMORY_RETURN_S
        while (now := _read(probe, before.name)) is not None:
            if now.available >= before.available + MEMORY_RETURN_BYTES:
                break
            if time.monotonic() >= until:
                last = self._fruitless.get(before.name)
                self._fruitless[before.name] = _Fruitless(
                    1 if last is None else last.stops + 1, self._state.clock(), now.available
                )
                logger.info(
                    "stopping an idle shared sandbox returned no memory",
                    extra={"event": "shared_chat_memory_not_returned", "pool": before.name},
                )
                return
            time.sleep(_POLL_S)
        self._fruitless.pop(before.name, None)

    def _pauses(self, room: MemoryRoom, limit: float) -> bool:
        last = self._fruitless.get(room.name)
        if last is None:
            return False
        if room.available >= last.available + MEMORY_RETURN_BYTES:
            del self._fruitless[room.name]  # the memory came back later than it was waited for
            return False
        return last.pauses(room, self._state.clock(), limit)

    def _stop_longest_idle(
        self,
        room: MemoryRoom,
        hand_off: Callable[[HandedOffStop], None] | None,
        *,
        idle_for: float = 0.0,
    ) -> SharedSessionDescriptor | None:
        """Stop the sandbox that has been idle longest; one that refuses or fails is passed over."""
        for sandbox_id, deadline, thread_id, generation in self._candidates(idle_for):
            with bind(sandbox_id=sandbox_id):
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

    def _candidates(self, idle_for: float = 0.0) -> list[tuple[str, float, str, int]]:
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
                (
                    group.spec.sandbox_id,
                    group.idle_deadline or 0.0,
                    next(iter(group.members)),
                    group.spec.generation,
                )
                for *_, group in found
            ]


def _left_commands(group: _Group) -> bool:
    """Whether a turn left a command in the background that may still run."""
    return any(thread_id in group.history.changing for thread_id in group.members)


def _read(probe: MemoryProbe, name: str) -> MemoryRoom | None:
    """The pool ``name`` as it is now, or ``None`` if it cannot be read."""
    return next((room for room in probe.rooms() if room.name == name), None)
