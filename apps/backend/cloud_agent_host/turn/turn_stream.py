"""Relay one admitted turn's frames from the sandbox manager under the attempt's fence."""

from __future__ import annotations

import contextlib
import queue
import time
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx

from cloud_agent_host import question_change_signals
from cloud_agent_host.bounded_output import OutputPump, TextTail
from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.drivers import LINE
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.runtimes import NormalizedEvent, cut_once_masked
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_shared import operation_profiling

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.control_plane_client import (
        ControlPlane,
    )
    from cloud_agent_host.service.attempt_lease import Heartbeater

# How often the control checks run while the agent is silent.
_POLL_INTERVAL_S = 0.5


# The sandbox manager closes guest telemetry and enforces the member activation
# boundary after an interrupt. Keep draining its terminal frame so a cancel or
# timeout cannot strand the member lock or discard the already-closed resource
# report. Sandbox Manager lifecycle requests have the same 180 second request ceiling;
# the turn stream gets the execution budget plus this drain window.
_SHARED_TURN_INTERRUPT_DRAIN_S = 180.0


#: How soon an interrupt the sandbox manager did not take is asked again. The
#: CLI answers an interrupt it receives within a second, during an API retry's
#: backoff too, so a turn still running after a Stop is one the request never
#: reached.
_SHARED_TURN_INTERRUPT_RETRY_S = 5.0

# Log records keep the name they had while all of this was runner.py.
logger = get_logger("cloud_agent_host.runner")


class _TurnOutcome(NamedTuple):
    """What the admitted turn's stream ended with (:func:`_stream_shared_agent_turn`).

    ``reported_failure`` is what the turn itself said went wrong, when it said
    anything: the Agent CLI's own last error, or else the sandbox manager's. It is the
    failure's reason; the output tail is only a fallback for when neither
    exists, because its last lines are whatever the CLI printed last -- for a
    Codex turn refused with a 403 that was a configuration warning.
    """

    exit_code: int
    tail: str
    tool_errors: list[str]
    result_frame: dict[str, Any] | None
    reported_failure: str | None

    @property
    def native_boundary(self) -> bool:
        """Whether the CLI ended the turn at its own boundary, history and process intact.

        Only a sandbox manager result emitted after activation cleanup proves
        this boundary; process death, timeout and lost streams remain LOST.
        """
        return (
            isinstance(self.result_frame, dict)
            and self.result_frame.get("kind") == "result"
            and self.result_frame.get("native_turn_settled") is True
        )

    @property
    def settled_failure(self) -> bool:
        """A failed turn whose native history and process the sandbox manager kept intact.

        A terminal native API error can leave its history and process intact.
        """
        return (
            self.exit_code != 0
            and self.native_boundary
            and isinstance(self.result_frame, dict)
            and self.result_frame.get("status") == "failed"
        )

    @property
    def settled_stop(self) -> bool:
        """A stopped turn the CLI ended at its own boundary, history and process intact.

        The driver saw the CLI's own end of the interrupted turn (Claude Code
        writes its ``result`` after the interruption marker), so the next
        message continues the native session like any follow-up.
        """
        return self.exit_code == 130 and self.native_boundary


class _Interrupter:
    """Interrupts the running turn, and asks again while the request does not land.

    A Stop that never reaches the CLI leaves it running until the drain gives
    up on it and the chat is lost, so a failed request is logged and, while
    the turn is being stopped, sent again.
    """

    def __init__(self, supervisor: SandboxManagerClient, job: ClaimedJob, token: str) -> None:
        self._supervisor = supervisor
        self._job = job
        self._token = token
        self._reason = ""
        self._retry_at: float | None = None

    def send(self, reason: str) -> None:
        """Ask the sandbox manager to interrupt the turn, once now."""
        self._reason = reason
        try:
            self._supervisor.interrupt_shared(self._job.thread_id, token=self._token)
        except Exception as exc:  # the stream decides the outcome; this only logs
            status = (
                exc.status_code
                if isinstance(exc, SandboxManagerError)
                else exc.response.status_code
                if isinstance(exc, httpx.HTTPStatusError)
                else None
            )
            logger.warning(
                "shared_turn_interrupt_failed job_id=%s reason=%s error_type=%s status=%s",
                getattr(self._job, "job_id", None),
                reason,
                type(exc).__name__,
                status,
                extra={"event": "shared_turn_interrupt_failed"},
            )
            self._retry_at = time.monotonic() + _SHARED_TURN_INTERRUPT_RETRY_S
            return
        self._retry_at = None

    def retry_due(self, now: float) -> None:
        """Send a failed interrupt again once its retry is due."""
        if self._retry_at is not None and now >= self._retry_at:
            self.send(self._reason)


