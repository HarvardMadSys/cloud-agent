"""Validate and continue selections and fragment answers across process boundaries."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .clock import clock
from .policy import _load, profile_mode
from .runs import inherited_manifest as _inherited_manifest
from .schema import (
    MAX_ATTRIBUTE_CHARS,
    MAX_CONTEXT_CHARS,
    MAX_REMOTE_STAGES,
    MAX_RUN_ID_CHARS,
    MODE_ADMIN,
    MODE_DISABLED,
    PROFILING_ANSWER_CALL_ID_HEADER,
    PROFILING_ANSWER_OPERATION_HEADER,
    PROFILING_ANSWER_RECORDED_HEADER,
    PROFILING_ANSWER_STAGES_HEADER,
    PROFILING_ANSWER_TRUNCATED_HEADER,
)
from .stages import StageRecorder

if TYPE_CHECKING:
    from .models import Measurement, ProfilingRun, RunManifest

logger = logging.getLogger("cloud_agent_shared.operation_profiling")


def measurement_context(
    measurement: Measurement | None, call_id: str | None = None
) -> dict[str, Any] | None:
    """Return the selection a downstream producer inherits, or None when none is live.

    ``expires_at`` is wall-clock, since two processes share no monotonic clock,
    and null for a continuous run. The manifest under ``run`` proves the
    selection to a process that holds no configuration of its own.
    """
    if measurement is None or measurement.finished or measurement.past_deadline():
        return None
    deadline = measurement.deadline_mono
    context: dict[str, Any] = {
        "run_id": measurement.run_id,
        "measurement_id": measurement.measurement_id,
        "operation": measurement.operation,
        "call_id": call_id or "",
        "expires_at": None
        if math.isinf(deadline)
        else clock().time() + max(0.0, deadline - clock().monotonic()),
        "operations": sorted(measurement.run_manifest.operations),
        "run": measurement.run_manifest.to_context_payload(
            control_revision=measurement.control_revision
        ),
    }
    return context


def _manifest_for_continuation(context: Mapping[str, Any]) -> RunManifest | None:
    """The manifest that lets this process continue a selection, only under Admin control.

    ``disabled`` forbids collection however well formed the context is, and ``environment`` follows
    its own static descriptor.
    """
    if profile_mode() != MODE_ADMIN:
        return None
    return _inherited_manifest(context)


def _manifest_deadline(manifest: RunManifest) -> float | None:
    """An inherited experiment's end as a local monotonic deadline; None when it is over."""
    expires_at = manifest.expires_at
    if manifest.continuous and expires_at is None:
        return math.inf
    if not isinstance(expires_at, datetime):
        return None
    remaining = (expires_at - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        return None
    return clock().monotonic() + remaining


def _candidate_operations(context: Mapping[str, Any]) -> frozenset[str]:
    """The operations a producer may file this call under; empty means not stated.

    A file path is a candidate for listing and opening until the read says which.
    """
    raw = context.get("operations")
    if isinstance(raw, (list, tuple, set, frozenset)):
        named = frozenset(
            str(item.get("operation") if isinstance(item, Mapping) else item).strip()
            for item in raw
        )
        named = frozenset(item for item in named if item)
        if named:
            return named
    single = str(context.get("operation") or "").strip()
    return frozenset({single}) if single else frozenset()


def start_stage_recording(context: Any) -> StageRecorder | None:
    """Return a recorder when the context carries a valid selection, else None.

    A context with a manifest continues work selected earlier, even after a
    Stop; it is trusted because only a shared-token holder can send one.
    Without a manifest it is a new selection, which this process's own run must
    name and select. The recorder's deadline is the earliest that applies.
    """
    if not isinstance(context, Mapping):
        return None
    if profile_mode() == MODE_DISABLED:
        return None
    manifest = _manifest_for_continuation(context)
    inherited = _context_deadline(context, manifest=manifest)
    if inherited is None:
        return None
    local = _load().run
    run_id = str(context.get("run_id") or "")
    if manifest is not None:
        run_id = manifest.run_id
        candidates = _candidate_operations(context)
        allowed = (
            frozenset(name for name in candidates if name in manifest.operations)
            if candidates
            else manifest.operations
        )
        manifest_deadline = _manifest_deadline(manifest)
        if manifest_deadline is None:
            return None
        deadline = min(inherited, manifest_deadline)
        if local is not None and local.run_id == run_id:
            deadline = min(deadline, local.deadline_mono)
        elif local is not None:
            logger.debug("operation profiling continues a selection from a previous configuration")
    elif profile_mode() == MODE_ADMIN and "run" in context:
        # A malformed identity must not fall back to the local run.
        return None
    elif local is not None and run_id == local.run_id:
        allowed = _resolved_operations(local, context)
        deadline = min(local.deadline_mono, inherited)
    else:
        return None
    if not allowed:
        return None
    if clock().monotonic() > deadline:
        return None
    settled = next(iter(allowed)) if len(allowed) == 1 else ""
    return StageRecorder(
        deadline_mono=deadline,
        operation=settled,
        allowed=allowed,
    )


def _resolved_operations(run: ProfilingRun, context: Mapping[str, Any]) -> frozenset[str]:
    """The operations this context may collect under; empty means do not collect.

    A context that names no operation is recorded under the empty string.
    """
    candidates = _candidate_operations(context)
    if not candidates:
        return frozenset({""})
    return frozenset(name for name in candidates if name in run.operations)


def _context_deadline(
    context: Mapping[str, Any], *, manifest: RunManifest | None = None
) -> float | None:
    """Convert a caller's wall-clock expiry into this process's monotonic one."""
    if "expires_at" in context and context["expires_at"] is None:
        return math.inf if manifest is not None and manifest.continuous else None
    try:
        expires_at = float(str(context.get("expires_at")))
    except (TypeError, ValueError):
        return None
    remaining = expires_at - clock().time()
    if remaining <= 0:
        return None
    return clock().monotonic() + remaining


def expect_fragment(measurement: Measurement | None, producer: str, stage: str) -> str | None:
    """Register one call's fragment and return its id, before the call is made.

    A call that never returns then still counts as owed, and a retry is a
    fragment of its own.
    """
    if measurement is None or measurement.finished:
        return None
    measurement.call_counter += 1
    call_id = f"c{measurement.call_counter}"
    measurement.expected_fragments.add((producer, call_id, stage))
    return call_id


def _bounded_context_str(value: Any, limit: int = MAX_ATTRIBUTE_CHARS) -> str:
    """Return a bounded string from an untrusted context value."""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    return str(value).strip()[:limit]


def parse_context(raw: Any) -> dict[str, Any] | None:
    """Decode the untrusted profiling header; malformed input returns None, never raises."""
    if isinstance(raw, Mapping):
        body = dict(raw)
    else:
        if not isinstance(raw, str):
            return None
        text = raw.strip()
        if not text or len(text) > MAX_CONTEXT_CHARS:
            return None
        try:
            body = json.loads(text)
        except (TypeError, ValueError):
            return None
    if not isinstance(body, dict):
        return None
    if "expires_at" in body and body["expires_at"] is None:
        expires_at = None
    else:
        try:
            expires_at = float(str(body.get("expires_at")))
        except (TypeError, ValueError):
            return None
    parsed: dict[str, Any] = {
        "run_id": _bounded_context_str(body.get("run_id"), MAX_RUN_ID_CHARS),
        "measurement_id": _bounded_context_str(body.get("measurement_id")),
        "operation": _bounded_context_str(body.get("operation")),
        "call_id": _bounded_context_str(body.get("call_id")),
        "expires_at": expires_at,
    }
    operations = body.get("operations")
    if isinstance(operations, list):
        parsed["operations"] = [
            _bounded_context_str(item) for item in operations[:8] if _bounded_context_str(item)
        ]
    run = body.get("run")
    if isinstance(run, Mapping):
        parsed["run"] = _bounded_context_run(run)
    return parsed


def _bounded_context_run(run: Mapping[str, Any]) -> dict[str, Any]:
    """Bound an inherited run's values; each reader validates the fields it uses."""
    bounded: dict[str, Any] = {
        "run_id": _bounded_context_str(run.get("run_id"), MAX_RUN_ID_CHARS),
        "config_version": run.get("config_version"),
        "max_operations": run.get("max_operations"),
        "control_revision": run.get("control_revision"),
        "source": _bounded_context_str(run.get("source")),
        "expires_at": None
        if "expires_at" in run and run["expires_at"] is None
        else _bounded_context_str(run.get("expires_at")),
        **({"continuous": True} if run.get("continuous") is True else {}),
    }
    operations = run.get("operations")
    if isinstance(operations, list):
        bounded["operations"] = [
            _bounded_context_str(item) for item in operations[:MAX_REMOTE_STAGES]
        ]
    target = run.get("target")
    if isinstance(target, Mapping):
        bounded_target: dict[str, Any] = {}
        for key, value in list(target.items())[:8]:
            name = _bounded_context_str(key)
            bounded_target[name] = (
                _bounded_context_str(value)
                if isinstance(value, (str, int)) and not isinstance(value, bool)
                else None
            )
        bounded["target"] = bounded_target
    return bounded


def context_call_id(context: Any) -> str | None:
    """Return the call id a request carried, if it carried one."""
    if not isinstance(context, Mapping):
        return None
    value = str(context.get("call_id") or "").strip()
    return value or None


def answer_from_headers(headers: Any) -> dict[str, Any] | None:
    """Read a streamed call's answer from response headers; None when they carry none."""
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    call_id = str(getter(PROFILING_ANSWER_CALL_ID_HEADER) or "").strip()
    if not call_id or str(getter(PROFILING_ANSWER_RECORDED_HEADER) or "") not in {"1", "true"}:
        return None
    answer: dict[str, Any] = {"profiling_call_id": call_id, "profiling_recorded": True}
    operation = str(getter(PROFILING_ANSWER_OPERATION_HEADER) or "").strip()
    if operation:
        answer["profiling_operation"] = operation
    if str(getter(PROFILING_ANSWER_TRUNCATED_HEADER) or "") in {"1", "true"}:
        answer["profiling_truncated"] = True
    raw = str(getter(PROFILING_ANSWER_STAGES_HEADER) or "").strip()
    if raw:
        try:
            stages = json.loads(raw)
        except (TypeError, ValueError):
            stages = None
        if isinstance(stages, list):
            answer["stages"] = stages
    return answer
