"""One sandbox manager call's measurement fragment, and the answer it returns.

The control plane selects what is measured; the selection arrives with the request and is
validated against this process's own switch, run and deadline. A malformed selection disables
collection, never the call. A call with no stage to time still answers, so the caller can tell
that apart from a producer that never reported.
"""

from __future__ import annotations

import json
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.operation_profiling import (
    PROFILING_ANSWER_CALL_ID_HEADER,
    PROFILING_ANSWER_OPERATION_HEADER,
    PROFILING_ANSWER_RECORDED_HEADER,
    PROFILING_ANSWER_STAGES_HEADER,
    PROFILING_ANSWER_TRUNCATED_HEADER,
    StageRecorder,
    context_call_id,
    parse_context,
    start_stage_recording,
    substage,
)

if TYPE_CHECKING:
    from collections.abc import Collection

#: Longest encoded stage list sent in a header; a longer one is dropped.
MAX_STAGES_HEADER_CHARS = 2048


@dataclass
class SandboxManagerCall:
    """The measurement fragment for one call; without a recorder it collects nothing."""

    recorder: StageRecorder | None = None
    call_id: str | None = None
    #: Whether this route filed the call itself, once its result was known.
    decided: bool = False

    def stage(self, name: str) -> AbstractContextManager[None]:
        """Time one sub-stage of this call."""
        if self.recorder is None:
            return nullcontext()
        return substage(self.recorder, name)

    def set_operation(self, operation: str) -> bool:
        """File this call under the operation its result turned out to be, if the run selects it."""
        if self.recorder is None:
            return False
        accepted = self.recorder.set_operation(operation)
        if accepted:
            self.decided = True
        return accepted

    def answer(self, body: dict[str, Any]) -> dict[str, Any]:
        """Return ``body`` with this call's answer merged into it."""
        if self.recorder is None:
            return body
        body["profiling_call_id"] = self.call_id
        body["profiling_recorded"] = True
        if self.decided:
            body["profiling_operation"] = self.recorder.operation
        if self.recorder.stopped_early():
            body["profiling_truncated"] = True
        stages = [dict(item) for item in self.recorder.stages]
        if stages:
            body["stages"] = stages
        return body

    def headers(self, *, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Return response headers answering this call, for a route whose body is a stream."""
        headers = dict(extra or {})
        if self.recorder is None or not self.call_id:
            return headers
        headers[PROFILING_ANSWER_CALL_ID_HEADER] = self.call_id
        headers[PROFILING_ANSWER_RECORDED_HEADER] = "1"
        if self.decided:
            headers[PROFILING_ANSWER_OPERATION_HEADER] = self.recorder.operation
        if self.recorder.stopped_early():
            headers[PROFILING_ANSWER_TRUNCATED_HEADER] = "1"
        if self.recorder.stages:
            encoded = json.dumps(self.recorder.stages, separators=(",", ":"), default=str)
            if len(encoded) <= MAX_STAGES_HEADER_CHARS:
                headers[PROFILING_ANSWER_STAGES_HEADER] = encoded
        return headers


def open_call(context: Any, *, operations: Collection[str]) -> SandboxManagerCall:
    """Validate an inherited selection and open a fragment for one call.

    ``operations`` are what this route may file the call under, whatever the run selects. With
    more than one, the route files it with :meth:`SandboxManagerCall.set_operation` once its
    response exists.
    """
    unselected = SandboxManagerCall()
    parsed = parse_context(context)
    if parsed is None:
        return unselected
    named = str(parsed.get("operation") or "").strip()
    if named and named not in operations:
        return unselected
    recorder = start_stage_recording(parsed)
    if recorder is None or (recorder.operation and recorder.operation not in operations):
        return unselected
    call = SandboxManagerCall(recorder=recorder, call_id=context_call_id(parsed))
    if not recorder.operation and len(recorder.allowed) == 1 and named in operations:
        call.set_operation(named)
    return call
