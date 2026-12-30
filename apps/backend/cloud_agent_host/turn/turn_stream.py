"""Relay one admitted turn's frames from the sandbox manager under the attempt's fence."""

from __future__ import annotations

import contextlib
import queue
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx

from cloud_agent_host import question_change_signals
from cloud_agent_host.bounded_output import OutputPump, TextTail
from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.error_pages import without_page, without_page_in
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.normalized_event import (
    LIFECYCLE,
    SERVER_FAILED_PREFIX,
    NormalizedEvent,
    cut_once_masked,
)
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.turn.run_failure import SANDBOX_FAILED, log_hidden_text
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.subscription_models import MODELS_LISTED
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED
from cloud_agent_shared.trajectory.stages import STAGE

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.control_plane_client import (
        ControlPlane,
    )
    from cloud_agent_host.service.attempt_lease import Heartbeater
    from cloud_agent_host.turn.startup_stages import StartupStages

# How often the control checks run while the agent is silent.
_POLL_INTERVAL_S = 0.5

# The sandbox manager's terminal frame is drained after an interrupt, so a
# cancel or timeout cannot strand the member lock or lose the resource report.
# Its lifecycle requests have the same 180 second ceiling.
_SHARED_TURN_INTERRUPT_DRAIN_S = 180.0

#: How soon a failed interrupt is asked again. A CLI answers one it receives
#: within a second, during an API retry's backoff too.
_SHARED_TURN_INTERRUPT_RETRY_S = 5.0

logger = get_logger("cloud_agent_host.runner")


class _TurnOutcome(NamedTuple):
    """What the admitted turn's stream ended with.

    ``reported_failure`` is the CLI's own last error, or else the sandbox
    manager's. The output tail is only a fallback: its last lines are whatever
    the CLI printed last, which may be an unrelated warning.
    """

    exit_code: int
    tail: str
    tool_errors: list[str]
    result_frame: dict[str, Any] | None
    reported_failure: str | None

    @property
    def session_gone(self) -> bool:
        """Whether the agent has lost the chat's session, or answered from another."""
        return isinstance(self.result_frame, dict) and self.result_frame.get("session_gone") is True

    @property
    def native_boundary(self) -> bool:
        """Whether the CLI ended the turn at its own boundary, history and process intact.

        Only a result emitted after activation cleanup proves it.
        """
        return (
            isinstance(self.result_frame, dict)
            and self.result_frame.get("kind") == "result"
            and self.result_frame.get("native_turn_settled") is True
        )

    @property
    def settled_failure(self) -> bool:
        """Whether the turn failed with its native history and process kept intact."""
        return (
            self.exit_code != 0
            and self.native_boundary
            and isinstance(self.result_frame, dict)
            and self.result_frame.get("status") == "failed"
        )

    @property
    def prompt_lost(self) -> bool:
        """Whether the CLI's history has no turn for this one, which therefore takes no number."""
        return (
            self.exit_code != 0
            and isinstance(self.result_frame, dict)
            and self.result_frame.get("prompt_lost") is True
        )

    @property
    def settled_stop(self) -> bool:
        """Whether the CLI itself ended the stopped turn, so the next message is a follow-up."""
        return self.exit_code == 130 and self.native_boundary

    @property
    def settled_timeout(self) -> bool:
        """Whether the CLI itself ended the turn its time limit stopped, as for a Stop."""
        return self.exit_code == 124 and self.native_boundary


class _Interrupter:
    """Interrupts the running turn, and asks again while the request does not land."""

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
                self._job.job_id,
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


#: What tells a report from a fragment; the control plane owns the schema. A
#: rejected report reads as a platform error, a missing one as not measured.
_TURN_RESOURCES_KEYS = (
    "measurement_id",
    "report_seq",
    "state",
    "window",
    "cpu",
    "memory",
    "storage_io",
)


def _event_as_read(
    event_type: str, payload: dict[str, Any], frame: dict[str, Any]
) -> NormalizedEvent:
    """The event of ``frame``, at the time the sandbox manager read it from the CLI.

    A time that cannot be read is not known, and never costs the event: the control plane refuses
    a whole upload for one time without a zone.
    """
    try:
        occurred_at = datetime.fromisoformat(frame["occurred_at"])
    except (LookupError, TypeError, ValueError):
        return NormalizedEvent(event_type, payload, None)
    return NormalizedEvent(event_type, payload, occurred_at if occurred_at.tzinfo else None)


