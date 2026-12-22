"""The API producers import; ``profiling/README.md`` maps the implementation behind it."""

from __future__ import annotations

import logging
import time as time

from .profiling.context import (
    answer_from_headers as answer_from_headers,
    attach_selection as attach_selection,
    context_call_id as context_call_id,
    expect_fragment as expect_fragment,
    handoff_context as handoff_context,
    measurement_context as measurement_context,
    parse_context as parse_context,
    start_stage_recording as start_stage_recording,
)
from .profiling.export import _emit
from .profiling.measurement import (
    bind as bind,
    collection_complete as collection_complete,
    discard as discard,
    finalize as finalize,
    fragment_truncated as fragment_truncated,
    frozen_record as frozen_record,
    mark as mark,
    record_fragment as record_fragment,
    set_attributes as set_attributes,
    span as span,
    start_operation as start_operation,
)
from .profiling.models import (
    ControlState as ControlState,
    Measurement as Measurement,  # noqa: TC001
    ProfilingRun as ProfilingRun,
)
from .profiling.policy import (
    active_run as active_run,
    budget_state as budget_state,
    policy_store as policy_store,
    profile_mode as profile_mode,
)
from .profiling.runs import (
    manifest_for_measurement as manifest_for_measurement,
    parse_run as parse_run,
)
from .profiling.schema import (
    BOUNDARIES_BY_OPERATION as BOUNDARIES_BY_OPERATION,
    COVERAGE_HOST_STARTUP as COVERAGE_HOST_STARTUP,
    COVERAGE_SERVER_REQUEST as COVERAGE_SERVER_REQUEST,
    ENV_PROFILING_MODE as ENV_PROFILING_MODE,
    MAX_ATTRIBUTE_CHARS as MAX_ATTRIBUTE_CHARS,
    MAX_CONTEXT_CHARS as MAX_CONTEXT_CHARS,
    MAX_REMOTE_STAGES as MAX_REMOTE_STAGES,
    MAX_RUN_ID_CHARS as MAX_RUN_ID_CHARS,
    MAX_SELECTIONS as MAX_SELECTIONS,
    MAX_SPANS as MAX_SPANS,
    MODE_ADMIN as MODE_ADMIN,
    MODE_DISABLED as MODE_DISABLED,
    MODE_ENVIRONMENT as MODE_ENVIRONMENT,
    PROFILING_ANSWER_CALL_ID_HEADER as PROFILING_ANSWER_CALL_ID_HEADER,
    PROFILING_ANSWER_OPERATION_HEADER as PROFILING_ANSWER_OPERATION_HEADER,
    PROFILING_ANSWER_RECORDED_HEADER as PROFILING_ANSWER_RECORDED_HEADER,
    PROFILING_ANSWER_STAGES_HEADER as PROFILING_ANSWER_STAGES_HEADER,
    PROFILING_ANSWER_TRUNCATED_HEADER as PROFILING_ANSWER_TRUNCATED_HEADER,
    PROFILING_CONTEXT_HEADER as PROFILING_CONTEXT_HEADER,
    RUN_ID_PATTERN as RUN_ID_PATTERN,
    SANDBOX_MANAGER_PRODUCER as SANDBOX_MANAGER_PRODUCER,
    SELECTION_TTL_S as SELECTION_TTL_S,
    SOURCE_ADMIN as SOURCE_ADMIN,
    STARTUP_OPERATION as STARTUP_OPERATION,
    TARGET_KEYS as TARGET_KEYS,
    V3_MILESTONE_FIELDS as V3_MILESTONE_FIELDS,
    V3_OPERATIONS as V3_OPERATIONS,
    V3_OUTCOMES as V3_OUTCOMES,
    V3_RECORD_FIELDS as V3_RECORD_FIELDS,
    V3_SPAN_FIELDS as V3_SPAN_FIELDS,
    V3_STAGE_FIELDS as V3_STAGE_FIELDS,
)
from .profiling.stages import (
    StageObserver as StageObserver,
    StageRecorder as StageRecorder,
    attributed_stage as attributed_stage,
    stage_observer as stage_observer,
    substage as substage,
)

logger = logging.getLogger(__name__)


def finish(
    measurement: Measurement | None,
    *,
    outcome: str,
    failure_stage: str | None = None,
) -> None:
    """Emit the measurement, finalizing it if needed. Safe to call twice and on ``None``."""
    if measurement is None or measurement.finished:
        return
    finalize(measurement, outcome)
    outcome = measurement.frozen_outcome
    measurement.finished = True
    measurement.reserved = False
    if not measurement.selected:
        return
    if measurement.run_manifest.target and not measurement.bound:
        logger.warning(
            "operation profiling dropped an unbound measurement (run %s, operation %s)",
            measurement.run_id,
            measurement.operation,
        )
        return
    record = frozen_record(measurement, outcome=outcome, failure_stage=failure_stage)
    if record is not None:
        _emit(record)