#: The top-level keys a turn summary must carry before this host will post it.
#: The control plane owns the authoritative schema; this is only the check
#: that says "a report, not a fragment", so a producer bug cannot post a body
#: that the endpoint would reject as malformed. A rejected report is worse
#: than an absent one: it reads as a platform error instead of a measurement
#: that was never taken.
_TURN_RESOURCES_KEYS = (
    "measurement_id",
    "report_seq",
    "state",
    "window",
    "cpu",
    "memory",
    "storage_io",
)


def _report_checkpoint_quietly(control: Any, payload: dict[str, Any]) -> None:
    """Report one running checkpoint, never letting it disturb the stream.

    A checkpoint exists so a crashed turn keeps the work it already did. That
    makes it strictly optional at the time it is taken: if the report cannot
    be delivered, the next checkpoint and the final snapshot carry the same
    cumulative state, so a failure here must not surface as a turn error.
    """
    with contextlib.suppress(Exception):
        control.report_turn_resources(payload)


def _reportable_turn_resources(payload: Any) -> dict[str, Any] | None:
    """Return the snapshot to post, or None when there is nothing honest to send.

    ``None`` is a real answer, not a failure: a turn whose sandbox manager returned no
    summary was not measured, and a synthesized empty snapshot would store
    "this turn used nothing" -- a claim nobody made. The attempt's
    resource row already says "no member totals were attributed", so silence
    here leaves the two consistent.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") != 1:
        return None
    if any(key not in payload for key in _TURN_RESOURCES_KEYS):
        return None
    return payload


def _relayed_payload(control: ControlPlane, payload: Any) -> dict[str, Any]:
    """A frame's ``payload`` as its event relays it: each field left to the runner masked, then cut.

    The sandbox manager sends such a field whole, or cut far past its limit
    with the truncation notice, and names its limit
    (:func:`~cloud_agent_host.runtimes.events.cut_by_runner`), so a value the
    limit falls in is masked before the cut.
    """
    return cut_once_masked(payload, control.redactor) if isinstance(payload, dict) else {}


class _TurnRelay:
    """Relays one admitted turn's frames, and keeps what they say about its outcome.

    Text is masked with the attempt's redactor before any cut here, and the
    tail holds only masked text, so a later cut of it keeps no part of a value.
    """

    def __init__(
        self,
        *,
        job: ClaimedJob,
        control: ControlPlane,
        heart: Heartbeater,
        interrupter: _Interrupter,
        timeout_s: float,
    ) -> None:
        self._job = job
        self._control = control
        self._heart = heart
        self._interrupter = interrupter
        self._timeout_s = timeout_s
        self._deadline = time.monotonic() + timeout_s
        self._tail = TextTail()
        self._tool_errors: list[str] = []
        self._result_frame: dict[str, Any] | None = None
        self._forced_exit_code: int | None = None
        self._interrupt_deadline: float | None = None
        self._agent_error: str | None = None
        self._sandbox_error: str | None = None

    def run(
        self,
        frames: OutputPump[dict[str, Any]],
        hint_relay: question_change_signals.QuestionHintRelay,
    ) -> _TurnOutcome:
        """Relay frames until the turn ends, checking the lease, a Stop and the deadline."""
        while True:
            if self._heart.lease_lost or self._control.lease_lost or hint_relay.lease_lost:
                self._interrupter.send("lease_lost")
                raise LeaseLost("lease lost while the shared Agent CLI was running")
            now = time.monotonic()
            self._interrupt_when_due(now)
            if self._interrupt_deadline is not None and now > self._interrupt_deadline:
                return self._outcome(self._forced_exit_code or 1)
            try:
                frame = frames.get(timeout=_POLL_INTERVAL_S)
            except queue.Empty:
                continue
            except Exception as exc:
                if self._result_frame is not None:
                    break
                raise SandboxManagerError(502, self._control.redactor.head(str(exc), 1000)) from exc
            if frame is None:
                break
            kind = question_change_signals.question_change_frame_kind(frame, hint_relay, self._job)
            if kind is None:
                continue
            ended = self._take_frame(kind, frame)
            if ended is not None:
                return ended
        return self._outcome_of_result()

    def _interrupt_when_due(self, now: float) -> None:
        """Interrupt the turn on the owner's Stop or at its deadline; repeat one that failed."""
        if self._heart.cancel_requested and self._forced_exit_code is None:
            self._interrupter.send("stop")
            self._control.append_event(
                NormalizedEvent("lifecycle", {"phase": "cancelled_by_owner"})
            )
            self._forced_exit_code = 130
            self._interrupt_deadline = now + _SHARED_TURN_INTERRUPT_DRAIN_S
        if self._forced_exit_code is None and now > self._deadline:
            self._interrupter.send("timeout")
            self._control.append_event(
                NormalizedEvent("error", {"text": f"agent exceeded {self._timeout_s:.0f}s"})
            )
            self._forced_exit_code = 124
            self._interrupt_deadline = now + _SHARED_TURN_INTERRUPT_DRAIN_S
        self._interrupter.retry_due(now)

    def _take_frame(self, kind: str, frame: dict[str, Any]) -> _TurnOutcome | None:
        """Act on one frame; the turn's outcome when the frame ends the stream."""
        if kind == "event":
            self._relay_event(frame)
            return None
        if kind == "resource_checkpoint":
            # A running checkpoint, not a terminal frame. It is reported
            # as `collecting` so a crash keeps the work measured up to
            # here; the closing snapshot carries the same counters and the
            # higher sequence, which is what supersedes this one.
            checkpoint = _reportable_turn_resources(frame.get("turn_resources"))
            if checkpoint is not None:
                _report_checkpoint_quietly(self._control, checkpoint)
            return None
        if kind == "result":
            self._result_frame = frame
            stderr = str(frame.get("stderr") or "")
            if stderr.strip():
                # The sandbox manager sends all it kept: it is cut once masked.
                self._tail.append(self._control.redactor.tail(stderr, 2000))
            return None
        if kind == "error":
            self._result_frame = frame
            # The sandbox manager sends the whole reason. The output tail
            # keeps its end, where a failure's last message is, and the
            # failure quotes its start; each is cut once masked.
            detail = str(frame.get("detail") or "shared turn failed")
            self._tail.append(self._control.redactor.tail(detail, 2000))
            self._sandbox_error = detail
            return self._outcome(self._forced_exit_code or 1)
        if kind == "client_error":
            # The result may already have crossed the wire before the
            # transport failed. Preserve that terminal frame rather than
            # converting a completed activation into an opaque 502.
            if self._result_frame is not None:
                return self._outcome_of_result()
            raise SandboxManagerError(502, str(frame.get("detail") or "shared turn failed"))
        raise SandboxManagerError(502, "shared turn returned an unknown frame")

    def _relay_event(self, frame: dict[str, Any]) -> None:
        """Relay one event of the CLI, noting a failed tool call or the CLI's own error."""
        raw_line = frame.get("raw_line")
        if isinstance(raw_line, str):
            self._tail.append(self._control.redactor.text(raw_line))
        event_type = str(frame.get("event_type") or "")
        payload = _relayed_payload(self._control, frame.get("payload"))
        # A call stopped on purpose, such as by the owner's Stop, did
        # not fail, nor did an edit that had nothing to change.
        if (
            event_type == "tool_result"
            and payload.get("is_error")
            and payload.get("native_tool_status") not in ("cancelled", "skipped")
        ):
            content = str(payload.get("content") or "")
            self._tool_errors.append(self._control.redactor.head(content, 200))
        if event_type == "error":
            # Each driver reports its CLI's own failure this way: a
            # Claude error result, Codex's final error, pi's failed
            # prompt or agent end, OpenCode and Kilo's session error.
            text = str(payload.get("text") or payload.get("detail") or "").strip()
            if text:
                self._agent_error = text
        if event_type and event_type != LINE:
            self._control.append_event(NormalizedEvent(event_type, payload))

    def _outcome_of_result(self) -> _TurnOutcome:
        """The outcome of a stream that is over, by its result frame."""
        if self._result_frame is None:
            raise SandboxManagerError(502, "shared turn ended without a result")
        if self._forced_exit_code is not None:
            return self._outcome(self._forced_exit_code)
        status = str(self._result_frame.get("status") or "failed")
        exit_code = int(self._result_frame.get("exit_code") or 0)
        if status == "cancelled":
            exit_code = 130
            # The control plane hands an owner's Stop to the sandbox manager
            # itself, so the turn can end before this runner hears of it. The
            # answer to the last upload says whether that is what happened.
            self._control.flush()
            if self._heart.cancel_requested:
                self._control.append_event(
                    NormalizedEvent("lifecycle", {"phase": "cancelled_by_owner"})
                )
        elif status != "completed" and exit_code == 0:
            exit_code = 1
        if self._tool_errors:
            failed = len(self._tool_errors)
            detail = f"{failed} tool call failed" if failed == 1 else f"{failed} tool calls failed"
            summary = {"detail": detail, "first": self._tool_errors[0]}
            self._control.append_event(NormalizedEvent("error", summary))
        return self._outcome(exit_code)

    def _outcome(self, exit_code: int) -> _TurnOutcome:
        # Events the control plane could not record fail the turn before its outcome counts.
        self._control.flush()
        if self._agent_error:
            reported = (
                f"agent reported an error: {self._control.redactor.head(self._agent_error, 900)}"
            )
        elif self._sandbox_error:
            reported = f"sandbox failed: {self._control.redactor.head(self._sandbox_error, 900)}"
        else:
            reported = None
        return _TurnOutcome(
            exit_code, self._tail.text(), self._tool_errors, self._result_frame, reported
        )


