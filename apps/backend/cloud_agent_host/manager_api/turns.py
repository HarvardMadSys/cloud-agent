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

from cloud_agent_host.bounded_output import OutputPump, TextTail
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import NativeSessionGone
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.harness_event import LINE
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.manager_api.calls import _EndingStreamingResponse
from cloud_agent_host.manager_api.context import owner_readable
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

    from cloud_agent_host.drivers import HarnessTurn
    from cloud_agent_host.harness_event import HarnessEvent
    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

logger = get_logger("cloud_agent_host.sandbox_manager")


def build_turn_resources(
    telemetry: SharedTurnTelemetry | None, tool_windows: ToolWindowTracker, *, thread_id: str
) -> dict[str, Any]:
    """The resource object one finished shared turn reports."""
    if telemetry is None:
        telemetry = SharedTurnTelemetry(
            observation=GuestObservation.unavailable("shared turn returned no process telemetry")
        )
    marks = tool_windows.apply_marks(
        telemetry.tool_marks, clock_error_s=telemetry.observation.clock_error_ns / 1_000_000_000
    )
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
    if telemetry.turn_resources is not None:
        resources["turn_resources"] = telemetry.turn_resources
    return resources


def _take_reported_checkpoint(
    supervisor: SharedChatSessionSupervisor,
    member_thread_id: str,
    member_turn: HarnessTurn[Any],
) -> dict[str, Any] | None:
    """Collect a checkpoint the sampler thread has already produced for this turn.

    Best effort: failing to forward one must not reach the turn's own event stream.
    """
    try:
        return supervisor.take_reported_checkpoint(member_thread_id, member_turn)
    except Exception:
        return None


def _frame(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":")) + "\n"


def _event_frame(event: HarnessEvent, saved_session_id: str | None) -> str:
    saved = {} if saved_session_id is None else {"saved_session_id": saved_session_id}
    return _frame(
        {"kind": "event", "event_type": event.event_type, "payload": event.payload, **saved}
    )


