"""Server-side selection for the file and terminal operations the control plane roots.

* An **interaction** is one user action, such as opening a terminal. The browser echoes its id so
  its requests' records can be read together; the id grants no selection and no access.
* A **measurement** is one local request, never shared, so one finishing cannot close another's.
* A **call** is one downstream call; its answer is recorded against its own id.

Selection happens after a route's own checks, never instead of them, and nothing here can fail a
business request. A continuation is validated against what *this* request resolved. A slot is
charged only for a candidate the run selects. The budget is per process.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_shared import operation_profiling
from cloud_agent_shared.operation_profiling import SANDBOX_MANAGER_PRODUCER

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_shared.operation_profiling import Measurement

#: Producer name this process writes into a record it roots.
PRODUCER = "control-plane"

#: Root operations a run may name to select them.
FILES_LIST = "files.list"
FILES_OPEN = "files.open"
TERMINAL_OPEN = "terminal.open"

#: Request kinds of one terminal interaction: a list and a stream attach are not the same wait.
TERMINAL_LIST = "terminal.list"
TERMINAL_CREATE = "terminal.create"
TERMINAL_STREAM = "terminal.stream_attach"

#: What a non-empty path may turn out to be; only the read result can say which.
FILE_CANDIDATES = (FILES_LIST, FILES_OPEN)

INTERACTION_HEADER = "X-Agent-Interaction-Id"
MAX_ID_CHARS = 64

_INTERACTIONS: OrderedDict[str, Interaction] = OrderedDict()
_INTERACTION_LOCK = threading.Lock()


@dataclass(frozen=True)
class Root:
    """What a route already resolved; a fact that is absent is a mismatch, not a wildcard."""

    job_id: str
    facts: Mapping[str, str]
    #: Operations this request may resolve to before its result is known.
    candidates: frozenset[str]


@dataclass(frozen=True)
class Interaction:
    """The part of one interaction that all its requests share."""

    interaction_id: str
    job_id: str
    run_id: str
    candidates: frozenset[str]
    #: The candidates the run actually named.
    allowed: frozenset[str]
    #: The run's own deadline, so no request of the interaction outlives it.
    deadline_mono: float
    last_used_mono: float
    #: A continuation must match all of these, even those the run does not filter by: another
    #: host or sandbox is another interaction.
    source_facts: Mapping[str, str]


@dataclass
class Selection:
    """One selected request's measurement; :func:`operation` ends it on every exit path."""

    measurement: Measurement
    interaction: Interaction
    #: Which local request this record describes, e.g. a list or a stream attach.
    request_kind: str
    outcome: str = "incomplete"
    failure_stage: str | None = None
    #: Whether each downstream call's answer was recorded, by call id.
    calls: dict[str, bool] = field(default_factory=dict)
    _finished: bool = False

    @property
    def measurement_id(self) -> str:
        """Return this request's immutable record id."""
        return self.measurement.measurement_id

    @property
    def interaction_id(self) -> str:
        """Return the id every request of this interaction shares."""
        return self.interaction.interaction_id

    def name_request(self, request_kind: str) -> None:
        """State which local request this record describes."""
        self.request_kind = request_kind
        operation_profiling.set_attributes(self.measurement, request_kind=request_kind)

    def mark(self, name: str) -> None:
        """Record one local stage boundary."""
        operation_profiling.mark(self.measurement, name)

    def stage(self, parent: str, name: str) -> AbstractContextManager[None]:
        """Time one local sub-stage under a named parent."""
        return operation_profiling.attributed_stage(
            self.measurement, parent, name, producer=PRODUCER
        )

    def begin_call(self, stage: str) -> str | None:
        """Register one downstream call and return its own fresh id."""
        return operation_profiling.expect_fragment(
            self.measurement, SANDBOX_MANAGER_PRODUCER, stage
        )

    def context(self, call_id: str | None) -> dict[str, Any]:
        """Return what a downstream producer inherits for one call."""
        context = operation_profiling.measurement_context(self.measurement, call_id) or {}
        if not context:
            return {}
        context["interaction_id"] = self.interaction_id
        # The sandbox manager is told which operations are in play, not asked to choose one
        # before its result exists.
        context["operations"] = sorted(self.interaction.allowed)
        context.pop("operation", None)
        return context

    def confirm(self, operation: str) -> bool:
        """File this request under its result's operation; False (discard it) if not selected."""
        if operation not in self.interaction.allowed:
            return False
        self.measurement.operation = operation
        self.request_kind = operation
        operation_profiling.set_attributes(
            self.measurement, operation=operation, request_kind=operation
        )
        return True

    def record_answer(self, stage: str, call_id: str | None, response: Any) -> bool:
        """Record a call's answer and return whether it matched the call it claims to answer."""
        recorded = operation_profiling.record_fragment(
            self.measurement,
            producer=SANDBOX_MANAGER_PRODUCER,
            call_id=call_id,
            stage=stage,
            response=response,
        )
        if call_id:
            self.calls[call_id] = recorded
        return recorded

    def settle(self) -> None:
        """Freeze the end boundary before a response is built, so every report agrees."""
        operation_profiling.finalize(self.measurement, self.outcome)

    def frozen_record(self) -> dict[str, Any] | None:
        """Return the record the exporter would write, or ``None`` if it would write none."""
        return operation_profiling.frozen_record(self.measurement, self.outcome, self.failure_stage)

    def metadata(self) -> dict[str, Any] | None:
        """Return the block a response carries, or ``None`` for a discarded measurement."""
        if self._finished:
            return None
        recorded_calls = [call for call, answered in self.calls.items() if answered]
        return {
            "interaction_id": self.interaction_id,
            "measurement_id": self.measurement_id,
            # The most recent call is the one that produced the reply.
            "call_id": recorded_calls[-1] if recorded_calls else None,
            "operation": self.measurement.operation,
            "request_kind": self.request_kind,
            # At least one call answered; ``missing_fragments`` names those that did not.
            "fragment_recorded": bool(recorded_calls),
            "fragment_truncated": operation_profiling.fragment_truncated(
                self.measurement, recorded_calls
            ),
            "collection_complete": operation_profiling.collection_complete(
                self.measurement, self.outcome
            ),
        }

    def finish(self) -> None:
        """Emit the record once. Safe to call more than once."""
        if self._finished:
            return
        self._finished = True
        operation_profiling.finish(
            self.measurement, outcome=self.outcome, failure_stage=self.failure_stage
        )

    def discard(self) -> None:
        """Stop without emitting, returning the reserved slot."""
        if self._finished:
            return
        self._finished = True
        operation_profiling.discard(self.measurement)


