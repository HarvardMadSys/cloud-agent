"""Provider diagnostics the compute reconciler may keep on an operation.

Only allowlisted field names with validated values are persisted. Provider text,
credentials and opaque tokens never are.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from cloud_agent.application.compute.compute_clock import now as _now
from cloud_agent.ports.external.compute_provider import (
    DIAGNOSTIC_OPERATIONS,
    DIAGNOSTIC_REASONS,
    safe_diagnostic_label,
)

if TYPE_CHECKING:
    from cloud_agent.ports.external.compute_provider import ProviderReceipt


def _safe_uuid_fields(source: dict[str, Any]) -> dict[str, str]:
    """The provider identifiers in ``source`` that are UUIDs, normalized."""
    details: dict[str, str] = {}
    for key in ("provider_request_id", "external_id", "submission_request_id"):
        value = source.get(key)
        if isinstance(value, str):
            try:
                details[key] = str(UUID(value))
            except ValueError:
                continue
    return details


def _safe_status(status: Any) -> int | None:
    return status if type(status) is int and 100 <= status <= 599 else None


def _safe_observed_at(observed_at: Any) -> str | None:
    """A timezone-aware ISO timestamp, bounded, or None."""
    if isinstance(observed_at, str):
        try:
            parsed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            if parsed.tzinfo is not None:
                return observed_at[:64]
    return None


def _safe_provider_fields(source: dict[str, Any]) -> dict[str, str | int | bool]:
    """Validate provider diagnostic values as well as their field names."""
    details: dict[str, str | int | bool] = {}
    operation = source.get("provider_operation")
    if isinstance(operation, str) and operation in DIAGNOSTIC_OPERATIONS:
        details["provider_operation"] = operation
    for key in ("http_status", "submission_http_status"):
        status = _safe_status(source.get(key))
        if status is not None:
            details[key] = status
    reason = source.get("provider_reason_code")
    if isinstance(reason, str) and reason in DIAGNOSTIC_REASONS:
        details["provider_reason_code"] = reason
    details.update(_safe_uuid_fields(source))
    for key in (
        "requested_project",
        "requested_profile",
        "requested_profile_project",
        "requested_site",
        "requested_hardware",
        "provider_state",
    ):
        value = source.get(key)
        if isinstance(value, str) and safe_diagnostic_label(value):
            details[key] = value
    moment = _safe_observed_at(source.get("provider_observed_at"))
    if moment is not None:
        details["provider_observed_at"] = moment
    return details


def provider_diagnostic_result(
    error: Exception,
    operation: dict[str, Any],
    *,
    outcome: str,
) -> dict[str, Any]:
    """Persist only allowlisted provider facts plus local operation correlation."""
    source = getattr(error, "diagnostics", None)
    if not isinstance(source, dict) or not source:
        return {}
    stage = source.get("_failure_stage")
    if not isinstance(stage, str):
        stage = str(operation.get("step") or "unknown")
    details = _safe_provider_fields(source)
    previous = (operation.get("result") or {}).get("provider_diagnostic")
    if (
        isinstance(previous, dict)
        and previous.get("provider_operation") == "experiments.create"
        and previous.get("operation_outcome") == "accepted"
    ):
        request_id = previous.get("provider_request_id")
        if isinstance(request_id, str):
            with suppress(ValueError):
                details["submission_request_id"] = str(UUID(request_id))
        status = _safe_status(previous.get("http_status"))
        if status is not None:
            details["submission_http_status"] = status
    resource_ref = (operation.get("result") or {}).get("resource_ref") or {}
    external_id = details.get("external_id") or (
        resource_ref.get("external_id") if isinstance(resource_ref, dict) else None
    )
    if isinstance(external_id, str):
        try:
            details["external_id"] = str(UUID(external_id))
        except ValueError:
            details.pop("external_id", None)
    details.update(
        {
            "stage": stage[:64],
            "operation_id": str(operation.get("id") or "")[:128],
            "allocation_id": str(operation.get("allocation_id") or "")[:128],
            "operation_outcome": outcome,
            "retryable": bool(getattr(error, "retryable", False)),
            "recorded_at": _now().isoformat(),
        }
    )
    return {"provider_diagnostic": details}


def provider_receipt_diagnostic_result(
    receipt: ProviderReceipt, operation: dict[str, Any]
) -> dict[str, Any]:
    """Checkpoint allowlisted receipt metadata before the next provider call."""
    source = receipt.diagnostics
    if not source:
        return {}
    details = _safe_provider_fields(source)
    if receipt.resource is not None:
        try:
            details["external_id"] = str(UUID(receipt.resource.external_id))
        except ValueError:
            details.pop("external_id", None)
    details.update(
        {
            "stage": str(operation.get("step") or "unknown")[:64],
            "operation_id": str(operation.get("id") or "")[:128],
            "allocation_id": str(operation.get("allocation_id") or "")[:128],
            "operation_outcome": (
                "accepted"
                if details.get("provider_reason_code") == "request_accepted"
                else receipt.outcome
            ),
            "retryable": False,
            "recorded_at": _now().isoformat(),
        }
    )
    return {"provider_diagnostic": details}
