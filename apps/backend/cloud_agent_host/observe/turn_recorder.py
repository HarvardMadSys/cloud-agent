"""What one shared turn did and when, gathered while it streams and reported when it ends.

:class:`TurnRecorder` is the one place a turn's measurements come together. It stamps each event
as it is read, keeps the tool calls' windows, and builds the report from them and from what the
guest observed. Every time in it comes from one :class:`~.turn_clock.TurnClock`.

Recording never fails a turn: what could not be measured is left empty, and a list that was cut
says so.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.observe.guest_observer import (
    GuestObservation,
    add_process_counts,
    add_process_resources,
    attribute_processes,
)
from cloud_agent_host.observe.resources import shared_member_resource_rollup
from cloud_agent_host.observe.tool_windows import ToolWindowTracker, tool_call_rows, tool_time_ms
from cloud_agent_host.observe.turn_clock import TurnClock

if TYPE_CHECKING:
    from cloud_agent_host.cli_events.harness_event import HarnessEvent
    from cloud_agent_host.observe.tool_windows import ToolMark

logger = get_logger("cloud_agent_host.sandbox_manager")


@dataclass(frozen=True)
class SharedTurnTelemetry:
    """Kernel process events and exact hook marks closed at one turn boundary."""

    observation: GuestObservation
    tool_marks: tuple[ToolMark, ...] = ()
    #: The whole-turn member execution window; None is "not measured here", never a zero.
    turn_resources: dict[str, Any] | None = None


class TurnRecorder:
    """Records one turn of ``thread_id``, from its first event to its report."""

    def __init__(self, thread_id: str, *, clock: TurnClock | None = None) -> None:
        self._thread_id = thread_id
        self._clock = clock or TurnClock.start()
        self._tools = ToolWindowTracker()

    def observe(self, event: HarnessEvent) -> str | None:
        """Note one event as it is read; when it happened.

        Called at the native read, before any queue: a slow reader of the turn's stream must not
        move an event's time, or a tool's window past the hook marks collected within it. The
        same reading stamps the event and bounds the tool call it opens or closes.
        """
        mono = time.monotonic() if event.mono is None else event.mono
        self._tools.observe(event.event_type, event.payload, mono=mono)
        return self._clock.utc(mono)

    def now(self) -> str | None:
        """This moment on the turn's timeline, for an event the host composed itself."""
        return self._clock.utc(time.monotonic())

    def report(self, telemetry: SharedTurnTelemetry | None) -> dict[str, Any]:
        """The resource object the finished turn reports."""
        observation = (
            GuestObservation.unavailable("shared turn returned no process telemetry")
            if telemetry is None
            else telemetry.observation
        )
        marks = self._tools.apply_marks(
            () if telemetry is None else telemetry.tool_marks,
            clock_error_s=observation.clock_error_ns / 1_000_000_000,
        )
        logger.info("tool marks thread=%s %s", self._thread_id, marks.describe())
        windows = self._tools.windows()
        truncated = self._tools.truncated
        processes, process_counts = attribute_processes(
            observation, windows, clock=self._clock, windows_complete=not truncated
        )
        tool_calls = add_process_resources(
            add_process_counts(tool_call_rows(windows, clock=self._clock), process_counts),
            processes,
            observation_complete=observation.complete,
        )
        report: dict[str, Any] = {
            **shared_member_resource_rollup(),
            "tool_calls": tool_calls,
            "tool_calls_truncated": truncated,
            "tool_time_ms": None if truncated else tool_time_ms(windows),
            "process_observer": observation.source,
            "process_observation_complete": observation.complete,
            "process_events_lost": observation.lost_events,
            "processes_truncated": observation.truncated,
            "processes": processes,
        }
        if telemetry is not None and telemetry.turn_resources is not None:
            report["turn_resources"] = telemetry.turn_resources
        return report
