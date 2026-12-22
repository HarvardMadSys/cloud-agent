"""Wire constants, operation boundaries, and producer process identity."""

from __future__ import annotations

import os
import re
import socket
import uuid

#: JSON descriptor of the static run that environment mode collects for.
ENV_PROFILING_RUN = "AGENT_OPERATION_PROFILING_RUN"

#: Which of :data:`PROFILING_MODES` this deployment allows; Admin when blank.
ENV_PROFILING_MODE = "AGENT_OPERATION_PROFILING_MODE"

#: Optional JSONL path. Each finished measurement is appended as one line.
ENV_PROFILING_SINK = "AGENT_OPERATION_PROFILING_SINK"

#: Nobody may collect.
MODE_DISABLED = "disabled"
#: Only the static descriptor decides; Admin offers no Start or Stop.
MODE_ENVIRONMENT = "environment"
#: Only the persisted control state decides, never a leftover descriptor.
MODE_ADMIN = "admin"
PROFILING_MODES = (MODE_DISABLED, MODE_ENVIRONMENT, MODE_ADMIN)

#: Who rooted a run.
SOURCE_ENVIRONMENT = "environment"
SOURCE_ADMIN = "admin"
#: Version of the record shape; the ingest accepts only the versions it knows.
SCHEMA_VERSION = 3

#: Bumped when an operation's start or end point moves, so spans that measure
#: different things are never compared.
BOUNDARY_VERSION = 1

#: How far the measured span reaches; neither covers the user's own wait.
COVERAGE_HOST_STARTUP = "host_startup"
COVERAGE_SERVER_REQUEST = "server_request"


BOUNDARIES_BY_OPERATION: dict[str, tuple[str, str]] = {
    "attempt.startup": ("runner.claim.request", "supervisor.prompt.dispatched"),
    "files.list": (
        "control_plane.operation.selected",
        "control_plane.business_result.validated",
    ),
    "files.open": (
        "control_plane.operation.selected",
        "control_plane.business_result.validated",
    ),
    "terminal.open": (
        "control_plane.operation.selected",
        "control_plane.business_result.validated",
    ),
}
#: The runner's root operation.
STARTUP_OPERATION = "attempt.startup"

COVERAGE_BY_OPERATION: dict[str, str] = {STARTUP_OPERATION: COVERAGE_HOST_STARTUP}

#: Producer name for a record whose root is the runner process.
DEFAULT_PRODUCER = "runner"

#: Producer name for the fragments the Sandbox Manager contributes to a record
#: that the runner or the control plane roots.
SANDBOX_MANAGER_PRODUCER = "sandbox_manager"

#: Header a selected root operation's context travels in: metadata, never a credential.
PROFILING_CONTEXT_HEADER = "X-Agent-Operation-Profiling"

#: Headers a producer answers in when its body cannot carry the answer, as a
#: terminal stream's cannot. Lower case, as an ASGI response exposes headers.
PROFILING_ANSWER_CALL_ID_HEADER = "x-agent-profiling-call-id"
PROFILING_ANSWER_RECORDED_HEADER = "x-agent-profiling-recorded"
PROFILING_ANSWER_TRUNCATED_HEADER = "x-agent-profiling-truncated"
PROFILING_ANSWER_STAGES_HEADER = "x-agent-profiling-stages"
#: Which of the offered candidate operations the call turned out to be.
PROFILING_ANSWER_OPERATION_HEADER = "x-agent-profiling-operation"

#: Longest context a caller may hand over; a real one is five bounded strings.
MAX_CONTEXT_CHARS = 2048

#: How long a control-plane instance remembers a selection while one browser interaction spans
#: several requests.
SELECTION_TTL_S = 120.0

MAX_SELECTIONS = 512

#: Slashes are refused because the id is an Admin URL path segment.
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
#: Only a run's own deadline ends collection mid-flight; a Stop never does.
STOP_REASON_EXPIRED = "expired"
#: Why no run is in force: this process could not read its control source.
STOP_REASON_UNAVAILABLE = "control_unavailable"

#: Per-measurement span ceiling; the design budgets 128 spans per attempt.
MAX_SPANS = 128

#: Attribute strings are truncated here. A record holds no prompt, token, environment variable,
#: command line or raw error text.
MAX_ATTRIBUTE_CHARS = 200

#: Longest run id a descriptor may declare.
MAX_RUN_ID_CHARS = 128

#: How many finished records may wait for the export thread before it drops them.
SINK_QUEUE_MAX = 256

#: Fields a run may be scoped by; an unknown one is refused, since it would never match.
TARGET_KEYS = frozenset({"host", "job_id", "thread_id", "sandbox_id"})

#: Sub-stages another, untrusted producer may contribute to one local stage.
MAX_REMOTE_STAGES = 32

#: Outcomes a root operation may report: a startup's first, then the others'.
V3_OUTCOMES = frozenset(
    {
        "dispatched",
        "failed",
        "cancelled",
        "lease_lost",
        "incomplete",
        "completed",
        # A newer request replaced this one before its result reached the user.
        "superseded",
    }
)

V3_OPERATIONS = frozenset(BOUNDARIES_BY_OPERATION)

#: Top-level fields a v3 record may have; the ingest accepts no others.
V3_RECORD_FIELDS = frozenset(
    {
        "schema_version",
        "measurement_id",
        "interaction_id",
        "profiling_run_id",
        "operation",
        "boundary_version",
        "coverage_scope",
        "start_boundary",
        "end_boundary",
        "producer",
        "producer_instance_id",
        "clock_domain_id",
        "duration_us",
        "outcome",
        "collection_complete",
        "end_to_end_complete",
        "boundary_frozen",
        "observed_at",
        "facts",
        "stages",
        "spans",
        "milestones",
        "missing_fragments",
        "missing_producers",
        "truncated_fragments",
        "dropped_spans",
        "truncated",
        "producers",
        "timing_sources",
        "run_expires_at",
        "run_source",
        "control_revision",
        "failure_stage",
    }
)

#: Fields of a v3 stage, which may nest.
V3_STAGE_FIELDS = frozenset(
    {
        "stage",
        "start_offset_us",
        "duration_us",
        "outcome",
        "truncated",
        "children",
        "source",
        "call_id",
    }
)

#: Fields of a v3 local span, which has a place on the timeline.
V3_SPAN_FIELDS = frozenset(
    {
        "span_id",
        "parent_span_id",
        "name",
        "ordinal",
        "start_offset_us",
        "duration_us",
        "outcome",
        "truncated",
        "attributes",
    }
)

#: Fields of a v3 milestone, a named instant.
V3_MILESTONE_FIELDS = frozenset({"name", "offset_us", "source"})


def _instance_id() -> str:
    """Return a stable identifier for this producer process."""
    try:
        host = socket.gethostname()
    except OSError:  # pragma: no cover - hostname lookup is effectively local
        host = "unknown-host"
    return f"{host}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


#: Timestamps from two clock domains are never subtracted from each other.
CLOCK_DOMAIN_ID = f"host-{uuid.uuid4().hex[:12]}"

#: Identifies one producer process across restarts.
PRODUCER_INSTANCE_ID = _instance_id()
