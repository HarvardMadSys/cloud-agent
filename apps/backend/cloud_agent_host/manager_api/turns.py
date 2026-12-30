"""One shared turn: the resident's events streamed as frames, and its resource report."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import queue
import threading
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse  # noqa: TC002 — FastAPI resolves it.

from cloud_agent_host.bounded_output import OutputPump, TextTail
from cloud_agent_host.cli_events.harness_event import LINE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import NativeSessionGone
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.manager_api.calls import _EndingStreamingResponse
from cloud_agent_host.manager_api.context import owner_readable
from cloud_agent_host.manager_api.routing import streams
from cloud_agent_host.observe.turn_recorder import TurnRecorder
from cloud_agent_host.supervisor.member_sessions import SharedTurnBoundaryError
from cloud_agent_shared.contract.manager_start import RUN_TURN, SharedTurnRequest
from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Generator, Iterator

    from cloud_agent_host.cli_events.harness_event import HarnessEvent
    from cloud_agent_host.drivers import HarnessTurn
    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.observe.turn_recorder import SharedTurnTelemetry
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor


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


def _event_frame(event: HarnessEvent, occurred_at: str | None, saved_session_id: str | None) -> str:
    saved = {} if saved_session_id is None else {"saved_session_id": saved_session_id}
    return _frame(
        {
            "kind": "event",
            "event_type": event.event_type,
            "payload": event.payload,
            "occurred_at": occurred_at,
            **saved,
        }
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
        recorder = TurnRecorder(thread_id)
        resources: dict[str, Any] | None = None
        # What the CLI printed last. Sent once, with the result: the runner quotes only its end,
        # and only when a turn failed and nothing else says why.
        raw_tail = TextTail()

        def observed_events() -> Iterator[tuple[HarnessEvent, str | None]]:
            for event in turn.lines():
                yield event, recorder.observe(event)

        # The pump's thread starts without ids, so each event is read with this turn's.
        events = OutputPump(
            iter(carry(functools.partial(next, observed_events(), None)), None),
            name="shared-turn-events",
        )
        try:
            while True:
                # Forwarded while the CLI is silent too, so a crash keeps the latest one.
                checkpoint = _take_reported_checkpoint(owner, thread_id, turn)
                if checkpoint is not None:
                    yield _frame({"kind": "resource_checkpoint", "turn_resources": checkpoint})
                if turn.take_question_change():
                    yield _frame({"kind": "question_changed"})
                try:
                    observed = events.get(timeout=0.25)
                except queue.Empty:
                    # Their lines are in the tail already.
                    for late in turn.overdue_events(events.queue.empty):
                        yield _event_frame(late, recorder.now(), turn.saved_session_id)
                    # Not a frame: here the thread pulling the frames learns that its stream
                    # ended.
                    yield ""
                    continue
                if observed is None:
                    break
                event, occurred_at = observed
                raw_tail.append(event.raw_line or "")
                if event.event_type == LINE:
                    # No event for the runner, so no frame. It still wakes this loop: it may be
                    # the line that asked a question, which the next round reports.
                    yield ""
                    continue
                # A manager that is killed later can no longer say it.
                yield _event_frame(event, occurred_at, turn.saved_session_id)
            result = turn.wait()
            # The activation boundary is part of success: it reaps escaped background processes
            # and normalizes shared writes, and if either fails the runner must see an error
            # frame.
            telemetry = self.close_boundary(completed=True)
            # The meter's word of the last request can come just after the CLI's own last one.
            for late in turn.metered_events():
                yield _event_frame(late, recorder.observe(late), turn.saved_session_id)
            resources = recorder.report(telemetry)
            # Without the answer: its messages went as events, and all of them in one line could
            # be longer than the runner reads.
            yield _frame(
                {
                    "kind": "result",
                    "status": result.status,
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
                    "resources": resources or recorder.report(telemetry),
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
                target=carry(self._feed), args=(loop, fed), name="shared-turn-frames", daemon=True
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

    @streams(RUN_TURN)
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