def _agents_news(event: NormalizedEvent) -> dict[str, Any] | None:
    """What an agent says that the control plane acts on: its session's name, and its models."""
    said = event.payload if event.event_type == LIFECYCLE else {}
    title, runtime, models = (said.get(name) for name in ("title", "runtime", "models"))
    if said.get("phase") == SESSION_TITLE and isinstance(title, str):
        return {"session_title": title}
    listed = isinstance(runtime, str) and isinstance(models, list)
    if said.get("phase") == MODELS_LISTED and listed:
        return {"listed_models": {"runtime": runtime, "models": models}}
    return None


def _reportable_turn_resources(payload: Any) -> dict[str, Any] | None:
    """The snapshot to report; ``None`` for a turn nobody measured, never an empty one."""
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != 1
        or any(key not in payload for key in _TURN_RESOURCES_KEYS)
    ):
        return None
    return payload


def _relayed_payload(control: ControlPlane, payload: Any) -> dict[str, Any]:
    # A value the runner's limit falls in is masked before the cut.
    return cut_once_masked(payload, control.redactor) if isinstance(payload, dict) else {}


class _TurnRelay:
    """Relays one admitted turn's frames, and keeps what they say about its outcome.

    Text is masked with the attempt's redactor before any cut here.
    """

    def __init__(
        self,
        *,
        control: ControlPlane,
        heart: Heartbeater,
        interrupter: _Interrupter,
        timeout_s: float,
        on_saved_session: Callable[[str], None] | None = None,
    ) -> None:
        self._on_saved_session = on_saved_session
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
            if frame.get("kind") == "question_changed":
                hint_relay.report_question_change()
                continue
            ended = self._take_frame(frame)
            if ended is not None:
                return ended
        return self._outcome_of_result()

    def _interrupt_when_due(self, now: float) -> None:
        """Interrupt the turn on the owner's Stop or at its deadline; repeat one that failed."""
        if self._heart.cancel_requested and self._forced_exit_code is None:
            self._interrupter.send("stop")
            self._stopped_by_owner()
            self._interrupt_deadline = now + _SHARED_TURN_INTERRUPT_DRAIN_S
        if self._forced_exit_code is None and now > self._deadline:
            self._interrupter.send("timeout")
            self._forced_exit_code = 124
            self._interrupt_deadline = now + _SHARED_TURN_INTERRUPT_DRAIN_S
        self._interrupter.retry_due(now)

    def _stopped_by_owner(self) -> None:
        self._control.append_event(NormalizedEvent("lifecycle", {"phase": "cancelled_by_owner"}))
        self._forced_exit_code = 130

    def _take_frame(self, frame: dict[str, Any]) -> _TurnOutcome | None:
        """Act on one frame; the turn's outcome when the frame ends the stream."""
        kind = frame.get("kind")
        if kind == "event":
            self._relay_event(frame)
            return None
        if kind == "resource_checkpoint":
            # Strictly optional: the next one carries the same cumulative state.
            checkpoint = _reportable_turn_resources(frame.get("turn_resources"))
            if checkpoint is not None:
                with contextlib.suppress(Exception):
                    self._control.report_turn_resources(checkpoint)
            return None
        if kind == "result":
            self._result_frame = frame
            raw_tail = str(frame.get("raw_tail") or "")
            if raw_tail:
                self._tail.append(self._control.redactor.text(raw_tail))
            stderr = str(frame.get("stderr") or "")
            if stderr.strip():
                self._tail.append(self._control.redactor.tail(stderr, 2000))
            return None
        if kind == "error":
            self._result_frame = frame
            detail = without_page(str(frame.get("detail") or "shared turn failed"))
            if frame.get("session_gone") is True:
                self._agent_error = ""
                self._sandbox_error = self._control.redactor.head(detail, 900)
            elif frame.get("owner_readable") is True:
                self._sandbox_error = f"sandbox failed: {self._control.redactor.head(detail, 900)}"
            else:
                self._sandbox_error = SANDBOX_FAILED
                log_hidden_text(
                    detail,
                    error_type="turn_error",
                    stage="turn_stream",
                    job_id=self._control.job_id,
                    redactor=self._control.redactor,
                )
            return self._outcome(self._forced_exit_code or 1)
        if kind == "client_error":
            # The result may have crossed the wire before the transport failed.
            if self._result_frame is not None:
                return self._outcome_of_result()
            raise SandboxManagerError(502, str(frame.get("detail") or "shared turn failed"))
        raise SandboxManagerError(502, "shared turn returned an unknown frame")

    def _relay_event(self, frame: dict[str, Any]) -> None:
        """Relay one event of the CLI, noting a failed tool call or the CLI's own error."""
        if self._on_saved_session is not None and frame.get("saved_session_id"):
            self._on_saved_session(str(frame["saved_session_id"]))
        event_type = str(frame.get("event_type") or "")
        if event_type == STAGE:
            # Only the runner itself tells of the turn's startup.
            event_type = "raw"
        # Before the cut, which could take the page's title.
        reported = without_page_in(event_type, frame.get("payload"))
        payload = _relayed_payload(self._control, reported)
        # A call stopped on purpose, or an edit with nothing to change, did not fail.
        if (
            event_type == "tool_result"
            and payload.get("is_error")
            and payload.get("native_tool_status") not in ("cancelled", "skipped")
        ):
            content = str(payload.get("content") or "")
            self._tool_errors.append(self._control.redactor.head(content, 200))
        if event_type == "error":
            text = str(payload.get("text") or payload.get("detail") or "").strip()
            if text:
                self._agent_error = text
        if event_type:
            event = _event_as_read(event_type, payload, frame)
            self._control.append_event(event, news=_agents_news(event))

    def _outcome_of_result(self) -> _TurnOutcome:
        """The outcome of a stream that is over, by its result frame."""
        if self._result_frame is None:
            raise SandboxManagerError(502, "shared turn ended without a result")
        status = str(self._result_frame.get("status") or "failed")
        if (
            self._forced_exit_code == 124
            and status != "cancelled"
            and self._result_frame.get("native_turn_settled") is True
        ):
            # The agent finished by itself before the interrupt reached it.
            self._forced_exit_code = None
        if self._forced_exit_code is not None:
            return self._outcome(self._forced_exit_code)
        exit_code = int(self._result_frame.get("exit_code") or 0)
        if status == "cancelled":
            exit_code = 130
            # The control plane hands an owner's Stop to the sandbox manager
            # itself, so the turn can end before this runner hears of it; the
            # answer to the last upload says so.
            self._control.flush()
            if self._heart.cancel_requested:
                self._stopped_by_owner()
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
        if exit_code == self._forced_exit_code == 124:
            # A Stop that came after the time limit is the owner's word on the turn.
            if self._heart.cancel_requested:
                self._stopped_by_owner()
                exit_code = 130
            else:
                text = f"agent exceeded {self._timeout_s:.0f}s"
                self._control.append_event(NormalizedEvent("error", {"text": text}))
            self._control.flush()
        if self._agent_error:
            error = self._control.redactor.head(self._agent_error, 900)
            # The first is the host's own words, and so is one that asks for a sign-in. Admin tells
            # both kinds apart from the errors of an agent by how the message begins.
            hosts_own = error.startswith(SERVER_FAILED_PREFIX) or error.endswith(
                f"({SIGN_IN_REQUIRED})"
            )
            prefix = "" if hosts_own else "agent reported an error: "
            reported = f"{prefix}{error}"
        elif self._sandbox_error:
            reported = self._sandbox_error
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
    startup: StartupStages | None = None,
    on_frozen: Callable[[operation_profiling.Measurement], None] | None = None,
    on_saved_session: Callable[[str], None] | None = None,
) -> _TurnOutcome:
    """Relay exactly one sandbox-manager-framed member turn under its attempt fence.

    Handing the prompt over ends the ``startup`` and its measurement. ``on_saved_session`` hears of the
    session that the agent has saved the prompt in, as soon as the sandbox manager names it.
    """
    stream = supervisor.start_shared_turn(
        job.thread_id,
        token=lease_token,
        prompt=job.task_prompt,
        prompt_lead=job.prompt_lead,
        model=job.model,
        reasoning_effort=job.reasoning_effort,
        # Outlasts the execution deadline, the drain and the next control-loop poll.
        read_timeout_s=max(0.0, timeout_s) + _SHARED_TURN_INTERRUPT_DRAIN_S + _POLL_INTERVAL_S,
    )
    operation_profiling.finish(measurement, outcome="dispatched")
    if startup is not None:
        # Before ``turn_started``, which takes what this tells along.
        startup.end()
    # Queued now: the model may run past the experiment's grace period.
    if measurement is not None and on_frozen is not None:
        on_frozen(measurement)
    relay = _TurnRelay(
        control=control,
        heart=heart,
        interrupter=_Interrupter(supervisor, job, lease_token),
        timeout_s=timeout_s,
        on_saved_session=on_saved_session,
    )
    frames: OutputPump[dict[str, Any]] | None = None
    hint_relay: question_change_signals.QuestionHintRelay | None = None
    try:
        hint_relay = question_change_signals.QuestionHintRelay(control)
        # The prompt was dispatched before this response opened, and a resident
        # follow-up need not emit a native init event.
        control.append_event(
            NormalizedEvent("lifecycle", {"phase": "turn_started"}),
            news={"prompt_delivered": True},
        )
        control.flush()
        frames = OutputPump(stream.frames(), name="shared-agent-stream")
        return relay.run(frames, hint_relay)
    finally:
        if hint_relay is not None:
            hint_relay.close()
        if frames is not None:
            frames.close()
        stream.close()