def root_scope(job: Mapping[str, Any], *candidates: str) -> Root:
    """Return the scope of a request on ``job`` that may resolve to any of ``candidates``."""
    facts: dict[str, str] = {}
    if job.get("thread_id"):
        facts["thread_id"] = str(job["thread_id"])
    sandbox = job.get("thread_sandbox")
    if isinstance(sandbox, Mapping):
        facts.update({key: str(sandbox[key]) for key in ("sandbox_id", "host") if sandbox.get(key)})
    return Root(job_id=str(job.get("id") or ""), facts=facts, candidates=frozenset(candidates))


def continuation(request_headers: Mapping[str, str]) -> str | None:
    """Return the interaction a browser echoed, if it sent a usable id."""
    echoed = request_headers.get(INTERACTION_HEADER, "").strip()
    return echoed if 0 < len(echoed) <= MAX_ID_CHARS else None


#: The operation each kind of workspace entry the sandbox manager reports belongs to.
_FILE_KINDS = {"directory": FILES_LIST, "file": FILES_OPEN, "symlink": FILES_OPEN}


def file_operation(response: Mapping[str, Any]) -> str:
    """Return the operation a read's answer names, else the one its ``kind`` implies."""
    named = str(response.get("profiling_operation") or "").strip()
    return named or _FILE_KINDS.get(str(response.get("kind") or "").strip(), FILES_LIST)


