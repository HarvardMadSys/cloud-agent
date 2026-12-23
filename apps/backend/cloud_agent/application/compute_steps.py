"""The fenced step writes and the alerts every compute workflow makes on its operation.

The reconciler and each workflow it runs (acquisition, release, retirement,
rotation) share one ``OperationSteps``, so none of them reaches into another's
internals to save a step, finish, wait or alert.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_creation_progress import progress_result
from cloud_agent.deployment.operational_health import deliver_event
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict

if TYPE_CHECKING:
    from cloud_agent.ports.compute_resources import ComputeResourceRepository


logger = get_logger(__name__)

# The states an administrator's retry starts from.
_RETRIED_BY_HAND = frozenset({"blocked", "failed", "unknown"})


def server_name(row: dict[str, Any]) -> str:
    """A server's name in an alert: its Host when it has one."""
    hosts = row.get("hosts") or []
    return str(hosts[0]["host"] if hosts else row["name"])


async def _deliver(event: str, *, host: str, reason: str) -> None:
    logger.warning(event, extra={"host": host, "reason": reason})
    try:
        await deliver_event(event, {"host": host, "reason": reason})
    except Exception as exc:
        logger.warning(
            "compute_alert_delivery_failed",
            extra={"event": event, "error_type": type(exc).__name__},
        )


class OperationSteps:
    """Checkpoint, finish, wait and alert under the operation's fence, and read its allocation."""

    def __init__(self, repository: ComputeResourceRepository) -> None:
        self.repository = repository

    @staticmethod
    def fence(operation: dict[str, Any]) -> dict[str, Any]:
        """The arguments that make a write count only for the operation's current lease."""
        return {
            "operation_id": operation["id"],
            "generation": operation["generation"],
            "worker_id": operation["worker_id"],
        }

    async def allocation(self, allocation_id: str) -> dict[str, Any]:
        """The operation's allocation; a missing one is a storage conflict."""
        row = await self.repository.get_allocation(allocation_id)
        if row is None:
            raise StorageConflict(ConflictCode.ALLOCATION_NOT_FOUND)
        return row

    async def checkpoint(
        self,
        operation: dict[str, Any],
        step: str,
        result: dict[str, Any] | None = None,
        *,
        drop: tuple[str, ...] = (),
    ) -> None:
        """Save a step and merge ``result``, first removing the ``drop`` keys."""
        if not await self.repository.checkpoint_operation(
            **self.fence(operation), step=step, result=result, drop=drop
        ):
            raise StorageConflict(ConflictCode.OPERATION_LEASE_LOST)
        operation["step"] = step
        kept = {k: v for k, v in operation.get("result", {}).items() if k not in drop}
        operation["result"] = {**kept, **(result or {})}

    async def finish(
        self,
        operation: dict[str, Any],
        state: str,
        step: str,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        retry: float | None = None,
    ) -> None:
        """End this run of the operation in ``state``, to be retried in ``retry`` seconds if set."""
        if state in _RETRIED_BY_HAND and (operation.get("result") or {}).get("alerts"):
            # A retry may alert again. Cleared only with this write: if it fails, the next one
            # must not send the same alert twice.
            result = {**(result or {}), "alerts": []}
        await self.repository.finish_operation(
            **self.fence(operation),
            state=state,
            step=step,
            message=message,
            result=progress_result(operation, result),
            retry_after_seconds=retry,
        )

    async def wait(
        self,
        operation: dict[str, Any],
        step: str,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        retry: float = 30,
    ) -> None:
        """Release the operation and look at it again in ``retry`` seconds."""
        await self.finish(operation, "waiting", step, message, result=result, retry=retry)

    async def alert(
        self,
        operation: dict[str, Any],
        event: str,
        *,
        host: str,
        reason: str,
        mark: str | None = None,
    ) -> None:
        """Alert unless the operation has ``mark`` (the event by default), then mark it.

        Call it before the write that ends the run: a run cut short while it sends is claimed
        again and sends then. A delivery failure never stops the work.
        """
        mark = mark or event
        sent = list((operation.get("result") or {}).get("alerts") or [])
        if mark in sent:
            return
        await _deliver(event, host=host, reason=reason)
        await self.checkpoint(operation, operation["step"], {"alerts": [*sent, mark]})

    @staticmethod
    async def notify(event: str, row: dict[str, Any], reason: str) -> None:
        """Alert about a server, with no operation to mark."""
        await _deliver(event, host=server_name(row), reason=reason)
