"""Read side of the whole-turn ``member_execution_window`` snapshot.

Every view of a turn's resources calls this, so two cannot disagree. A
malformed or unknown snapshot reads as no summary, never as an error. CPU and
storage I/O are sums, so a partial one is a floor; a memory peak is a maximum,
so a partial one bounds nothing. That is why reason codes travel, not a flag.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The stored snapshot shape this module reads; any other reads as absent.
TURN_SUMMARY_SCHEMA_VERSION = 1

TURN_SUMMARY_SCOPE = "member_execution_window"

_STATUS_AVAILABLE = "available"
_STATUS_PARTIAL = "partial"
_STATUS_UNAVAILABLE = "unavailable"

#: An attempt of the run contributed no summary, so its numbers are a floor.
_REASON_NOT_MEASURED = "observer_unavailable"

#: The run's attempts were measured by different methods, so nothing is added
#: up.
_REASON_MIXED_SOURCE = "source_mismatch"

_METRIC_KEYS = ("cpu", "memory", "storage_io")


def parse_cpu_capacity(value: object) -> float | None:
    """Read a positive CPU quota in cores, preserving unknown/unlimited as absent."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        cores = float(value)
    except (ValueError, OverflowError):
        return None
    return cores if math.isfinite(cores) and cores > 0 else None


def _as_dict(value: Any) -> dict[str, Any] | None:
    """Return a plain mapping, or None for anything else."""
    if isinstance(value, dict):
        return value
    return None


def _int_or_none(value: Any) -> int | None:
    """Coerce a stored counter to a non-negative int, or None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _reason_codes(metric: Mapping[str, Any]) -> list[str]:
    """Copy a metric's bounded reason codes, ignoring anything else."""
    raw = metric.get("reason_codes")
    if not isinstance(raw, list):
        return []
    return [code for code in raw if isinstance(code, str)]


def _metric_status(metric: Mapping[str, Any]) -> str:
    """Read one metric's status, refusing an unknown vocabulary."""
    status = metric.get("status")
    if status in (_STATUS_AVAILABLE, _STATUS_PARTIAL, _STATUS_UNAVAILABLE):
        return status
    return _STATUS_UNAVAILABLE


def _project_metric(metric: Mapping[str, Any], *value_keys: str) -> dict[str, Any]:
    """Project the shared metric envelope, with only the named counters."""
    projected: dict[str, Any] = {
        "status": _metric_status(metric),
        "method": metric.get("method"),
        "reason_codes": _reason_codes(metric),
    }
    for key in value_keys:
        projected[key] = _int_or_none(metric.get(key))
    return projected


def _valid_snapshot(stored: Mapping[str, Any]) -> bool:
    """Whether this snapshot has the declared shape: a structural check, not of every bound."""
    if stored.get("schema_version") != TURN_SUMMARY_SCHEMA_VERSION:
        return False
    if stored.get("scope") != TURN_SUMMARY_SCOPE:
        return False
    if not isinstance(stored.get("measurement_id"), str):
        return False
    if not isinstance(stored.get("source"), str):
        return False
    if stored.get("state") not in ("collecting", "final"):
        return False
    window = _as_dict(stored.get("window"))
    if window is None:
        return False
    duration = _int_or_none(window.get("duration_ms"))
    observed = _int_or_none(window.get("observed_through_ms"))
    if duration is None or observed is None or observed > duration:
        return False
    return all(_as_dict(stored.get(key)) is not None for key in _METRIC_KEYS)


def summarize_turn_resources(
    stored: Mapping[str, Any] | None,
    *,
    attempt_terminal: bool,
    received_at: Any = None,
) -> dict[str, Any] | None:
    """Project one stored snapshot into the response shape, or None.

    A terminal attempt's snapshot still ``collecting`` is ``interrupted``:
    what it measured stands, up to ``observed_through_ms``.
    """
    if not isinstance(stored, Mapping):
        return None
    if not _valid_snapshot(stored):
        return None

    window = _as_dict(stored["window"]) or {}
    state = stored["state"]
    if state == "collecting" and attempt_terminal:
        state = "interrupted"

    summary: dict[str, Any] = {
        "measurement_id": stored["measurement_id"],
        "state": state,
        "source": stored["source"],
        "received_at": received_at,
        "window": {
            "duration_ms": _int_or_none(window.get("duration_ms")) or 0,
            "observed_through_ms": _int_or_none(window.get("observed_through_ms")) or 0,
            "open_scan_ms": _int_or_none(window.get("open_scan_ms")) or 0,
            "close_scan_ms": _int_or_none(window.get("close_scan_ms")) or 0,
        },
        "cpu": _project_metric(_as_dict(stored["cpu"]) or {}, "usec"),
        "storage_io": _project_metric(
            _as_dict(stored["storage_io"]) or {},
            "read_bytes",
            "write_bytes",
        ),
    }
    summary["cpu"]["capacity_cores"] = parse_cpu_capacity(
        (_as_dict(stored["cpu"]) or {}).get("capacity_cores")
    )
    memory = _as_dict(stored["memory"]) or {}
    projected_memory = _project_metric(memory, "peak_bytes")
    projected_memory.update(
        {
            "sample_interval_ms": _int_or_none(memory.get("sample_interval_ms")) or 1,
            "valid_samples": _int_or_none(memory.get("valid_samples")) or 0,
            "expected_samples": _int_or_none(memory.get("expected_samples")) or 0,
            "max_gap_ms": _int_or_none(memory.get("max_gap_ms")) or 0,
        }
    )
    summary["memory"] = projected_memory
    return summary


