"""One shared turn: the resident's events streamed as frames, and its resource report."""

from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import threading
import time
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse  # noqa: TC002 — FastAPI resolves it.

from cloud_agent_host import question_change_signals
from cloud_agent_host.bounded_output import STDERR_TAIL_BYTES, OutputPump, utf8_tail
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.manager_api.calls import _EndingStreamingResponse
from cloud_agent_host.manager_api.context import supervisor_error
from cloud_agent_host.manager_api.models import (
    SharedTurnRequest,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent_host.manager_api.routing import route
from cloud_agent_host.observe.guest_observer import (
    GuestObservation,
    add_process_counts,
    add_process_resources,
    attribute_processes,
)
from cloud_agent_host.observe.resources import shared_member_resource_rollup
from cloud_agent_host.observe.tool_windows import (
    ToolWindowTracker,
    tool_call_rows,
    tool_time_ms,
)
from cloud_agent_host.supervisor.member_sessions import SharedTurnBoundaryError, SharedTurnTelemetry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Generator, Iterator

    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.resident_transport import ResidentTurn
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

# The sandbox manager's own logger: one line per turn's tool marks keeps its name.
logger = get_logger("cloud_agent_host.sandbox_manager")


def build_turn_resources(
    value: Any,
    tool_windows: ToolWindowTracker,
    *,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """The resource object one finished shared turn reports.

    Named and module-level so the frame a turn actually emits can be built by a
    test. The contract between this producer and the runner that reads it lived
    in two closures either side of an HTTP hop, and a hand-written frame in the
    runner's test hid a nesting change that made every real turn report
    nothing.
    """
    telemetry = (
        value
        if isinstance(value, SharedTurnTelemetry)
        else SharedTurnTelemetry(
            observation=(
                value
                if isinstance(value, GuestObservation)
                else GuestObservation.unavailable("shared turn returned no process telemetry")
            )
        )
    )
    marks = tool_windows.apply_marks(telemetry.tool_marks)
    # One line per turn: every call's pairing, lag and reason, so mark
    # adoption can be checked from the sandbox manager log without a database read.
    logger.info("tool marks thread=%s %s", thread_id, marks.describe())
    windows = tool_windows.windows()
    resources: dict[str, Any] = shared_member_resource_rollup()
    tool_calls = tool_call_rows(windows)
    processes, process_counts = attribute_processes(
        telemetry.observation,
        windows,
        windows_complete=not tool_windows.truncated,
    )
    resources.update(
        {
            "tool_calls": add_process_resources(
                add_process_counts(tool_calls, process_counts),
                processes,
                observation_complete=telemetry.observation.complete,
            ),
            "tool_calls_truncated": tool_windows.truncated,
            "tool_time_ms": (None if tool_windows.truncated else tool_time_ms(windows)),
            "process_observer": telemetry.observation.source,
            "process_observation_complete": telemetry.observation.complete,
            "process_events_lost": telemetry.observation.lost_events,
            "processes_truncated": telemetry.observation.truncated,
            "processes": processes,
        }
    )
    # The whole-turn member execution window travels beside the member
    # resource rollup rather than inside it: it is a different measurement
    # with its own endpoint, and folding it into this dict would make the
    # shared-member guard's terms ambiguous.
    if telemetry.turn_resources is not None:
        resources["turn_resources"] = telemetry.turn_resources
    return resources


def _take_reported_checkpoint(
    supervisor: SharedChatSessionSupervisor,
    member_thread_id: str,
    member_turn: ResidentTurn[Any],
) -> dict[str, Any] | None:
    """Collect a checkpoint the sampler thread has already produced for this turn.

    The sampler runs on its own clock, so a turn that emits nothing for
    a minute still gets its uploads; this only forwards what is waiting.
    A stream that outlived its turn takes nothing from the member's next
    one. Best effort by construction: a checkpoint exists so a crash
    keeps the work already measured, and a failure to forward one must
    not reach the turn's own event stream as an error.
    """
    try:
        return supervisor.take_reported_checkpoint(member_thread_id, member_turn)
    except Exception:
        return None


def _frame(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":")) + "\n"


class _TurnBoundary:
    """Whether a turn's activation boundary has closed, as completed or aborted."""

    closed = False


def _failed_turn_telemetry(
    exc: Exception,
    owner: SharedChatSessionSupervisor,
    thread_id: str,
    token: str,
    turn: ResidentTurn[Any],
    boundary: _TurnBoundary,
) -> SharedTurnTelemetry | None:
    """Close a failed turn's boundary, if it is still open, and return its telemetry."""
    telemetry = exc.telemetry if isinstance(exc, SharedTurnBoundaryError) else None
    if telemetry is not None:
        boundary.closed = True
    if not boundary.closed:
        try:
            telemetry = owner.abort_turn(thread_id, token, turn)
            boundary.closed = True
        except SharedTurnBoundaryError as boundary_exc:
            telemetry = boundary_exc.telemetry
            boundary.closed = True
        except Exception:
            telemetry = None
    return telemetry


def _turn_frames(
    owner: SharedChatSessionSupervisor,
    thread_id: str,
    token: str,
    turn: ResidentTurn[Any],
    boundary: _TurnBoundary,
) -> Generator[str, None, None]:
    """The turn's frames: its checkpoints and events, then one result or error."""
    tool_windows = ToolWindowTracker()
    resources: dict[str, Any] | None = None

    def close_resources(value: Any) -> dict[str, Any]:
        nonlocal resources
        if resources is not None:
            return resources
        resources = build_turn_resources(value, tool_windows, thread_id=thread_id)
        return resources

    def observed_events() -> Iterator[Any]:
        for event in turn.lines():
            # Timestamp at the native read boundary, before queueing:
            # backpressure must not move a tool's message window past
            # the trusted guest hook marks collected within it.
            tool_windows.observe(event.event_type, event.payload, mono=time.monotonic())
            yield event

    events = OutputPump(observed_events(), name="shared-turn-events")
    try:
        while True:
            # Sampling and forwarding must both proceed while the CLI
            # is silent. A crash should retain its latest closed
            # checkpoint even during one long tool invocation.
            checkpoint = _take_reported_checkpoint(owner, thread_id, turn)
            if checkpoint is not None:
                yield _frame({"kind": "resource_checkpoint", "turn_resources": checkpoint})
            yield from question_change_signals.question_change_frames(turn)
            try:
                event = events.get(timeout=0.25)
            except queue.Empty:
                # Not a frame: while the CLI is quiet, this is where the
                # thread pulling the frames learns that its stream ended.
                yield ""
                continue
            if event is None:
                break
            yield _frame(
                {
                    "kind": "event",
                    "event_type": event.event_type,
                    "payload": event.payload,
                    # The runner keeps only a tail of the raw lines (its
                    # ``TextTail``), so no line's bytes before its last
                    # ``STDERR_TAIL_BYTES`` can reach it: they are not sent.
                    "raw_line": (
                        None
                        if event.raw_line is None
                        else utf8_tail(event.raw_line, STDERR_TAIL_BYTES)
                    ),
                }
            )
        result = turn.wait()
        # The activation boundary is part of success, not cleanup
        # after success. It reaps escaped background processes and
        # normalizes shared writes; if either fails the runner must
        # receive an error frame instead of a result followed by an
        # opaque settle failure.
        telemetry: SharedTurnTelemetry | None = owner.complete_turn(thread_id, token, turn)
        boundary.closed = True
        resources = close_resources(telemetry)
        yield _frame(
            {
                "kind": "result",
                "status": result.status,
                "final_output": result.final_output,
                "exit_code": result.exit_code,
                "usage": result.usage,
                "raw": result.raw,
                "native_turn_settled": result.native_turn_settled,
                # All the process kept (``STDERR_TAIL_BYTES``): the runner
                # masks it before it keeps its own tail, so a value the cut
                # would split is masked first.
                "stderr": turn.stderr_text(),
                "resources": resources,
            }
        )
    except Exception as exc:
        telemetry = _failed_turn_telemetry(exc, owner, thread_id, token, turn, boundary)
        yield _frame(
            {
                "kind": "error",
                # Whole, for the same reason: the runner masks, then cuts.
                "detail": str(exc),
                "resources": close_resources(telemetry),
            }
        )
    finally:
        events.close()
        with contextlib.suppress(Exception):
            if not boundary.closed:
                owner.abort_turn(thread_id, token, turn)
                boundary.closed = True


_Fed = str | Exception | None


class _TurnFeed:
    """A turn's frames, pulled on a thread of their own and awaited on the event loop.

    The frames block: on the CLI for up to a quarter of a second at a time,
    and on the supervisor at the turn's end. Pulled through anyio's thread
    pool, an idle turn held one of its forty tokens nearly all the time, and
    every request that needed one, each request's token check among them,
    queued behind the open streams. This thread hands each frame to the loop
    instead, and an idle turn borrows nothing.

    It pulls as the pool did, one frame each time the response asks for one,
    so a turn computes no checkpoint, event or result ahead of its reader.
    """

    def __init__(self, frames: Generator[str, None, None]) -> None:
        self._frames = frames
        self._wanted = threading.Semaphore(0)
        self._ended = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    async def stream(self) -> AsyncIterator[str]:
        """Each frame as the response asks for it; the thread starts at the first."""
        loop = asyncio.get_running_loop()
        fed: asyncio.Queue[_Fed] = asyncio.Queue()
        with self._lock:
            if self._ended.is_set():
                return
            self._thread = threading.Thread(
                target=self._feed, args=(loop, fed), name="shared-turn-frames", daemon=True
            )
            self._thread.start()
        try:
            while True:
                self._wanted.release()
                item = await fed.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            # However the response stopped reading -- its reader went, its
            # task was cancelled, or the frames ended -- the thread stops.
            self._stop()

    def end(self) -> None:
        """Stop the thread and wait while it closes the frames; close unstarted ones here."""
        with self._lock:
            self._ended.set()
            thread = self._thread
        self._wanted.release()
        if thread is None:
            self._frames.close()
        else:
            thread.join()

    def _stop(self) -> None:
        self._ended.set()
        self._wanted.release()

    def _feed(self, loop: asyncio.AbstractEventLoop, fed: asyncio.Queue[_Fed]) -> None:
        outcome: Exception | None = None
        try:
            while self._is_wanted():
                frame = self._next_frame()
                if frame is None:
                    break
                self._post(loop, fed, frame)
        except Exception as exc:
            outcome = exc
        finally:
            try:
                # Closing frames left unfinished runs their own cleanup,
                # which aborts a turn they started and did not close.
                self._frames.close()
            finally:
                self._post(loop, fed, outcome)

    def _is_wanted(self) -> bool:
        self._wanted.acquire()
        return not self._ended.is_set()

    def _next_frame(self) -> str | None:
        """The next frame, or None once the frames or the stream have ended."""
        for frame in self._frames:
            if frame:
                return frame
            if self._ended.is_set():
                return None
        return None

    @staticmethod
    def _post(loop: asyncio.AbstractEventLoop, fed: asyncio.Queue[_Fed], item: _Fed) -> None:
        # A closed loop has no reader left to hand anything to.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(fed.put_nowait, item)


class TurnRoutes:
    """The one route that runs a prompt on a member's resident process."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @route("POST", "/shared-sandboxes/{thread_id}/turn")
    async def run_shared_turn(self, thread_id: str, body: SharedTurnRequest) -> StreamingResponse:
        """Start one turn and stream its frames as NDJSON until its result or error."""
        owner = self._context.require_shared_supervisor()
        endpoint_calls = self._context.endpoint_calls
        try:
            turn = await endpoint_calls.run(
                owner.start_turn,
                thread_id,
                body.token,
                prompt=body.prompt,
                model=body.model,
                reasoning_effort=body.reasoning_effort,
            )
        except (DriverError, SandboxError, ValueError) as exc:
            raise supervisor_error(exc) from exc

        boundary = _TurnBoundary()
        feed = _TurnFeed(_turn_frames(owner, thread_id, body.token, turn, boundary))

        def end_stream() -> None:
            # Ending the feed closes the frames, which aborts a turn they
            # started and did not close; a reader gone before they started
            # leaves it to this.
            feed.end()
            if not boundary.closed:
                with contextlib.suppress(Exception):
                    owner.abort_turn(thread_id, body.token, turn)

        async def ended() -> None:
            # However the response ended -- the runner's process may have
            # died -- the member's turn, lease and lock must not wait for a
            # collector. Shutdown owns the call, as it owns every lifecycle
            # call, and once sealed it closes the supervisor itself.
            with contextlib.suppress(HTTPException):
                await endpoint_calls.run(end_stream)

        return _EndingStreamingResponse(
            feed.stream(),
            on_end=ended,
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )


__all__ = ["TurnRoutes", "build_turn_resources"]
