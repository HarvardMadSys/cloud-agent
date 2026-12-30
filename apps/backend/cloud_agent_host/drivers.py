"""Driver → Session → Turn: the contract the supervisor drives an Agent CLI through.

Each CLI's package under **runtimes/** is its dialect layer and holds the live session
that speaks its protocol; :mod:`cloud_agent_host.runtimes.live` maps each CLI to its
session. This module holds the contract and the base classes the sessions share.

Synchronous by design: the runner is threaded, while the resident transport keeps each
CLI's live input channel open and multiplexes turn events back into this contract.
"""

from __future__ import annotations

import contextlib
import copy
import json
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Any, Generic, Literal, Protocol, TypeVar

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_connection import (
    EMPTY_RUNTIME_MCP_CONFIG,
    ExactBaseUrl,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
)
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.line_guard import events_or_raw_line
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    NormalizedEvent,
    one_of,
)
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.cli_events.request_meter import MeterRecord, TurnMeter
from cloud_agent_host.cli_events.stream_deltas import DeltaBatcher, StreamDelta
from cloud_agent_host.cli_events.unreadable_fields import unreadable_text
from cloud_agent_host.container.sandbox import STATE_MOUNT_TARGET
from cloud_agent_host.driver_errors import (
    DriverError,
    QuestionWriteRefused,
    StaleActivationWrite,
)
from cloud_agent_host.native_process_input import NativeProcessInput
from cloud_agent_shared.event_payloads import parsed_cli_line, subagent_owned
from cloud_agent_shared.log_context import LogIds
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.shared_protocol import (
    INPUT_PROCESS_GONE,
    INPUT_REFUSED,
    INPUT_TURN_ENDED,
    INPUT_UNSUPPORTED,
    USER_MESSAGE_EVENT,
)
from cloud_agent_shared.subscription_models import MODELS_LISTED, listed_models

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_host.shortened_record import ShortenedRecord


class DialectRuntime(Protocol):
    """The dialect surface the driver, session and turn layers actually use."""

    name: str

    def parse_event(self, line: str) -> NormalizedEvent | None:
        """Map one output line to its normalized event, or ``None``."""
        ...

    def overdue_previews(self) -> list[dict[str, Any]]:
        """The gathered pieces of an answer whose time has come."""
        ...

    def start_turn(self) -> None:
        """Forget what an earlier turn left unfinished."""
        ...