class _TurnStream:
    """One turn's frames, and its activation boundary, which closes once."""

    def __init__(
        self,
        owner: SharedChatSessionSupervisor,
        thread_id: str,
        token: str,
        turn: HarnessTurn[Any],
    ) -> None:
        self._owner = owner
        self._thread_id = thread_id
        self._token = token
        self._turn = turn
        # The frames' thread and the stream's end can each close it.
        self._boundary_lock = threading.Lock()
        self._boundary_closed = False

    def close_boundary(self, *, completed: bool) -> SharedTurnTelemetry | None:
        """Complete or abort the turn's activation boundary, unless it has closed already.

        A failed boundary closes too, and raises with its telemetry. Any other failure leaves
        it open, for an abort to try again.
        """
        with self._boundary_lock:
            if self._boundary_closed:
                return None
            close = self._owner.complete_turn if completed else self._owner.abort_turn
            try:
                telemetry = close(self._thread_id, self._token, self._turn)
            except SharedTurnBoundaryError:
                self._boundary_closed = True
                raise
            self._boundary_closed = True
            return telemetry

    def _failure_telemetry(self, exc: Exception) -> SharedTurnTelemetry | None:
        """Close a failed turn's boundary, if it is still open, and return its telemetry."""
        if isinstance(exc, SharedTurnBoundaryError):
            return exc.telemetry
        try:
            return self.close_boundary(completed=False)
        except SharedTurnBoundaryError as boundary_exc:
            return boundary_exc.telemetry
        except Exception:
            return None

    def frames(self) -> Generator[str, None, None]:
        """The turn's frames: its checkpoints and events, then one result or error."""
        owner, thread_id, turn = self._owner, self._thread_id, self._turn
        tool_windows = ToolWindowTracker()
        resources: dict[str, Any] | None = None
        # What the CLI printed last. Sent once, with the result: the runner quotes only its end,
        # and only when a turn failed and nothing else says why.
        raw_tail = TextTail()

        def observed_events() -> Iterator[Any]:
            for event in turn.lines():
                # At the native read boundary: backpressure must not move a tool's message
                # window past the trusted guest hook marks collected within it.
                tool_windows.observe(event.event_type, event.payload, mono=time.monotonic())
                yield event

        events = OutputPump(observed_events(), name="shared-turn-events")
        try:
            while True:
                # Forwarded while the CLI is silent too, so a crash keeps the latest one.
                checkpoint = _take_reported_checkpoint(owner, thread_id, turn)
                if checkpoint is not None:
                    yield _frame({"kind": "resource_checkpoint", "turn_resources": checkpoint})
                if turn.take_question_change():
                    yield _frame({"kind": "question_changed"})
                try:
                    event = events.get(timeout=0.25)
                except queue.Empty:
                    # Their lines are in the tail already.
                    for late in turn.overdue_events(events.queue.empty):
                        yield _event_frame(late, turn.saved_session_id)
                    # Not a frame: here the thread pulling the frames learns that its stream
                    # ended.
                    yield ""
                    continue
                if event is None:
                    break
                raw_tail.append(event.raw_line or "")
                if event.event_type == LINE:
                    # No event for the runner, so no frame. It still wakes this loop: it may be
                    # the line that asked a question, which the next round reports.
                    yield ""
                    continue
                # A manager that is killed later can no longer say it.
                yield _event_frame(event, turn.saved_session_id)
            result = turn.wait()
            # The activation boundary is part of success: it reaps escaped background processes
            # and normalizes shared writes, and if either fails the runner must see an error
            # frame.
            telemetry = self.close_boundary(completed=True)
            resources = build_turn_resources(telemetry, tool_windows, thread_id=thread_id)
            yield _frame(
                {
                    "kind": "result",
                    "status": result.status,
                    "final_output": result.final_output,
                    "exit_code": result.exit_code,
                    "native_turn_settled": result.native_turn_settled,
                    "prompt_lost": result.prompt_lost,
                    "raw_tail": raw_tail.text(),
                    # Whole: the runner masks it before it keeps its own tail, so a value the
                    # cut would split is masked first.
                    "stderr": turn.stderr_text(),
                    "resources": resources,
                }
            )
        except Exception as exc:
            telemetry = self._failure_telemetry(exc)
            yield _frame(
                {
                    "kind": "error",
                    "detail": str(exc),  # Whole, for the same reason.
                    "owner_readable": owner_readable(exc),
                    "session_gone": isinstance(exc, NativeSessionGone),
                    "resources": resources
                    or build_turn_resources(telemetry, tool_windows, thread_id=thread_id),
                }
            )
        finally:
            events.close()
            with contextlib.suppress(Exception):
                self.close_boundary(completed=False)


_Fed = str | Exception | None


class _TurnFeed:
    """A turn's frames, pulled on a thread of their own and awaited on the event loop.

    Pulled through anyio's thread pool, an idle turn would hold one of its forty tokens nearly
    all the time. This thread pulls one frame each time the response asks for one.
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
                # Aborts a turn the frames started and did not close.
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
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(fed.put_nowait, item)


class TurnRoutes:
    """The one route that runs a prompt on a member's resident process."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @route("POST", "/shared-sandboxes/{thread_id}/turn")
    async def run_shared_turn(self, thread_id: str, body: SharedTurnRequest) -> StreamingResponse:
        """Start one turn and stream its frames as NDJSON until its result or error."""
        endpoint_calls = self._context.endpoint_calls
        turn = await self._context.supervisor_call(
            lambda owner: owner.start_turn(
                thread_id,
                body.token,
                prompt=body.prompt,
                prompt_lead=body.prompt_lead,
                model=body.model,
                reasoning_effort=body.reasoning_effort,
            ),
            DriverError,
            SandboxError,
            ValueError,
            executor=self._context.container_pool,
        )

        stream = _TurnStream(self._context.supervisor, thread_id, body.token, turn)
        feed = _TurnFeed(stream.frames())

        def end_stream() -> None:
            # Closing the frames aborts a turn they started; a reader gone before they
            # started leaves it to this.
            feed.end()
            with contextlib.suppress(Exception):
                stream.close_boundary(completed=False)

        async def ended() -> None:
            # The member's turn, lease and lock must not wait for a collector. Once sealed,
            # shutdown closes the supervisor itself.
            with contextlib.suppress(HTTPException):
                await endpoint_calls.run_on(self._context.container_pool, end_stream)

        return _EndingStreamingResponse(
            feed.stream(),
            on_end=ended,
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