def _stream_shared_agent_turn(
    *,
    supervisor: SandboxManagerClient,
    job: ClaimedJob,
    control: ControlPlane,
    heart: Heartbeater,
    lease_token: str,
    timeout_s: float,
    measurement: operation_profiling.Measurement | None = None,
    on_frozen: Callable[[operation_profiling.Measurement], None] | None = None,
) -> _TurnOutcome:
    """Relay exactly one sandbox-manager-framed member turn under its attempt fence.

    Handing the prompt to the supervisor closes the startup measurement:
    everything after that point is model execution, which the design keeps in a
    separate post-dispatch fragment. The caller marks the ``prompt_dispatch``
    boundary immediately before this call, so the handoff is one stage in the
    startup timeline rather than a stage of its own after it.
    """
    stream = supervisor.start_shared_turn(
        job.thread_id,
        token=lease_token,
        prompt=job.task_prompt,
        model=job.model,
        reasoning_effort=job.reasoning_effort,
        # Keep a quiet stream open through the watchdog's execution deadline
        # and terminal-resource drain, including its next control-loop poll.
        read_timeout_s=max(0.0, timeout_s) + _SHARED_TURN_INTERRUPT_DRAIN_S + _POLL_INTERVAL_S,
    )
    operation_profiling.finish(measurement, outcome="dispatched")
    # Queued here, not when the turn ends. The prompt has been handed over and
    # the startup is complete and frozen, so the sample exists now -- while the
    # model may run for another hour. Waiting would both delay an operator's
    # view of it and, on a long enough turn, deliver it after the experiment's
    # grace period, which the endpoint correctly refuses.
    if measurement is not None and on_frozen is not None:
        on_frozen(measurement)
    relay = _TurnRelay(
        job=job,
        control=control,
        heart=heart,
        interrupter=_Interrupter(supervisor, job, lease_token),
        timeout_s=timeout_s,
    )
    frames: OutputPump[dict[str, Any]] | None = None
    hint_relay: question_change_signals.QuestionHintRelay | None = None
    try:
        hint_relay = question_change_signals.QuestionHintRelay(
            control, getattr(job, "job_id", None)
        )
        # The sandbox manager admits and dispatches the prompt before opening this
        # response stream. Resident follow-ups need not emit a native init
        # event, so store this shared boundary before waiting for CLI output.
        control.append_event(NormalizedEvent("lifecycle", {"phase": "turn_started"}))
        control.flush()
        frames = OutputPump(stream.frames(), name="shared-agent-stream")
        return relay.run(frames, hint_relay)
    finally:
        if hint_relay is not None:
            hint_relay.close()
        if frames is not None:
            frames.close()
        stream.close()