class ResidentLiveRuntime(DialectRuntime, Protocol):
    """The live contract the JSON-resident runtimes share.

    Claude's ``prepare_live`` has a different signature, so its sessions name
    :class:`ClaudeCodeRuntime` directly.
    """

    session_id: str | None

    def prepare_live(
        self,
        *,
        workdir: str,
        model: str,
        model_base_url: ExactBaseUrl,
        credential: str,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        session_state_dir: str | None = None,
        resume_session_id: str | None,
        activation_dir: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build the argv and environment a resident live process starts with."""
        ...

    def shorten_line(self, start: str) -> str | ShortenedRecord | None:
        """See :meth:`AgentRuntime.shorten_line`."""
        ...


_RuntimeT = TypeVar("_RuntimeT", bound=DialectRuntime)
_RuntimeT_co = TypeVar("_RuntimeT_co", bound=DialectRuntime, covariant=True)
_LiveRuntimeT = TypeVar("_LiveRuntimeT", bound=ResidentLiveRuntime)

# Floor events around every turn: the runner's control-flow signal, not stream rows.
TURN_STARTED = "turn_started"
TURN_COMPLETED = "turn_completed"
TURN_FAILED = "turn_failed"


#: How much of a process's stderr a diagnostic quotes.
STDERR_DIAGNOSTIC_CHARS = 500


def stderr_diagnostic(stderr: str, secrets: Mapping[str, str]) -> str:
    """The end of ``stderr`` on one line, masked first: a cut could keep part of a secret."""
    return " ".join(SecretRedactor(secrets).text(stderr).split())[-STDERR_DIAGNOSTIC_CHARS:]


class SessionStateUnavailable(DriverError):
    """The retained native state or session locator is unavailable."""


@dataclass(frozen=True)
class InputOutcome:
    """Whether a running turn holds a message, and if not, which shared word says why.

    Once the model is shown it, the turn's stream carries a ``USER_MESSAGE_EVENT``.
    """

    accepted: bool
    reason: str | None = None


@dataclass(frozen=True)
class PendingInput:
    """A message the owner chose to send into a running turn."""

    message_id: str
    text: str


@dataclass(frozen=True)
class _PendingQuestion:
    """One native request's private responder and its public question snapshot."""

    native_key: str
    snapshot: dict[str, Any]
    #: Writes ``(answers, reject)`` once the callable, asked under the process's writer
    #: lock, still admits it.
    respond: Callable[[dict[str, list[str]], bool, Callable[[], bool]], None]

    @property
    def request_id(self) -> str:
        return self.snapshot["request_id"]


@dataclass(frozen=True)
class _QuestionAnswerClaim:
    """A one-shot reservation removed from the public question set before I/O."""

    token: object
    pending: _PendingQuestion
    answers: dict[str, list[str]]
    reject: bool


def _valid_answers(questions: list[dict[str, Any]], answers: dict[str, list[str]]) -> bool:
    if set(answers) != {question["id"] for question in questions}:
        return False
    for question in questions:
        selected = answers[question["id"]]
        if (
            not selected
            or len(selected) > (20 if question["multiple"] else 1)
            or len(set(selected)) != len(selected)
            or any(not value.strip() or len(value) > 10_000 for value in selected)
        ):
            return False
        labels = {option["label"] for option in question["options"]}
        if not question["allow_custom"] and not labels.issuperset(selected):
            return False
    return True


#: How many requests a turn may leave unanswered. A CLI waits for each answer, so a turn has
#: one open, or a few when agents or tool calls that run side by side ask at once.
MAX_OPEN_QUESTIONS = 32


def question_choices(value: Any, *, dialect: str) -> list[dict[str, Any]]:
    """Read native questions without giving their identifiers transport authority."""
    if not isinstance(value, list) or not value or len(value) > 10:
        return []
    questions: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, native in enumerate(value):
        if not isinstance(native, dict):
            return []
        question_id = native.get("id") if dialect == "codex" else str(index)
        text, header = native.get("question"), native.get("header")
        if (
            not isinstance(question_id, str)
            or not question_id
            or len(question_id) > 128
            or question_id in ids
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > 10_000
            or not isinstance(header, str)
            or len(header) > 1_000
        ):
            return []
        ids.add(question_id)
        choices = native.get("options")
        if choices is None and dialect == "codex":
            choices = []
        if not isinstance(choices, list) or len(choices) > 20:
            return []
        options: list[dict[str, str]] = []
        for option in choices:
            if not isinstance(option, dict):
                return []
            label, description = option.get("label"), option.get("description", "")
            if (
                not isinstance(label, str)
                or not label.strip()
                or len(label) > 1_000
                or not isinstance(description, str)
                or len(description) > 10_000
            ):
                return []
            options.append({"label": label, "description": description})
        questions.append(
            {
                "id": question_id,
                "header": header,
                "question": text,
                "multiple": native.get("multiSelect") is True
                if dialect == "claude"
                else native.get("multiple") is True,
                "options": options,
                "allow_custom": dialect == "claude"
                or native.get("isOther") is True
                or (dialect == "codex" and not options)
                or (dialect == "http" and native.get("custom", True) is not False),
            }
        )
    return questions


def user_message_event(pending: PendingInput, *, raw_line: str) -> HarnessEvent:
    """The stream event saying the turn took ``pending`` at this point."""
    return HarnessEvent(
        USER_MESSAGE_EVENT,
        {"text": pending.text, "pending_message_id": pending.message_id},
        raw_line=raw_line,
    )


#: Prefix of the request id a Codex steer is sent under: a reply arriving after its turn
#: settled is recognised by it and dropped, not read as the next turn's protocol error.
STEER_REQUEST_PREFIX = "steer"
#: The same for an interrupt, whose refusal arrives late whenever the interrupt did.
INTERRUPT_REQUEST_PREFIX = "interrupt"


@dataclass(frozen=True)
class TurnInput:
    """One user turn: the prompt, the model, and how hard to think about it."""

    prompt: str
    model: str
    #: ``None`` is Auto. Fixed at spawn like the model, so changing it restarts the session.
    reasoning_effort: str | None = None
    #: How many characters of the platform's notes, and then of the list of attached
    #: files, come before the owner's own words in the prompt.
    prompt_lead: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class TurnResult:
    """The platform-facing outcome of one turn.

    ``status == "completed"`` guarantees a non-empty ``final_output``.
    """

    status: Literal["completed", "failed", "cancelled"]
    final_output: str
    exit_code: int
    # The CLI returned a native turn boundary, even if the request failed.
    native_turn_settled: bool = False
    # The CLI ended the turn without keeping its prompt, so its history has no such turn.
    prompt_lost: bool = False

    def __post_init__(self) -> None:
        if self.status == "completed" and not self.final_output.strip():
            raise ValueError("a completed turn must carry a non-empty final_output")


@dataclass(frozen=True)
class LaunchContext:
    """Everything a session needs that is not the turn itself."""

    workdir: str
    model_base_url: ExactBaseUrl
    credential: str
    base_env: dict[str, str] = field(default_factory=dict)
    mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG
    #: Provider-state root inside the retained container.
    state_dir: str | None = None
    session_state_dir: str = STATE_MOUNT_TARGET
    #: The platform's spawn into the sandbox, with a live stdin.
    spawn_live: Callable[[list[str], dict[str, str]], SandboxProcess] | None = None
    #: Member-private tmpfs root for generated provider configuration.
    activation_dir: str | None = None
    #: Installs Claude's passive hooks in the filesystem the CLI will read.
    install_tool_hooks: Callable[[dict[str, Any]], None] | None = None
    #: The member-private directory the CLI keeps its launch settings in
    #: (``MemberLaunch.config_dir``); ``None`` for a CLI without one.
    member_config_dir: str | None = None
    #: For a CLI that takes them in its live protocol rather than its argv.
    platform_instructions: str = ""
    #: Where a member on its owner's own vendor sign-in keeps that login; ``None`` for a
    #: member on a model connection.
    member_login_dir: str | None = None
    #: The model's context size in tokens, as its provider lists it; ``None`` if unknown.
    model_context_length: int | None = None
    #: The model connection of a process that only makes a fork (``ResidentLaunch.only_forks``), at
    #: the revision of its key; empty for a process that serves turns.
    forks_on: str = ""
    #: Whether the deployment keeps that login across its owner's chats.
    keeps_sign_in: bool = False
    #: The CLI version this member runs, which decides the flags a launch may pass.
    runtime_version: str | None = None
    #: Whether the deployment provides the model connection, so that the key is not the owner's.
    provided: bool = False
    #: Every value this launch brings into the sandbox, masked in quoted diagnostics.
    secrets: dict[str, str] = field(default_factory=dict, repr=False)
    #: The conversation and the sandbox, for the log lines of threads that last as long as the
    #: process. Never a turn's ids: the process serves many.
    log_ids: LogIds = field(default_factory=LogIds)


class CommandsLeft(Enum):
    """Which commands in the background keep running once a turn has ended."""

    #: None: the end of the turn ends every process that started during it.
    NONE = "none"
    #: Those earlier turns left; the turn's own end with it.
    EARLIER = "earlier"
    #: Those earlier turns left, and those this turn started.
    ALL = "all"


class HarnessTurn(Generic[_RuntimeT]):
    """One executing turn: its event stream, cancellation, and result."""

    def __init__(self, session: HarnessSession[_RuntimeT], process: SandboxProcess) -> None:
        self._session = session
        self._process = process
        self._runtime = session.runtime
        self._cancelled = False
        self._cancel_lock = threading.Lock()
        self._final_messages: list[str] = []
        self._final_held = HeldOutput("answer")
        #: Counts the ids of the turn's calls and streams once for each place that keeps them:
        #: a few hundred bytes for a call, so there is room for tens of thousands.
        self.ids_held = HeldOutput("tool calls")
        self._result: TurnResult | None = None
        self._questions_lock = threading.Lock()
        self._answer_claims: set[object] = set()
        # The requests offered to the owner, by request id; those a claim or the CLI's
        # own acknowledgement still concerns, by native key; and every key ever seen.
        self._questions: dict[str, _PendingQuestion] = {}
        self._question_records: dict[str, _PendingQuestion] = {}
        self._question_keys: set[str] = set()
        # All that the turn asked: an answered question keeps its key, and its record until
        # the CLI acknowledges the answer, which Claude never does.
        self._questions_held = HeldOutput("questions")
        self._questions_closed = False
        self._questions_changed = False
        #: Held from when a line is read until all its events have gone to whoever reads
        #: :meth:`lines`.
        self._line_lock = threading.Lock()
        self._turn_meter = TurnMeter()

    def remember_question(
        self,
        native_key: str,
        questions: list[dict[str, Any]],
        respond: Callable[[dict[str, list[str]], bool, Callable[[], bool]], None],
        *,
        kept: str = "",
    ) -> None:
        """Register a request while the stream keeps reading the active turn.

        ``kept`` is the text ``respond`` keeps of the request besides ``questions``.
        """
        with self._questions_lock:
            if self._questions_closed or self._cancelled or native_key in self._question_keys:
                return
            if len(self._questions) >= MAX_OPEN_QUESTIONS:
                raise DriverError(
                    f"the agent left more than {MAX_OPEN_QUESTIONS} questions unanswered"
                )
            for text in (native_key, json.dumps(questions), kept):
                self._questions_held.hold(text)
            self._question_keys.add(native_key)
            self._offer_question_locked(
                _PendingQuestion(native_key, {"questions": questions}, respond)
            )

    def _offer_question_locked(self, pending: _PendingQuestion) -> None:
        """Offer ``pending`` under a fresh request id."""
        request_id = uuid.uuid4().hex
        offered = replace(pending, snapshot={**pending.snapshot, "request_id": request_id})
        self._question_records[pending.native_key] = offered
        self._questions[request_id] = offered
        self._questions_changed = True

    def take_question_change(self) -> bool:
        """Whether the offered questions changed since the last call."""
        with self._questions_lock:
            changed, self._questions_changed = self._questions_changed, False
            return changed

    def _clear_questions(self, *, invalidate_activation: bool = True) -> None:
        with self._questions_lock:
            self._questions_closed = True
            self._questions_changed = self._questions_changed or bool(self._questions)
            self._questions.clear()
            self._question_records.clear()
            self._question_keys.clear()
            self._questions_held.clear()
            self._answer_claims.clear()
        if invalidate_activation:
            self._session.end_activation(self)

    @property
    def cancelled(self) -> bool:
        """Whether a Stop has claimed this turn."""
        return self._cancelled

    def _begin_cancel(self) -> bool:
        """Claim the one cancellation attempt without holding a lock over I/O."""
        with self._cancel_lock:
            if self._cancelled:
                return False
            self._cancelled = True
            return True

    def forget_question(self, native_key: str, *, expected: _PendingQuestion | None = None) -> None:
        """Drop the request the CLI resolved or withdrew itself."""
        with self._questions_lock:
            pending = self._question_records.get(native_key)
            if pending is None or (expected is not None and pending is not expected):
                return
            del self._question_records[native_key]
            if self._questions.pop(pending.request_id, None) is not None:
                self._questions_changed = True

    def _restore_question(self, pending: _PendingQuestion) -> None:
        """A bridge POST failed: offer a fresh token unless the CLI resolved it meanwhile."""
        with self._questions_lock:
            if self._question_records.get(pending.native_key) is pending:
                self._offer_question_locked(pending)

    def pending_questions(self) -> list[dict[str, Any]]:
        """Read this turn's unanswered requests; snapshots cannot mutate the CLI input."""
        with self._questions_lock:
            return [copy.deepcopy(question.snapshot) for question in self._questions.values()]

    def claim_question_answer(
        self, request_id: str, answers: dict[str, list[str]], *, reject: bool = False
    ) -> _QuestionAnswerClaim | InputOutcome:
        """Validate and reserve a pending request without performing transport I/O."""
        with self._questions_lock:
            if self._questions_closed or self._cancelled or self._result is not None:
                return InputOutcome(False, INPUT_TURN_ENDED)
            pending = self._questions.get(request_id)
            if pending is None:
                return InputOutcome(False, INPUT_REFUSED)
            if not reject and not _valid_answers(pending.snapshot["questions"], answers):
                return InputOutcome(False, INPUT_REFUSED)
            del self._questions[request_id]
            self._questions_changed = True
            token = object()
            self._answer_claims.add(token)
            return _QuestionAnswerClaim(token, pending, copy.deepcopy(answers), reject)

    def deliver_question_answer(self, claim: _QuestionAnswerClaim) -> InputOutcome:
        """Write a claimed answer with no supervisor or question-state lock held."""
        pending = claim.pending
        with self._questions_lock:
            if (
                claim.token not in self._answer_claims
                or self._cancelled
                or self._result is not None
            ):
                return InputOutcome(False, INPUT_TURN_ENDED)

        def admit() -> bool:
            # Called under the process's writer lock: a question withdrawn, restored or
            # replaced meanwhile must not authorize this write.
            with self._questions_lock:
                valid = (
                    claim.token in self._answer_claims
                    and not self._cancelled
                    and self._result is None
                    and self._question_records.get(pending.native_key) is pending
                )
                self._answer_claims.discard(claim.token)
                return valid

        try:
            pending.respond(claim.answers, claim.reject, admit)
        except StaleActivationWrite:
            return InputOutcome(False, INPUT_TURN_ENDED)
        except QuestionWriteRefused:
            return InputOutcome(False, INPUT_REFUSED)
        except (DriverError, OSError):
            # The kernel may have accepted a prefix, so the request stays consumed:
            # offering it again could deliver the answer twice.
            return InputOutcome(False, INPUT_PROCESS_GONE)
        finally:
            with self._questions_lock:
                self._answer_claims.discard(claim.token)
        # The native-key record stays until the runtime acknowledges the answer or reports
        # a pre-delivery failure, and suppresses a duplicate native request meanwhile.
        return InputOutcome(True)

    def lines(self) -> Iterator[HarnessEvent]:
        """Yield this turn's events up to its boundary, for the sandbox manager.

        Ahead of each line's events, what the member's request meter recorded since the line
        before: a prefix as its request is sent, before any answer, and each request as it ends.
        """
        yield from self.opening_events()
        try:
            for line in self.raw_lines():
                with self._line_lock:
                    yield from self.metered_events()
                    yield from self.events_for_line(line)
                    yield from self._events_due()
        except Exception:
            with self._line_lock:
                yield from self.metered_events()
                yield from self.flush_events()
            raise
        yield from self.metered_events()

    def metered_events(self) -> list[HarnessEvent]:
        """What the member's request meter recorded since the last call, as this turn's events."""
        return self._turn_meter.events(self.meter_records())

    def overdue_events(self, caught_up: Callable[[], bool]) -> list[HarnessEvent]:
        """The updates that a limit on their number held back and whose time has come.

        For the thread that takes the events of :meth:`lines` from the one reading them, while
        the CLI is silent: its next line may be minutes away. None while a line is being read,
        or while ``caught_up`` says that an event of an earlier line is still to be taken.
        """
        if not self._line_lock.acquire(blocking=False):
            return []
        try:
            return self._events_due() if caught_up() else []
        finally:
            self._line_lock.release()

    def _events_due(self) -> list[HarnessEvent]:
        """The same, unless the turn was stopped or its last line has come."""
        # The last line closes the turn's questions.
        return [] if self._cancelled or self._questions_closed else self._held_back_events()

    def _held_back_events(self) -> list[HarnessEvent]:
        return [HarnessEvent(RAW, piece) for piece in self._runtime.overdue_previews()]

    def iter_events(self) -> Iterator[HarnessEvent]:
        """Yield the turn's events between its floor events."""
        yield HarnessEvent(TURN_STARTED)
        yield from self.opening_events()
        try:
            for line in self.raw_lines():
                yield from self.events_for_line(line)
        except Exception:
            yield from self.flush_events()
            raise
        yield self.finish_event()

    @property
    def saved_session_id(self) -> str | None:
        """See :attr:`HarnessSession.saved_session_id`."""
        return self._session.saved_session_id

    def opening_events(self) -> list[HarnessEvent]:
        """What the session learned before this turn's first line."""
        return self._session.take_opening_events()

    def events_for_line(self, line: str) -> list[HarnessEvent]:
        """Every event one stdout line stands for; usually exactly one."""
        raise NotImplementedError

    def flush_events(self) -> list[HarnessEvent]:
        """Rows still gathered from earlier lines; none unless a driver batches."""
        return []

    def event_for_line(self, line: str) -> HarnessEvent:
        """Map one stdout line to its event; :data:`LINE` when there is none."""
        event = self._runtime.parse_event(line)
        if event is None:
            return HarnessEvent(LINE, raw_line=line)
        self._keep_answer(event)
        return HarnessEvent(event.event_type, dict(event.payload or {}), raw_line=line)

    def _keep_answer(self, event: NormalizedEvent | HarnessEvent) -> None:
        """Keep the text of a message of the conversation's own for the turn's result."""
        if event.event_type != MESSAGE or subagent_owned(event.payload):
            return
        text = str((event.payload or {}).get("text", ""))
        if text.strip():
            self._final_held.hold(text)
            self._final_messages.append(text)

    def raw_lines(self) -> Iterator[str]:
        """The transport's line stream, for callers that pump on their own thread."""
        raise NotImplementedError

    def stderr_text(self) -> str:
        """Whatever the harness wrote to stderr, once it has exited."""
        return self._process.stderr_text()

    def meter_records(self) -> list[MeterRecord]:
        """The member request meter's records this turn's process read since the last call."""
        return self._process.meter_records()

    def interrupt(self) -> None:
        """Stop this turn now."""
        raise NotImplementedError

    def inject(self, text: str, *, message_id: str) -> InputOutcome:
        """Hand ``text`` to this running turn, as the owner's next message in it.

        Called from a thread other than the one reading the turn's stream.
        """
        raise NotImplementedError

    def inject_before_stream(self, text: str, *, message_id: str) -> InputOutcome:
        """:meth:`inject` for a caller whose return is what lets the stream be read.

        Waiting for an answer only the stream can read would hold up the turn.
        """
        return self.inject(text, message_id=message_id)

    def wait(self) -> TurnResult:
        """Wait for exit and return the contract-checked result."""
        raise NotImplementedError

    def commands_left(self) -> CommandsLeft:
        """What the end of this turn leaves running, asked once its stream has ended."""
        return CommandsLeft.NONE

    def finish_event(self) -> HarnessEvent:
        """The floor event describing how this turn ended."""
        result = self.wait()
        if result.status == "completed":
            return HarnessEvent(TURN_COMPLETED, {"final_output": result.final_output})
        return HarnessEvent(TURN_FAILED, {"status": result.status, "exit_code": result.exit_code})

    def _build_result(self, exit_code: int) -> TurnResult:
        if self._cancelled:
            return TurnResult(status="cancelled", final_output="", exit_code=exit_code)
        if exit_code != 0:
            return TurnResult(status="failed", final_output="", exit_code=exit_code)
        final = "\n\n".join(self._final_messages).strip()
        if not final:
            # A tool-only run still owes the owner a line, explicit about being synthesized.
            final = "(the agent finished without a closing message)"
        return TurnResult(status="completed", final_output=final, exit_code=exit_code)


class HarnessSession(Generic[_RuntimeT]):
    """Common state for a live Agent CLI session."""

    def __init__(self, driver: LiveDriver[_RuntimeT], context: LaunchContext) -> None:
        self._driver = driver
        self._context = context
        self._closed = False
        self._process: SandboxProcess | None = None
        # Turns, interrupts and mid-turn messages write from different threads.
        self._input_writer: NativeProcessInput | None = None
        self.retire_after_turn = False
        # What the owner's sign-in offers, as the CLI listed it at start; reported once.
        self._listed_models: tuple[str, ...] = ()

    @property
    def on_subscription(self) -> bool:
        """Whether the CLI runs on its owner's own vendor sign-in."""
        return isinstance(self._context.model_base_url, SubscriptionBaseUrl)

    @property
    def on_owner_key(self) -> bool:
        """Whether the CLI's requests go out with a key that its owner saved."""
        return not self.on_subscription and not self._context.provided

    def list_models(self, values: list[object]) -> None:
        """Keep the models the CLI just listed, for the next turn to report.

        On a model connection the CLI lists only what the platform gave it.
        """
        if self.on_subscription:
            self._listed_models = listed_models(values)

    @property
    def listed_models(self) -> tuple[str, ...]:
        """The models listed and not yet reported, for a start that failed to carry."""
        return self._listed_models

    def take_listed_models(self) -> HarnessEvent | None:
        """The ``lifecycle`` event reporting the listed models, once per listing."""
        models, self._listed_models = self._listed_models, ()
        if not models:
            return None
        return HarnessEvent(
            LIFECYCLE,
            {"phase": MODELS_LISTED, "runtime": self.runtime.name, "models": list(models)},
        )

    def take_opening_events(self) -> list[HarnessEvent]:
        """What the CLI's start told, reported once: the models it listed."""
        listed = self.take_listed_models()
        return [] if listed is None else [listed]

    @property
    def runtime(self) -> _RuntimeT:
        """The dialect adapter this session speaks through."""
        return self._driver.runtime

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has ended this session."""
        return self._closed

    @property
    def saved_session_id(self) -> str | None:
        """The session a new process can go on with, though its first turn has not ended.

        Named once the agent's files hold the chat's first prompt. Named earlier only for an agent
        that refuses to resume a session without it (``session_gone``): one that opened an empty
        session instead would seem to remember the chat. That a resume succeeds proves nothing;
        look for the prompt in the next request to the model.
        """
        return None

    @property
    def leaves_commands(self) -> bool:
        """Whether commands of the agent's can still run once the CLI's process has ended."""
        return False

    def reserve(self) -> bool:
        """Whether the process can take the next turn, which is about to start.

        A session that may end an idle process by itself no longer does so after this.
        """
        return self.process_alive()

    def turn_finished(self) -> None:
        """A settled turn leaves the live session ready for another turn."""

    def end_activation(self, turn: HarnessTurn[Any]) -> None:
        """Fence future native writes from one completed activation."""
        del turn

    def close(self) -> None:
        """Mark a session closed; concrete transports release their process."""
        self._closed = True

    def stderr_text(self) -> str:
        """Return bounded process diagnostics when this session owns one."""
        return ""

    def process_exit_code(self) -> int | None:
        """Return a resident process status when this session owns one."""
        return None

    def ensure_started(
        self, *, model: str, reasoning_effort: str | None, deadline: float | None = None
    ) -> None:
        """Start the resident process and prove it is ready for a turn.

        A process that has not answered by ``deadline``, on the monotonic clock, is killed.
        """
        raise NotImplementedError

    def process_alive(self) -> bool:
        """Whether the resident process is still running and the session open."""
        return (
            not self._closed
            and self._process is not None
            and self._process.poll() is None
            and self._input_writer is not None
            and not self._input_writer.retired
        )

    def start_turn(self, turn_input: TurnInput) -> HarnessTurn[_RuntimeT]:
        """Send one prompt to this already-open native session."""
        raise NotImplementedError


class SessionType(Protocol):
    """How :class:`LiveDriver` constructs the session class of its CLI."""

    def __call__(
        self,
        driver: LiveDriver[Any],
        context: LaunchContext,
        *,
        resume_session_id: str | None = None,
    ) -> HarnessSession[Any]:
        """Open a session, new or resuming ``resume_session_id``."""
        ...


class LiveDriver(Generic[_RuntimeT_co]):
    """The live transport of one registered Agent CLI, owned by the host supervisor.

    CLIs differ only in the session class that speaks their protocol, and in whether a
    message reaches a running turn (:meth:`HarnessTurn.inject`).
    """

    def __init__(self, runtime: _RuntimeT_co, *, session_type: SessionType, mid_turn: bool) -> None:
        self._runtime = runtime
        self._session_type = session_type
        #: Whether :meth:`HarnessTurn.inject` hands a message to the running turn.
        self.mid_turn = mid_turn

    @property
    def runtime(self) -> _RuntimeT_co:
        """The dialect adapter this driver speaks through."""
        return self._runtime

    def launch_live(self, context: LaunchContext) -> HarnessSession[Any]:
        """Open a new persistent session."""
        return self._session_type(self, context)

    def launch_resident_live(
        self, context: LaunchContext, *, session_id: str
    ) -> HarnessSession[Any]:
        """Resume one native session through its persistent transport."""
        if context.state_dir is None:
            raise SessionStateUnavailable(
                f"resuming a {self.runtime.name} session needs its native session state"
            )
        return self._session_type(self, context, resume_session_id=session_id)


class _ProtocolReply:
    """One JSON-RPC answer awaited by a thread that does not read the stream."""

    def __init__(self) -> None:
        self._settled = threading.Event()
        self._value: dict[str, Any] | None = None

    def settle(self, value: dict[str, Any]) -> None:
        self._value = value
        self._settled.set()

    def wait(self, timeout: float) -> dict[str, Any] | None:
        """The answer, or ``None`` if it did not come in ``timeout`` seconds."""
        return self._value if self._settled.wait(timeout) else None


class JsonResidentTurn(HarnessTurn[_LiveRuntimeT], Generic[_LiveRuntimeT]):
    """One framed activation on a process whose stdout survives the turn."""

    def __init__(
        self, session: JsonResidentSession[_LiveRuntimeT], process: SandboxProcess
    ) -> None:
        super().__init__(session, process)
        self._session: JsonResidentSession[_LiveRuntimeT] = session
        self._saw_result = False
        self._saw_native_result = False
        #: Set with the settling line, by a CLI that says so.
        self.prompt_lost = False
        self._protocol_failed = False
        self._answer_unreadable = False
        self.protocol_turn_id: str | None = None
        # Turn-scoped: item identifiers may be reused on later turns.
        self.reported_tools: set[str] = set()
        self.preview = ReplyPreview()
        #: Merges the per-token streams that are stored rather than previewed.
        self.deltas = DeltaBatcher(self.ids_held)
        # Answers to mid-turn requests: only the stream reads stdout, and hands them over.
        self._replies: dict[str, _ProtocolReply] = {}
        # Messages written to the CLI, by id, until it says that the model has them.
        self._steers: dict[str, PendingInput] = {}
        self._replies_lock = threading.Lock()
        # The control plane may replay a handoff whose accepted answer it lost, so one
        # message id is one native steer, concurrent retries included.
        self._input_receipts: dict[str, Future[InputOutcome]] = {}
        self._input_receipts_lock = threading.Lock()
        self._question_commands: dict[str, _PendingQuestion] = {}

    def _clear_questions(self, *, invalidate_activation: bool = True) -> None:
        super()._clear_questions(invalidate_activation=invalidate_activation)
        with self._replies_lock:
            self._question_commands.clear()

    def note_reported(self, native_id: str) -> None:
        """Remember that a tool call is reported."""
        self.ids_held.hold_new(native_id, self.reported_tools)
        self.reported_tools.add(native_id)

    def track_question_reply(self, command_id: str, native_key: str) -> None:
        """Remember a bridge command whose failure makes its question retryable."""
        with self._questions_lock:
            pending = self._question_records.get(native_key)
        if pending is None:
            return
        with self._replies_lock:
            self._question_commands[command_id] = pending

    def settle_question_reply(self, value: dict[str, Any]) -> None:
        """Resolve bridge acknowledgements without waiting inside either turn lock."""
        if not one_of(value.get("bridge"), {"question_answered", "command_error"}):
            return
        with self._replies_lock:
            pending = self._question_commands.pop(str(value.get("id") or ""), None)
        if pending is None:
            return
        if value.get("bridge") == "command_error":
            self._restore_question(pending)
        else:
            self.forget_question(pending.native_key, expected=pending)

    def raw_lines(self) -> Iterator[str]:
        """Yield this activation's protocol lines through its settling one."""
        for line in self._session.turn_lines(self):
            settled, failed, native = self._session.line_settles_turn(line, self)
            if settled:
                self._clear_questions()
            yield line
            if settled:
                self._saw_result = True
                self._saw_native_result = native
                self._protocol_failed = failed
                self._process.poll()
                return

    def events_for_line(self, line: str) -> list[HarnessEvent]:
        """Map one protocol line to the events it yields, batching stream deltas."""
        problem = self._session.unreadable_answer(self._session.read_line(line) or {}, self)
        if problem is not None:
            # Read on: the turn fails at the end the CLI gives it.
            self._answer_unreadable = True
            error = HarnessEvent(ERROR, {"text": unreadable_text(problem)}, raw_line=line)
            return [*self.deltas.flush(), error]
        delta = self._session.stream_delta(line, self)
        if delta is not None:
            rows = self.deltas.add(delta)
            if self.deltas.holding:
                rows.append(HarnessEvent(LINE, raw_line=line))
            return rows
        # Anything else ends the gathered piece first, so it stays in order.
        flushed = self.deltas.flush()
        reply = self._reply_event(line)
        if reply is not None:
            return [*flushed, reply]
        events = events_or_raw_line(
            line,
            lambda: self._session.events_for_protocol_line(line, self),
            only_reports=lambda: self._session.line_only_reports(
                self._session.read_line(line) or {}
            ),
            runtime=self._runtime.name,
        )
        for event in events:
            self._keep_answer(event)
        ended = self._session.ended_item(self._session.read_line(line) or {})
        if ended is not None:
            events = self.deltas.end(ended, events)
        return [*flushed, *events]

    def _held_back_events(self) -> list[HarnessEvent]:
        previews = [HarnessEvent(RAW, piece) for piece in self.preview.overdue()]
        return [*super()._held_back_events(), *self.deltas.overdue(), *previews]

    def flush_events(self) -> list[HarnessEvent]:
        """Report the deltas still gathered, as a stream that broke must."""
        return self.deltas.flush()

    def expect_reply(self, request_id: str) -> _ProtocolReply:
        """Register a request whose answer this turn's stream will hand over."""
        reply = _ProtocolReply()
        with self._replies_lock:
            self._replies[request_id] = reply
        return reply

    def expect_steer(self, pending: PendingInput) -> None:
        """Register a message that the stream may report taken, whether or not its sender waits."""
        with self._replies_lock:
            self._steers[pending.message_id] = pending

    def take_steer(self, message_id: str) -> PendingInput | None:
        """The message the model has now, once; ``None`` for one reported or never sent."""
        with self._replies_lock:
            return self._steers.pop(message_id, None)

    def forget_reply(self, request_id: str) -> None:
        """Stop waiting; a late answer is then dropped by its prefix."""
        with self._replies_lock:
            self._replies.pop(request_id, None)

    def _reply_event(self, line: str) -> HarnessEvent | None:
        """What ``line`` is if it answers a request sent mid-turn, else ``None``.

        The answer that accepts a steer does not say that the model has the message: the CLI
        may still drop it. An interrupt's answer may arrive in the next turn, whose error a
        refusal is not.
        """
        value = self._session.read_line(line)
        if value is None or "method" in value or ("result" not in value and "error" not in value):
            return None
        request_id = value.get("id")
        if not isinstance(request_id, str):
            return None
        with self._replies_lock:
            reply = self._replies.pop(request_id, None)
        if reply is not None:
            reply.settle(value)
        elif not request_id.startswith(
            (f"{STEER_REQUEST_PREFIX}-", f"{INTERRUPT_REQUEST_PREFIX}-")
        ):
            return None
        return HarnessEvent(LINE, raw_line=line)

    def inject(self, text: str, *, message_id: str) -> InputOutcome:
        """Hand ``text`` to the running turn through the session's native seam."""
        return self._inject_once(PendingInput(message_id, text), self._session.inject_input)

    def inject_before_stream(self, text: str, *, message_id: str) -> InputOutcome:
        """Hand ``text`` over without waiting for an answer nobody reads yet."""
        return self._inject_once(PendingInput(message_id, text), self._session.inject_unanswered)

    def _inject_once(
        self,
        pending: PendingInput,
        send: Callable[[JsonResidentTurn[_LiveRuntimeT], PendingInput], InputOutcome],
    ) -> InputOutcome:
        """``send`` one message id once; a replay gets the first call's outcome."""
        message_id = pending.message_id
        with self._input_receipts_lock:
            receipt = self._input_receipts.get(message_id)
            owner = receipt is None
            if receipt is None:
                if self._cancelled or self._saw_result or self._result is not None:
                    return InputOutcome(False, INPUT_TURN_ENDED)
                receipt = self._input_receipts[message_id] = Future()
        if not owner:
            return receipt.result()
        try:
            outcome = send(self, pending)
        except BaseException as exc:
            # The native call may have taken the message first: every waiter must see that
            # uncertainty, not a refusal the control plane would requeue.
            receipt.set_exception(exc)
            with self._input_receipts_lock:
                self._input_receipts.pop(message_id, None)
            raise
        receipt.set_result(outcome)
        if not outcome.accepted:
            with self._input_receipts_lock:
                self._input_receipts.pop(message_id, None)
        return outcome

    def interrupt(self) -> None:
        """Use the exact native interrupt; preserve the resident transport."""
        if not self._begin_cancel():
            return
        self._clear_questions(invalidate_activation=False)
        try:
            # A successor may already own stdin.
            with contextlib.suppress(StaleActivationWrite):
                self._session.interrupt_turn(self)
        finally:
            self._session.end_activation(self)

    def wait(self) -> TurnResult:
        """Drain the activation to its settling line and return its result."""
        if self._result is None:
            if not self._saw_result:
                for line in self.raw_lines():
                    self.events_for_line(line)
            if self._saw_result:
                exit_code = int(self._protocol_failed or self._answer_unreadable)
            else:
                exit_code = self._process.wait() or 1
            self._result = replace(
                self._build_result(exit_code),
                native_turn_settled=self._saw_native_result,
                prompt_lost=self.prompt_lost,
            )
            self._clear_questions()
            self._session.turn_finished()
        return self._result


class JsonResidentSession(HarnessSession[_LiveRuntimeT], Generic[_LiveRuntimeT]):
    """Common process lifetime and framing for exact native JSON protocols."""

    def __init__(
        self,
        driver: LiveDriver[_LiveRuntimeT],
        context: LaunchContext,
        *,
        resume_session_id: str | None = None,
    ) -> None:
        super().__init__(driver, context)
        if context.spawn_live is None:
            raise DriverError("a resident session needs a live-input spawn")
        if context.state_dir is None:
            raise DriverError("a resident session needs a state mount")
        self._resume_session_id = resume_session_id
        self._lines: Iterator[str] | None = None
        self._model: str | None = None
        self._reasoning_effort: str | None = None
        self._live_turn: JsonResidentTurn[_LiveRuntimeT] | None = None
        self._request_sequence = 0
        # Lines read while waiting for an answer, which the next turn's stream starts with.
        self._prefetched: deque[str] = deque()
        self._prefetched_held = HeldOutput("output before its turn")
        # The last line of a turn's stream read, and its value: see ``read_line``.
        self._last_read: tuple[str, dict[str, Any] | None] | None = None
        # Request threads write mid-turn messages while the turn's thread interrupts.
        self._request_lock = threading.Lock()

    def _request_id(self, prefix: str) -> str:
        with self._request_lock:
            self._request_sequence += 1
            return f"{prefix}-{self._request_sequence}"

    def _write_json(
        self,
        value: dict[str, Any],
        *,
        activation: JsonResidentTurn[_LiveRuntimeT] | None = None,
        activate: bool = False,
        end_activation: bool = False,
        allow_ended_activation: bool = False,
        admission: Callable[[], bool] | None = None,
    ) -> None:
        if self._process is None or self._input_writer is None:
            raise DriverError("resident process has not started")
        try:
            self._input_writer.write(
                json.dumps(value, separators=(",", ":")),
                activation=activation,
                activate=activate,
                end_activation=end_activation,
                allow_ended_activation=allow_ended_activation,
                admission=admission,
            )
        except OSError as exc:
            raise DriverError(f"resident process is gone: {exc}") from exc

    def end_activation(self, turn: HarnessTurn[Any]) -> None:
        """Fence writes queued by ``turn`` before another prompt is admitted."""
        writer = self._input_writer
        if writer is not None:
            writer.end_activation(turn)

    def inject_input(
        self, turn: JsonResidentTurn[_LiveRuntimeT], pending: PendingInput
    ) -> InputOutcome:
        """Hand ``pending`` to ``turn`` mid-turn; a protocol without a seam declines."""
        return InputOutcome(False, INPUT_UNSUPPORTED)

    def inject_unanswered(
        self, turn: JsonResidentTurn[_LiveRuntimeT], pending: PendingInput
    ) -> InputOutcome:
        """:meth:`inject_input` that must not wait for an answer in the turn's stream."""
        return self.inject_input(turn, pending)

    def _next_line(self) -> str:
        if self._lines is None:
            raise DriverError("resident stdout is not attached")
        try:
            return next(self._lines)
        except StopIteration as exc:
            code = self._process.wait() if self._process is not None else 1
            raise self._process_error(f"resident process exited unexpectedly ({code})") from exc

    def _process_error(self, detail: str) -> DriverError:
        """``detail`` and what the process last wrote to stderr.

        It crosses the sandbox manager boundary: bounded, one line, secrets masked.
        """
        diagnostic = stderr_diagnostic(self.stderr_text(), self._context.secrets)
        return DriverError(f"{detail}: {diagnostic}" if diagnostic else detail)

    @contextlib.contextmanager
    def _killed_at(self, deadline: float | None) -> Iterator[None]:
        """Kill the process if the block still runs at ``deadline``, and fail with that reason.

        The kill ends whichever read or write of the process the block waits in.
        """
        process = self._process
        if deadline is None or process is None:
            yield
            return
        settled = threading.Lock()
        killed = threading.Event()

        def kill() -> None:
            # Never taken by a block that is over: the process then belongs to its turns.
            if settled.acquire(blocking=False):
                killed.set()
                with contextlib.suppress(Exception):
                    process.kill()

        timer = threading.Timer(max(0.0, deadline - time.monotonic()), kill)
        timer.daemon = True
        timer.start()
        try:
            yield
        except Exception as exc:
            if killed.is_set():
                raise self._late_start() from exc
            raise
        finally:
            timer.cancel()
        if not settled.acquire(blocking=False):
            raise self._late_start()

    def _late_start(self) -> DriverError:
        return self._process_error(f"{self.runtime.name} did not answer in time as it started")

    @staticmethod
    def _object(line: str) -> dict[str, Any] | None:
        try:
            value = parsed_cli_line(line)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    def read_line(self, line: str) -> dict[str, Any] | None:
        """The object a line of the turn's stream holds, parsed once and never changed."""
        if self._last_read is None or self._last_read[0] is not line:
            self._last_read = (line, self._object(line))
        return self._last_read[1]

    def _read_until(self, predicate: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        while True:
            line = self._next_line()
            value = self._object(line)
            if value is not None and predicate(value):
                return value
            self._prefetched_held.hold(line)
            self._prefetched.append(line)

    def _prepare_live(
        self, *, model: str, reasoning_effort: str | None
    ) -> tuple[list[str], dict[str, str]]:
        return self.runtime.prepare_live(
            workdir=self._context.workdir,
            model=model,
            model_base_url=self._context.model_base_url,
            credential=self._context.credential,
            mcp_config=self._context.mcp_config,
            reasoning_effort=reasoning_effort,
            session_state_dir=self._context.session_state_dir,
            resume_session_id=self._resume_session_id,
            activation_dir=self._context.activation_dir,
        )

    def ensure_started(
        self, *, model: str, reasoning_effort: str | None, deadline: float | None = None
    ) -> None:
        """Spawn and initialize the resident process unless it is already running."""
        if self._closed:
            raise DriverError("session is closed")
        if self._process is None:
            argv, extra_env = self._prepare_live(
                model=model,
                reasoning_effort=reasoning_effort,
            )
            env = dict(self._context.base_env)
            env.update(extra_env)
            assert self._context.spawn_live is not None
            self._process = self._context.spawn_live(argv, env)
            self._input_writer = NativeProcessInput(self._process.write_line, self._process.kill)
            self._process.shorten_line = self.runtime.shorten_line
            self._lines = self._process.lines()
            self._model = model
            self._reasoning_effort = reasoning_effort
            if self._process.poll() is not None:
                raise DriverError("resident process exited during initialization")
            with self._killed_at(deadline):
                self._initialize_protocol()
        elif model != self._model or reasoning_effort != self._reasoning_effort:
            raise DriverError("resident model/reasoning change takes a member-only restart")

    def _initialize_protocol(self) -> None:
        raise NotImplementedError

    def _new_turn(self) -> JsonResidentTurn[_LiveRuntimeT]:
        assert self._process is not None
        return JsonResidentTurn(self, self._process)

    def start_turn(self, turn_input: TurnInput) -> HarnessTurn[_LiveRuntimeT]:
        """Send one prompt to the resident process as a new activation."""
        if self._closed:
            raise DriverError("session is closed")
        if self._live_turn is not None and self._live_turn._result is None:
            raise DriverError("a turn is already running on this session")
        self.ensure_started(
            model=turn_input.model,
            reasoning_effort=turn_input.reasoning_effort,
        )
        self.runtime.start_turn()
        turn = self._new_turn()
        try:
            self._start_protocol_turn(turn_input, turn)
        except Exception:
            self.end_activation(turn)
            raise
        self._live_turn = turn
        return turn

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[_LiveRuntimeT]
    ) -> None:
        raise NotImplementedError

    def turn_lines(self, turn: JsonResidentTurn[_LiveRuntimeT]) -> Iterator[str]:
        """Yield the process's protocol lines for ``turn``, prefetched ones first."""
        while self._prefetched:
            line = self._prefetched.popleft()
            self._prefetched_held.release(line)
            yield line
        while True:
            yield self._next_line()

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[_LiveRuntimeT]
    ) -> tuple[bool, bool, bool]:
        """Return terminal, failed, and proof of a native turn boundary."""
        raise NotImplementedError

    def event_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[_LiveRuntimeT]
    ) -> HarnessEvent:
        """Map one protocol line of ``turn`` to its event; each CLI's session defines it."""
        raise NotImplementedError

    def stream_delta(self, line: str, turn: JsonResidentTurn[_LiveRuntimeT]) -> StreamDelta | None:
        """The per-token delta ``line`` is, if it is one to merge; see :class:`DeltaBatcher`."""
        return None

    def ended_item(self, value: dict[str, Any]) -> str | None:
        """The :attr:`StreamDelta.item` that ``value`` completes, if any."""
        return None

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[_LiveRuntimeT]
    ) -> list[HarnessEvent]:
        """Every event one protocol line stands for; usually exactly one."""
        return [self.event_for_protocol_line(line, turn)]

    def unreadable_answer(
        self, value: dict[str, Any], turn: JsonResidentTurn[_LiveRuntimeT]
    ) -> str | None:
        """What keeps ``value``, which may hold some of the answer, from being read.

        Such a line fails the turn once the CLI ends it. One that may be that end raises
        instead, from :meth:`line_settles_turn`.
        """
        return None

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """Whether a turn goes on the same without the line ``value``, were it unreadable.

        True only of a kind that neither ends the turn, asks, answers or resolves
        anything, names the session, nor carries any of the answer, and whose parser
        writes nothing to the process.
        """
        return False

    def interrupt_turn(self, turn: JsonResidentTurn[_LiveRuntimeT]) -> None:
        """Interrupt ``turn`` through the CLI's native seam; each CLI's session defines it."""
        raise NotImplementedError

    def stderr_text(self) -> str:
        """Return the resident process's retained stderr tail."""
        return "" if self._process is None else self._process.stderr_text()

    def process_exit_code(self) -> int | None:
        """Return the resident process's host-side exit status, if known."""
        return None if self._process is None else self._process.poll()

    def close(self) -> None:
        """Close the session and end its resident process."""
        self._closed = True
        if self._process is not None and self._input_writer is not None:
            self._input_writer.close_input(self._process.close_stdin)
            self._process.kill()
            self._process.wait()