def _root(scope: Root, *, interaction_id: str | None) -> Selection | None:
    """Create one request's measurement, or return ``None`` when the run does not select it."""
    run = operation_profiling.active_run()
    if run is None:
        return None
    allowed = scope.candidates & frozenset(run.operations)
    if not allowed:
        return None
    measurement = operation_profiling.start_operation(
        operation=min(allowed),
        producer=PRODUCER,
        host=scope.facts.get("host"),
        # From after the route's authentication to the built response, never the user's wait.
        coverage_scope=operation_profiling.COVERAGE_SERVER_REQUEST,
    )
    if measurement is None:
        return None
    if not operation_profiling.bind(measurement, job_id=scope.job_id, **scope.facts):
        # Give the slot back, so other chats' traffic cannot spend a chat-scoped run.
        operation_profiling.discard(measurement)
        return None
    interaction = Interaction(
        interaction_id=interaction_id or measurement.measurement_id,
        job_id=scope.job_id,
        run_id=measurement.run_id,
        candidates=scope.candidates,
        allowed=allowed,
        deadline_mono=measurement.deadline_mono,
        last_used_mono=time.monotonic(),
        source_facts=scope.facts,
    )
    request_kind = min(scope.candidates)
    operation_profiling.set_attributes(
        measurement, interaction_id=interaction.interaction_id, request_kind=request_kind
    )
    _remember(interaction)
    return Selection(measurement=measurement, interaction=interaction, request_kind=request_kind)


def _resume(interaction_id: str, scope: Root) -> bool:
    """Refresh a live interaction, if this request resolved the same chat, run and facts."""
    run = operation_profiling.active_run()
    if run is None:
        return False
    now = time.monotonic()
    with _INTERACTION_LOCK:
        _prune(now)
        interaction = _INTERACTIONS.get(interaction_id)
        if interaction is None:
            return False
        if interaction.job_id != scope.job_id or interaction.run_id != run.run_id:
            return False
        if not scope.candidates & interaction.candidates:
            return False
        if now - interaction.last_used_mono > operation_profiling.SELECTION_TTL_S:
            del _INTERACTIONS[interaction_id]
            return False
        if any(scope.facts.get(key) != value for key, value in interaction.source_facts.items()):
            return False
        _INTERACTIONS[interaction_id] = replace(interaction, last_used_mono=now)
        return True


def _prune(now: float) -> None:
    """Drop expired interactions. The caller holds the lock."""
    for key in [key for key, item in _INTERACTIONS.items() if item.deadline_mono <= now]:
        del _INTERACTIONS[key]


def _remember(interaction: Interaction) -> None:
    """Remember one interaction, dropping the oldest past the bound: that only costs coverage."""
    with _INTERACTION_LOCK:
        _prune(time.monotonic())
        _INTERACTIONS[interaction.interaction_id] = interaction
        while len(_INTERACTIONS) > operation_profiling.MAX_SELECTIONS:
            _INTERACTIONS.popitem(last=False)


@contextmanager
def operation(scope: Root, *, continuing: str | None = None) -> Iterator[Selection | None]:
    """Run one request inside its own measurement, if selected, and report exactly one outcome.

    ``continuing`` is the interaction id the browser echoed. One this process cannot honour leaves
    the request unmeasured: a fresh interaction would look as if the old one had continued.
    """
    if continuing and not _resume(continuing, scope):
        yield None
        return
    selection = _root(scope, interaction_id=continuing)
    if selection is None:
        yield None
        return
    try:
        yield selection
    finally:
        if not selection._finished and sys.exc_info()[0] is not None:
            selection.outcome = "failed"
            selection.failure_stage = selection.failure_stage or "route"
        selection.finish()