def _brief(metric: Mapping[str, Any]) -> dict[str, Any]:
    """The compact status-only projection the runs list carries."""
    return {"status": _metric_status(metric), "reason_codes": _reason_codes(metric)}


def _fold_status(
    statuses: Sequence[str],
    *,
    has_values: bool,
    mixed_source: bool,
    short: bool = False,
) -> str:
    """Combine per-attempt statuses into one metric status.

    Any attempt that could not contribute makes the metric a floor, and no value
    at all makes it unavailable rather than zero.
    """
    if mixed_source or not has_values:
        return _STATUS_UNAVAILABLE
    if short or any(status != _STATUS_AVAILABLE for status in statuses):
        return _STATUS_PARTIAL
    return _STATUS_AVAILABLE


def summarize_run_resources(
    attempts: Sequence[Mapping[str, Any] | None],
    *,
    terminal_by_attempt: Sequence[bool] | None = None,
    received_at_by_attempt: Sequence[Any] | None = None,
) -> dict[str, Any] | None:
    """Fold a run's attempts into the compact list projection, or None without a summary.

    CPU and storage I/O are summed; memory is the largest single peak, since
    peaks do not add. Attempts measured by different methods are not combined.
    """
    projected: list[dict[str, Any]] = []
    for index, attempt in enumerate(attempts):
        terminal = bool(terminal_by_attempt[index]) if terminal_by_attempt else True
        received_at = received_at_by_attempt[index] if received_at_by_attempt else None
        summary = summarize_turn_resources(
            attempt,
            attempt_terminal=terminal,
            received_at=received_at,
        )
        if summary is not None:
            projected.append(summary)
    if not projected:
        return None

    sources = {summary["source"] for summary in projected}
    mixed_source = len(sources) > 1
    total = len(attempts)

    cpu_values = [s["cpu"]["usec"] for s in projected if s["cpu"]["usec"] is not None]
    io_read_values = [
        s["storage_io"]["read_bytes"]
        for s in projected
        if s["storage_io"]["read_bytes"] is not None
    ]
    io_write_values = [
        s["storage_io"]["write_bytes"]
        for s in projected
        if s["storage_io"]["write_bytes"] is not None
    ]
    memory_values = [
        s["memory"]["peak_bytes"] for s in projected if s["memory"]["peak_bytes"] is not None
    ]

    cpu_statuses = [s["cpu"]["status"] for s in projected]
    memory_statuses = [s["memory"]["status"] for s in projected]
    io_statuses = [s["storage_io"]["status"] for s in projected]

    cpu_reasons: list[str] = []
    memory_reasons: list[str] = []
    io_reasons: list[str] = []
    short = len(projected) < total
    if short:
        cpu_reasons.append(_REASON_NOT_MEASURED)
        memory_reasons.append(_REASON_NOT_MEASURED)
        io_reasons.append(_REASON_NOT_MEASURED)

    cpu_status = _fold_status(
        cpu_statuses,
        has_values=bool(cpu_values),
        mixed_source=mixed_source,
        short=short,
    )
    memory_status = _fold_status(
        memory_statuses,
        has_values=bool(memory_values),
        mixed_source=mixed_source,
        short=short,
    )
    io_status = _fold_status(
        io_statuses,
        has_values=bool(io_read_values or io_write_values),
        mixed_source=mixed_source,
        short=short,
    )

    # The run-level cause reads before the attempts' own reasons, which a metric
    # folded to unavailable keeps too.
    def _collect(metric_key: str, fold_reasons: list[str]) -> list[str]:
        ordered = list(fold_reasons)
        for summary in projected:
            for code in summary[metric_key]["reason_codes"]:
                if code not in ordered:
                    ordered.append(code)
        return ordered

    if mixed_source:
        cpu_reasons = _collect("cpu", [_REASON_MIXED_SOURCE])
        memory_reasons = _collect("memory", [_REASON_MIXED_SOURCE])
        io_reasons = _collect("storage_io", [_REASON_MIXED_SOURCE])
    else:
        cpu_reasons = _collect("cpu", cpu_reasons)
        memory_reasons = _collect("memory", memory_reasons)
        io_reasons = _collect("storage_io", io_reasons)

    states = {summary["state"] for summary in projected}
    if states == {"final"} and len(projected) == total:
        run_state = "final"
    elif "collecting" in states:
        run_state = "collecting"
    else:
        run_state = "interrupted"

    observed = [summary["window"]["observed_through_ms"] for summary in projected]
    return {
        "cpu_usec": sum(cpu_values) if (cpu_values and not mixed_source) else None,
        "memory_peak_bytes": (max(memory_values) if (memory_values and not mixed_source) else None),
        "state": run_state,
        "observed_through_ms": max(observed) if observed else None,
        "cpu": _brief({"status": cpu_status, "reason_codes": cpu_reasons}),
        "memory": _brief({"status": memory_status, "reason_codes": memory_reasons}),
        "storage_io": _brief({"status": io_status, "reason_codes": io_reasons}),
        "attempts_measured": len(projected),
        "attempts_total": total,
    }
