"""What release says when a Host does not remove a container its moved groups left behind."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent_shared.contract.manager_deletion import (
    DISCARD_SANDBOX,
    RemovedContainer,
    SandboxArchiveDiscardRequest,
)

if TYPE_CHECKING:
    from cloud_agent.sandbox_manager.sandbox_manager_client import (
        SandboxManagerClient,
        SandboxManagerError,
    )

logger = get_logger("cloud_agent.application.superseded_removal")

# Only these exact messages may leave the manager: its text can hold anything.
_SAFE_REASONS = frozenset(
    {
        "another sandbox archive is in progress",
        "archived sandbox identity changed during deletion",
        "sandbox archive generation is stale",
        "sandbox archive identity changed",
        "sandbox archive request cannot be discarded",
        "sandbox archive request is stale",
        "sandbox archive requires an idle group",
        "sandbox deletion requires an idle group",
        "sandbox discard request identity changed",
        "sandbox discard target is no longer absent",
        "shared sandbox container identity was lost",
        "shared sandbox lifecycle check is in progress",
        "shared workspace creation is in progress",
        "shared workspace snapshot capture is in progress",
        "shared workspace start is in progress",
        "shared workspace stop is in progress",
        "shared workspace stop is not finished",
        "the sandbox's last operation must finish before deletion",
        # COMPAT(remove-after=2027-01-31): hosts of earlier releases took a final archive at each
        # stop.
        "sandbox lifecycle archive must finish before deletion",
        "shared workspace final archive is blocked by native flush failure",
        "shared workspace final archive retry is pending",
        "shared workspace orphan finalization is pending",
        "shared workspace start archive completion is pending",
    }
)


# Identity fences that cannot change for the already-authorized request, so
# replaying it cannot help. A busy archive can finish.
_STALE_REQUEST_REASONS = frozenset(
    {
        "sandbox archive generation is stale",
        "sandbox archive identity changed",
        "sandbox discard request identity changed",
        "sandbox archive request cannot be discarded",
        "sandbox discard target is no longer absent",
    }
)


async def discard_container(
    sandbox_manager: SandboxManagerClient, container: dict[str, Any]
) -> bool:
    """Have a Host delete one authorized container; whether its receipt names that one.

    Raises:
        SandboxManagerError: It refused, or did not answer.
    """
    receipt = await sandbox_manager.send(
        DISCARD_SANDBOX,
        SandboxArchiveDiscardRequest.model_construct(
            request_id=container["request_id"],
            generation=container["generation"],
            expected_container_id=container["container_id"],
            sandbox_id=container["sandbox_id"],
        ),
        reading=RemovedContainer,
        thread_id=container["origin_thread_id"],
    )
    return (
        receipt.deleted is True
        and receipt.request_id == container["request_id"]
        and receipt.container_id == container["container_id"]
    )


def superseded_refusal(
    host: dict[str, Any],
    container: dict[str, Any],
    exc: SandboxManagerError,
    *,
    operation_id: str,
) -> ProviderError:
    """The error one refused or unanswered removal stops release with.

    Busy, unreachable or overloaded passes on a retry; a refusal of the request
    itself waits for an administrator.
    """
    status = exc.status_code
    reason = str(exc)
    safe_reason = reason if reason in _SAFE_REASONS else None
    retryable = (status <= 0 or status in {408, 409, 425, 429} or status >= 500) and not (
        status == 409 and safe_reason in _STALE_REQUEST_REASONS
    )
    fields = {
        "event": "superseded_container_refused",
        "operation_id": operation_id,
        "request_id": container.get("request_id"),
        "host": host["host"],
        "sandbox_id": container["sandbox_id"],
        "container_id": container.get("container_id"),
        "generation": container["generation"],
        "status": status,
        "detail": safe_reason,
        "retryable": retryable,
    }
    # In the message too: the default text format drops ``extra``.
    logger.warning(
        "superseded_container_refused %s", json.dumps(fields, sort_keys=True), extra=fields
    )
    said = f"HTTP {status}" if status > 0 else "no answer"
    if safe_reason is not None:
        said = f"{said}: {safe_reason}"
    return ProviderError(
        "superseded_container_not_removed",
        (
            "A container this Host's groups left behind could not be removed yet"
            if retryable
            else "The Host refused to remove a container its groups left behind"
        )
        + f" ({container['sandbox_id']}, {said})",
        retryable=retryable,
    )
