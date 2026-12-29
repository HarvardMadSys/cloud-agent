"""The stages of a turn's startup, and the one small recorder that times them.

``startup`` lasts from the claim until the prompt has reached the agent. The runner's stages have it
as their parent. The sandbox manager's have the runner's stage whose call made them, which is
``supervisor_acquire`` or ``resident_start``, and so have the runner's own steps inside a stage.

:class:`StageLog` times them for the trajectory in every turn, and for the profiler while it
measures. It has no run, no deadline and no switch.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Protocol

from cloud_agent_shared.trajectory.spans import whole_ms

if TYPE_CHECKING:
    from collections.abc import Iterator

STARTUP: Final = "startup"
#: The type of event by which a runner tells of them, for as long as hosts send events.
STAGE: Final = "stage"
#: The host service's, before the turn has a process.
CLAIM: Final = "claim"
#: The clone of a new chat's source, on a thread of its own. It may overlap the runner's stages,
#: which otherwise follow one another.
CLONE: Final = "clone"

#: Every stage there is. A name that is not here is kept beside its span and does not name it.
STAGE_NAMES: Final = frozenset(
    {
        STARTUP,
        CLAIM,
        CLONE,
        # The runner's.
        "preflight",
        "handover",
        "validate",
        "reserve",
        "supervisor_acquire",
        "sandbox_running",
        "terminal_suspend",
        "initial_archive_status",
        "workspace_reset",
        "checkout",
        "workspace_permissions",
        "native_workspace_resume",
        "uploads",
        "initial_archive",
        "runtime_preflight",
        "agent_network",
        "environment",
        "terminal_resume",
        "resident_start",
        "sign_in_wait",
        "prompt_admission",
        "prompt_dispatch",
        # The runner's inside ``checkout``.
        "source_wait",
        "source_import",
        # The sandbox manager's. The runner has the last three inside ``agent_network`` too.
        "host_rules",
        "container_create",
        "group_network_wait",
        "group_network",
        "container_start",
        "guest_network_check",
        "host_rules_recheck",
        "cli_spawn",
        "network_ensure",
        "guest_network_sync",
        "guest_network_read",
    }
)
#: The facts of ``startup``: its path, and what it did to the container, the agent's process and the
#: workspace.
STARTUP_FACTS: Final = ("startup_path", "container_action", "resident_action", "workspace_action")

#: More than one call to the sandbox manager has.
MAX_STAGES: Final = 64

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


class Clock(Protocol):
    """What a :class:`StageLog` reads the time from."""

    def time(self) -> float:
        """Return seconds from the wall clock epoch."""
        ...

    def monotonic_ns(self) -> int:
        """Return elapsed nanoseconds, which never go back."""
        ...


@dataclass(slots=True)
class TimedStage:
    """One stage, in nanoseconds of the monotonic clock."""

    name: str
    began_ns: int
    #: The stage that it ran inside.
    within: TimedStage | None = None
    ended_ns: int | None = None
    failed: bool = False


#: The stage that this thread is in.
_IN: Final[ContextVar[TimedStage | None]] = ContextVar("startup_stage", default=None)


class StageLog:
    """When each stage of one piece of work began, how long it took and whether it failed.

    A stage is inside the one that its thread is in. The wall clock is read once: every later
    time is that one and what the monotonic clock says has passed, so a clock that is set does not
    change a length.
    """

    def __init__(self, clock: Clock = time) -> None:
        """Read the time from ``clock``."""
        self._clock = clock
        self._epoch_us = int(clock.time() * 1_000_000) - clock.monotonic_ns() // 1000
        self._stages: list[TimedStage] = []

    def now(self) -> datetime:
        """The time by this log's clock."""
        return self._moment(self._clock.monotonic_ns())

    @contextmanager
    def stage(self, name: str) -> Iterator[TimedStage]:
        """Time one stage, which failed if it raises."""
        timed = TimedStage(name, self._clock.monotonic_ns(), _IN.get())
        if len(self._stages) < MAX_STAGES:
            self._stages.append(timed)
        entered = _IN.set(timed)
        try:
            yield timed
        except BaseException:
            timed.failed = True
            raise
        finally:
            timed.ended_ns = self._clock.monotonic_ns()
            _IN.reset(entered)

    def take(self) -> list[dict[str, Any]]:
        """What :meth:`told` says, which this then no longer holds."""
        told = self.told()
        self._stages = [stage for stage in self._stages if stage.ended_ns is None]
        return told

    def told(self) -> list[dict[str, Any]]:
        """The stages that are over, as JSON values, each after the one it was inside.

        ``within`` is the place of that one in the list. ``state`` is there only for a stage that
        failed.
        """
        over = [stage for stage in [*self._stages] if stage.ended_ns is not None]
        places = {id(stage): place for place, stage in enumerate(over)}
        told = []
        for stage in over:
            began, ended = self._moment(stage.began_ns), self._moment(stage.ended_ns or 0)
            entry: dict[str, Any] = {
                "name": stage.name,
                "started_at": began.isoformat(timespec="milliseconds"),
                "duration_ms": whole_ms(ended) - whole_ms(began),
            }
            if stage.within is not None and id(stage.within) in places:
                entry["within"] = places[id(stage.within)]
            if stage.failed:
                entry["state"] = "failed"
            told.append(entry)
        return told

    def _moment(self, monotonic_ns: int) -> datetime:
        return _EPOCH + timedelta(microseconds=self._epoch_us + monotonic_ns // 1000)
